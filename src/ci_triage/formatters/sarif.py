"""SARIF 2.1.0 output formatter for GitHub Code Scanning and IDE integration."""

from __future__ import annotations

import hashlib
import json
import posixpath
from typing import Any

import ci_triage
from ci_triage.models import AnalysisReport, FailureItem

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"
TOOL_NAME = "ci-triage"
TOOL_INFO_URI = "https://github.com/Seeleelysiahua/ci-triage"
FALLBACK_URI = "ci.log"


def _clean_token(value: str | None) -> str:
    if not value:
        return ""
    return "-".join(value.strip().split())


def _positive_int(value: int | None) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _normalize_uri(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        return ""
    if cleaned.startswith("//?/"):
        cleaned = cleaned[4:]
    if "://" in cleaned:
        return cleaned
    normalized = posixpath.normpath(cleaned)
    if normalized.startswith("./"):
        normalized = normalized[2:]
    return "" if normalized == "." else normalized


def _fallback_uri_for(source: str | None) -> str:
    if not source:
        return FALLBACK_URI
    stripped = source.strip()
    if (
        not stripped
        or stripped == "-"
        or (stripped.startswith("<") and stripped.endswith(">"))
    ):
        return FALLBACK_URI
    return _normalize_uri(stripped) or FALLBACK_URI


def _rule_id_for(item: FailureItem) -> str:
    fw = _clean_token(item.framework) or "unknown"
    detail = _clean_token(item.error_code) or _clean_token(item.error_type) or "failure"
    return f"{fw}/{detail}"


def _build_rule(rule_id: str, item: FailureItem) -> dict[str, Any]:
    fw = _clean_token(item.framework) or "unknown"
    if item.error_code and item.error_code.strip():
        short_desc = f"{fw} error {item.error_code.strip()}"
    elif item.error_type and item.error_type.strip():
        short_desc = f"{fw} {item.error_type.strip()}"
    else:
        short_desc = f"{fw} CI failure"
    return {
        "id": rule_id,
        "shortDescription": {"text": short_desc},
        "defaultConfiguration": {"level": "error"},
        "properties": {"tags": ["ci-triage", fw]},
    }


def _build_message(item: FailureItem, rule_id: str) -> str:
    err_label = (item.error_code or item.error_type or "").strip()
    body = (item.message or "").strip()
    if err_label and body:
        core = body if body.startswith(f"{err_label}:") else f"{err_label}: {body}"
    else:
        core = body or err_label or rule_id
    target = (item.target or "").strip()
    if target and target not in core:
        return f"{target}: {core}"
    return core


def _build_location(
    item: FailureItem, fallback_uri: str
) -> tuple[dict[str, Any], str, int | None]:
    loc = item.location
    uri = _normalize_uri(loc.file) if loc is not None else ""
    if loc is not None and uri:
        start_line = _positive_int(loc.line)
        start_col = _positive_int(loc.column) if start_line is not None else None
    else:
        uri = fallback_uri
        start_line = _positive_int(item.raw_line_start)
        start_col = None

    physical: dict[str, Any] = {"artifactLocation": {"uri": uri}}
    if start_line is not None:
        region: dict[str, int] = {"startLine": start_line}
        if start_col is not None:
            region["startColumn"] = start_col
        physical["region"] = region

    location_obj: dict[str, Any] = {"physicalLocation": physical}
    if loc is not None and loc.function and loc.function.strip():
        location_obj["logicalLocations"] = [
            {"name": loc.function.strip(), "kind": "function"}
        ]
    return location_obj, uri, start_line


def _build_fingerprint(
    rule_id: str, uri: str, start_line: int | None, item: FailureItem
) -> str:
    payload = "\0".join(
        [
            rule_id,
            item.framework or "",
            uri,
            str(start_line or ""),
            item.target or "",
            item.message or "",
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def format_analysis_sarif(report: AnalysisReport) -> str:
    """Serialize an AnalysisReport to a SARIF 2.1.0 JSON document."""
    fallback_uri = _fallback_uri_for(report.source)
    rules: list[dict[str, Any]] = []
    rule_index_by_id: dict[str, int] = {}
    results: list[dict[str, Any]] = []

    for item in report.failures:
        rule_id = _rule_id_for(item)
        if rule_id not in rule_index_by_id:
            rule_index_by_id[rule_id] = len(rules)
            rules.append(_build_rule(rule_id, item))
        rule_index = rule_index_by_id[rule_id]

        location_obj, uri, start_line = _build_location(item, fallback_uri)
        props: dict[str, Any] = {
            "framework": item.framework,
            "target": item.target,
            "step": item.step,
            "command": item.command,
            "occurrences": item.occurrences,
            "context": list(item.context),
        }
        if item.related_targets:
            props["relatedTargets"] = list(item.related_targets)

        results.append(
            {
                "ruleId": rule_id,
                "ruleIndex": rule_index,
                "level": "error",
                "message": {"text": _build_message(item, rule_id)},
                "locations": [location_obj],
                "partialFingerprints": {
                    "primaryLocationLineHash": _build_fingerprint(
                        rule_id, uri, start_line, item
                    )
                },
                "properties": props,
            }
        )

    sarif_doc: dict[str, Any] = {
        "$schema": SARIF_SCHEMA,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": TOOL_NAME,
                        "informationUri": TOOL_INFO_URI,
                        "version": ci_triage.__version__,
                        "rules": rules,
                    }
                },
                "results": results,
                "properties": {
                    "source": report.source,
                    "status": report.status,
                    "frameworks": list(report.frameworks),
                    "summary": report.summary.to_dict(),
                },
            }
        ],
    }
    return json.dumps(sarif_doc, indent=2, ensure_ascii=False)
