"""Cloud-native infrastructure failure parser (`InfraParser`: Ansible, Helm, kubectl).

Strictly Python 3.11+ stdlib only, zero-ReDoS linear regexes, full Windows and
POSIX path support. Emits `framework="ansible"`, `"helm"`, or `"kubectl"`.
"""

from __future__ import annotations

import json
import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# Ansible patterns (strictly O(N))
_ANSIBLE_TASK_RE = re.compile(r"^TASK\s+\[(?P<task>[^\]]+)\]")
_ANSIBLE_FATAL_RE = re.compile(
    r"^(?:fatal|failed):\s+\[(?P<host>[^\]]+)\]:\s+(?P<status>FAILED!|UNREACHABLE!)\s*=>\s*(?P<payload>.*)$"
)
_ANSIBLE_RECAP_LINE_RE = re.compile(
    r"^(?P<host>\S+)\s*:\s*ok=\d{1,9}\s+changed=\d{1,9}\s+unreachable=(?P<unreach>\d{1,9})\s+failed=(?P<failed>\d{1,9})"
)
_ANSIBLE_SYNTAX_LOC_RE = re.compile(
    r"^The error appears to be in\s+'(?P<file>[^']+)':\s+line\s+(?P<line>\d{1,9}),\s+column\s+(?P<col>\d{1,9})"
)

# Helm patterns (strictly O(N))
_HELM_TEMPLATE_ERR_RE = re.compile(
    r"^Error:\s+template:\s+(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+):(?P<line>\d{1,9})(?::(?P<col>\d{1,9}))?:\s*(?P<msg>.+)$"
)
_HELM_PARSE_ERR_RE = re.compile(
    r"^Error:\s+parse error at\s+\((?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:)]+):(?P<line>\d{1,9})\):\s*(?P<msg>.+)$"
)
_HELM_ACTION_FAIL_RE = re.compile(
    r"^Error:\s+(?P<action>UPGRADE|INSTALLATION|ROLLBACK|UNINSTALL)\s+FAILED:\s*(?P<msg>.+)$"
)
_HELM_EMBEDDED_TPL_RE = re.compile(
    r"template:\s+(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:]+):(?P<line>\d{1,9})(?::(?P<col>\d{1,9}))?:"
)

# kubectl patterns (strictly O(N))
_KUBECTL_SERVER_ERR_RE = re.compile(
    r"^Error from server\s+\((?P<reason>[^)]+)\):\s*(?P<msg>.+)$"
)
_KUBECTL_VALIDATE_ERR_RE = re.compile(
    r"^error:\s+error validating\s+\"(?P<file>[^\"]+)\":\s*(?P<msg>.+)$"
)
_KUBECTL_APPLY_FILE_RE = re.compile(
    r'error when (?:creating|applying|patching|deleting)\s+"(?P<file>[^"]+)"'
)


def _extract_ansible_msg(payload_text: str) -> str:
    """Extract clean error message from single- or multi-line Ansible JSON payload."""
    trimmed = payload_text.strip()
    if trimmed.startswith("{"):
        try:
            data = json.loads(trimmed)
            if isinstance(data, dict):
                for key in ("msg", "stderr", "module_stderr"):
                    val = data.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip().splitlines()[0]
        except (json.JSONDecodeError, RecursionError, ValueError):
            pass
    return trimmed[:240] if trimmed else "Ansible task failed"


