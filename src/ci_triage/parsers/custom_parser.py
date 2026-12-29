"""Config-driven custom regex parser for proprietary/internal build tools."""

from __future__ import annotations

from typing import Sequence

from ci_triage.config import CustomRule
from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser


def _parse_optional_int(value: str | None) -> int | None:
    if value is None:
        return None
    stripped = value.strip()
    if stripped.isdigit():
        return int(stripped)
    return None


class CustomRulesParser(BaseParser):
    """Parser executing user-defined ``[[custom_rules]]`` from `.ci-triage.toml`."""

    name = "custom"
    aliases = ("custom-rules",)
    priority = 92

    def __init__(self, rules: Sequence[CustomRule] | None = None) -> None:
        self.rules: list[CustomRule] = list(rules) if rules else []

    def detect(self, log: CleanedLog) -> float:
        if not self.rules:
            return 0.0
        for ll in log.lines:
            text = ll.text
            for rule in self.rules:
                if rule.compiled.search(text):
                    return 0.95
        return 0.0

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        if not self.rules:
            return []

        lines = log.lines
        n = len(lines)
        failures: list[FailureItem] = []
        i = 0

        while i < n:
            ll = lines[i]
            text = ll.text
            matched_rule: CustomRule | None = None
            match = None

            for rule in self.rules:
                m = rule.compiled.search(text)
                if m is not None:
                    matched_rule = rule
                    match = m
                    break

            if matched_rule is None or match is None:
                i += 1
                continue

            groups = match.groupdict()
            raw_file = groups.get(matched_rule.file_group)
            file_val = raw_file.strip() if isinstance(raw_file, str) and raw_file.strip() else None
            line_no = _parse_optional_int(groups.get(matched_rule.line_group))
            col_no = _parse_optional_int(groups.get(matched_rule.col_group))

            raw_msg = groups.get(matched_rule.message_group)
            msg_val = (
                raw_msg.strip()
                if isinstance(raw_msg, str) and raw_msg.strip()
                else text.strip()
            )

            raw_code = groups.get(matched_rule.code_group)
            code_val = (
                raw_code.strip()
                if isinstance(raw_code, str) and raw_code.strip()
                else None
            )

            location = (
                Location(file=file_val, line=line_no, column=col_no)
                if file_val is not None
                else None
            )
            if location is not None:
                target = location.format()
            elif code_val is not None:
                target = f"{matched_rule.name}:{code_val}"
            else:
                target = matched_rule.name

            # Collect immediately following indented detail lines that do not start another match.
            ctx_lines = [text]
            start_raw = ll.raw_line_no
            end_raw = ll.raw_line_no
            j = i + 1
            while j < n:
                nxt = lines[j].text
                if not nxt.strip():
                    break
                if not nxt.startswith((" ", "\t")):
                    break
                if any(r.compiled.search(nxt) for r in self.rules):
                    break
                ctx_lines.append(nxt)
                end_raw = lines[j].raw_line_no
                j += 1

            failures.append(
                FailureItem(
                    framework=f"custom:{matched_rule.name}",
                    target=target,
                    message=msg_val,
                    location=location,
                    error_type=matched_rule.error_type,
                    error_code=code_val,
                    step=log.step_for_line(start_raw),
                    command=log.command_for_line(start_raw),
                    context=fold_context(ctx_lines, max_lines=max_context),
                    raw_line_start=start_raw,
                    raw_line_end=end_raw,
                )
            )
            i = j

        return failures


__all__ = ["CustomRulesParser"]