class InfraParser(BaseParser):
    """Multi-framework parser for Ansible, Helm, and kubectl CI logs."""

    name = "infra"
    aliases = ("ansible", "helm", "kubectl", "k8s")
    priority = 44

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        for ll in log.lines:
            raw = ll.text
            if not raw:
                continue
            if "!" in raw:
                if "FAILED!" in raw or "UNREACHABLE!" in raw:
                    text = raw.strip()
                    if text.startswith(("fatal:", "failed:")) and _ANSIBLE_FATAL_RE.match(text):
                        return 0.96
                if "ERROR!" in raw:
                    text = raw.strip()
                    if text.startswith("ERROR!"):
                        low = text.lower()
                        if (
                            "playbook" in low
                            or "yaml" in low
                            or "syntax" in low
                            or "ansible" in low
                        ):
                            score = max(score, 0.92)
            if "Error" in raw:
                if "Error:" in raw:
                    text = raw.strip()
                    if text.startswith("Error:") and (
                        ("template:" in text and _HELM_TEMPLATE_ERR_RE.match(text))
                        or ("parse error at" in text and _HELM_PARSE_ERR_RE.match(text))
                        or ("FAILED:" in text and _HELM_ACTION_FAIL_RE.match(text))
                    ):
                        score = max(score, 0.95)
                if "Error from server" in raw:
                    text = raw.strip()
                    if text.startswith("Error from server") and _KUBECTL_SERVER_ERR_RE.match(text):
                        score = max(score, 0.95)
            if "ok=" in raw and "failed=" in raw:
                text = raw.strip()
                m = _ANSIBLE_RECAP_LINE_RE.match(text)
                if m:
                    if int(m.group("failed")) > 0 or int(m.group("unreach")) > 0:
                        score = max(score, 0.92)
                    else:
                        score = max(score, 0.35)
            if "error validating" in raw:
                text = raw.strip()
                if text.startswith("error:") and _KUBECTL_VALIDATE_ERR_RE.match(text):
                    score = max(score, 0.95)
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        current_task: str | None = None
        i = 0

        while i < n:
            text = lines[i].text.strip()
            if not text:
                i += 1
                continue

            # Track Ansible TASK header
            tm = _ANSIBLE_TASK_RE.match(text)
            if tm:
                current_task = tm.group("task").strip()
                i += 1
                continue

            # 1. Ansible fatal / unreachable host failure
            af = _ANSIBLE_FATAL_RE.match(text)
            if af:
                host = af.group("host").strip()
                status = af.group("status")
                payload_lines = [af.group("payload").strip()]
                ctx = [lines[i].text]
                end_raw = lines[i].raw_line_no
                ignored = False
                j = i + 1

                # Collect multi-line JSON payload if opening brace unclosed
                if payload_lines[0].startswith("{") and not payload_lines[0].endswith("}"):
                    while j < n and j <= i + 30:
                        nxt = lines[j].text
                        nxt_s = nxt.strip()
                        if not nxt_s:
                            break
                        payload_lines.append(nxt_s)
                        ctx.append(nxt)
                        end_raw = lines[j].raw_line_no
                        j += 1
                        if nxt_s == "}":
                            break

                if j < n and lines[j].text.strip() == "...ignoring":
                    ignored = True
                    j += 1

                if not ignored:
                    msg = _extract_ansible_msg("\n".join(payload_lines))
                    target = f"[{host}] {current_task}" if current_task else f"[{host}]"
                    items.append(
                        FailureItem(
                            framework="ansible",
                            target=target,
                            message=msg,
                            location=None,
                            error_type=(
                                "AnsibleUnreachable"
                                if status == "UNREACHABLE!"
                                else "AnsibleTaskFailure"
                            ),
                            step=lines[i].group,
                            command=log.command_for_line(lines[i].raw_line_no),
                            context=fold_context(ctx, max_lines=max_context),
                            raw_line_start=lines[i].raw_line_no,
                            raw_line_end=end_raw,
                        )
                    )
                i = j
                continue

            # 2. Ansible ERROR! playbook/syntax block
            if text.startswith("ERROR!"):
                msg = text[len("ERROR!") :].strip()
                loc: Location | None = None
                ctx = [lines[i].text]
                end_raw = lines[i].raw_line_no
                j = i + 1
                saw_ansible_detail = False
                while j < n and j <= i + 16:
                    nxt = lines[j].text
                    nxt_s = nxt.strip()
                    if not nxt_s:
                        j += 1
                        continue
                    if (
                        _ANSIBLE_TASK_RE.match(nxt_s)
                        or _ANSIBLE_FATAL_RE.match(nxt_s)
                        or nxt_s.startswith(("ERROR!", "PLAY "))
                    ):
                        break
                    sl = _ANSIBLE_SYNTAX_LOC_RE.match(nxt_s)
                    if sl:
                        saw_ansible_detail = True
                        loc = Location(
                            file=sl.group("file"),
                            line=int(sl.group("line")),
                            column=int(sl.group("col")),
                        )
                    elif nxt_s.startswith("The offending line appears to be:"):
                        saw_ansible_detail = True
                    ctx.append(nxt)
                    end_raw = lines[j].raw_line_no
                    j += 1

                if saw_ansible_detail or "playbook" in msg.lower() or "ansible" in msg.lower():
                    target = loc.format() if loc else "ansible-playbook"
                    items.append(
                        FailureItem(
                            framework="ansible",
                            target=target,
                            message=msg or "Ansible playbook error",
                            location=loc,
                            error_type="AnsibleSyntaxError",
                            step=lines[i].group,
                            command=log.command_for_line(lines[i].raw_line_no),
                            context=fold_context(ctx, max_lines=max_context),
                            raw_line_start=lines[i].raw_line_no,
                            raw_line_end=end_raw,
                        )
                    )
                    i = j
                    continue

            # 3. Helm template / parse / action failure
            ht = _HELM_TEMPLATE_ERR_RE.match(text)
            if ht:
                file_p = ht.group("file")
                line_no = int(ht.group("line"))
                col_no = int(ht.group("col")) if ht.group("col") else None
                items.append(
                    FailureItem(
                        framework="helm",
                        target=f"{file_p}:{line_no}",
                        message=ht.group("msg").strip(),
                        location=Location(file=file_p, line=line_no, column=col_no),
                        error_type="HelmTemplateError",
                        step=lines[i].group,
                        command=log.command_for_line(lines[i].raw_line_no),
                        context=[lines[i].text][:max_context] if max_context > 0 else [],
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=lines[i].raw_line_no,
                    )
                )
                i += 1
                continue

            hp = _HELM_PARSE_ERR_RE.match(text)
            if hp:
                file_p = hp.group("file")
                line_no = int(hp.group("line"))
                items.append(
                    FailureItem(
                        framework="helm",
                        target=f"{file_p}:{line_no}",
                        message=hp.group("msg").strip(),
                        location=Location(file=file_p, line=line_no),
                        error_type="HelmParseError",
                        step=lines[i].group,
                        command=log.command_for_line(lines[i].raw_line_no),
                        context=[lines[i].text][:max_context] if max_context > 0 else [],
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=lines[i].raw_line_no,
                    )
                )
                i += 1
                continue

            ha = _HELM_ACTION_FAIL_RE.match(text)
            if ha:
                action = ha.group("action").title()
                msg = ha.group("msg").strip()
                emb = _HELM_EMBEDDED_TPL_RE.search(msg)
                loc = (
                    Location(
                        file=emb.group("file"),
                        line=int(emb.group("line")),
                        column=int(emb.group("col")) if emb.group("col") else None,
                    )
                    if emb
                    else None
                )
                target = loc.format() if loc else f"helm-{action.lower()}"
                items.append(
                    FailureItem(
                        framework="helm",
                        target=target,
                        message=f"{action} FAILED: {msg}",
                        location=loc,
                        error_type=f"Helm{action}Failed",
                        step=lines[i].group,
                        command=log.command_for_line(lines[i].raw_line_no),
                        context=[lines[i].text][:max_context] if max_context > 0 else [],
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=lines[i].raw_line_no,
                    )
                )
                i += 1
                continue

            # 4. kubectl server & validation errors
            ks = _KUBECTL_SERVER_ERR_RE.match(text)
            if ks:
                reason = ks.group("reason").strip()
                msg = ks.group("msg").strip()
                fm = _KUBECTL_APPLY_FILE_RE.search(msg)
                loc = Location(file=fm.group("file"), line=None) if fm else None
                target = fm.group("file") if fm else f"kubectl:{reason}"
                items.append(
                    FailureItem(
                        framework="kubectl",
                        target=target,
                        message=msg,
                        location=loc,
                        error_type="KubectlServerError",
                        error_code=reason,
                        step=lines[i].group,
                        command=log.command_for_line(lines[i].raw_line_no),
                        context=[lines[i].text][:max_context] if max_context > 0 else [],
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=lines[i].raw_line_no,
                    )
                )
                i += 1
                continue

            kv = _KUBECTL_VALIDATE_ERR_RE.match(text)
            if kv:
                file_p = kv.group("file")
                items.append(
                    FailureItem(
                        framework="kubectl",
                        target=file_p,
                        message=kv.group("msg").strip(),
                        location=Location(file=file_p, line=None),
                        error_type="KubectlValidationError",
                        step=lines[i].group,
                        command=log.command_for_line(lines[i].raw_line_no),
                        context=[lines[i].text][:max_context] if max_context > 0 else [],
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=lines[i].raw_line_no,
                    )
                )
                i += 1
                continue

            i += 1

        return items
