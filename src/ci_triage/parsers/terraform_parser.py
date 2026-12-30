"""Terraform and OpenTofu (`terraform`, `tofu`) diagnostic failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location, LogLine
from ci_triage.parsers.base import BaseParser

# Modern Terraform (0.15+) / OpenTofu box-drawn diagnostic lines
_TF_BOX_START = "╷"
_TF_BOX_PIPE = "│"
_TF_BOX_END = "╵"

# Box-drawn header: "│ Error: Invalid reference" or "│ Warning: ..."
_TF_BOX_ERR_RE = re.compile(r"^\s*│\s*Error:\s+(?P<summary>.+?)\s*$")
_TF_BOX_WARN_RE = re.compile(r"^\s*│\s*Warning:\s+")

# Resource address line inside diagnostic block:
# "  with module.vpc.aws_subnet.private[0],"
_TF_WITH_RE = re.compile(r"^\s*with\s+(?P<addr>[^,\s]+),?\s*$")

# Source file & line reference:
# "  on modules/vpc/main.tf line 42, in resource \"aws_subnet\" \"private\":"
# "  on main.tf line 18:"
_TF_ON_LOC_RE = re.compile(
    r"^\s*on\s+(?P<file>[^\s,]+)\s+line\s+(?P<line>\d+)(?:,\s+in\s+(?P<block>.+?))?:?\s*$"
)

# Strictly Terraform/OpenTofu file extension location (for classic/unboxed detection)
_TF_STRICT_LOC_RE = re.compile(
    r"\bon\s+(?P<file>[^\s,]+\.(?:tf|tf\.json|tfvars|tofu|hcl))\s+line\s+(?P<line>\d+)(?:,\s+in\s+(?P<block>.+?))?:?"
)

# Classic single-line format:
# "Error: Invalid reference on main.tf line 42, in resource \"aws_vpc\" \"main\": ..."
_TF_CLASSIC_INLINE_RE = re.compile(
    r"^Error:\s+(?P<summary>.+?)\s+on\s+(?P<file>[^\s,]+\.(?:tf|tf\.json|tfvars|tofu|hcl))\s+"
    r"line\s+(?P<line>\d+)(?:,\s+in\s+(?P<block>.+?))?(?::\s*(?P<detail>.*))?$"
)

# Classic multi-line header: "Error: Unsupported argument"
_TF_CLASSIC_ERR_RE = re.compile(r"^Error:\s+(?P<summary>.+?)\s*$")

# Highlighted source snippet line inside diagnostic: "  42:   vpc_id = aws_vpc.missing.id"
_TF_SNIPPET_RE = re.compile(r"^\s*\d+:\s+.*$")

# Terraform / OpenTofu version & lifecycle markers
_TF_VERSION_RE = re.compile(r"^(?:Terraform|OpenTofu)\s+v\d+\.\d+")
_TF_PLAN_SUMMARY_RE = re.compile(
    r"^Plan:\s+\d+\s+to add,\s+\d+\s+to change,\s+\d+\s+to destroy\."
)
_TF_INIT_MARKERS = (
    "Initializing the backend...",
    "Initializing provider plugins...",
    "Initializing modules...",
    "Terraform has been successfully initialized!",
    "OpenTofu has been successfully initialized!",
    "Terraform used the selected providers",
    "OpenTofu used the selected providers",
    "Terraform will perform the following actions:",
    "OpenTofu will perform the following actions:",
    "Acquiring state lock.",
    "Releasing state lock.",
)

_CLASSIC_STOP_PREFIXES = (
    "Error:",
    "Warning:",
    "Releasing state lock.",
    "Process completed with exit code",
    "Terraform exited with code",
    "OpenTofu exited with code",
)


def _strip_box_pipe(text: str) -> str:
    """Strip the leading `│` prefix from a box-drawn diagnostic line."""
    s = text.lstrip()
    if s.startswith(_TF_BOX_PIPE):
        s = s[1:]
        if s.startswith(" "):
            s = s[1:]
    return s


def _build_message(summary: str, detail_lines: list[str]) -> str:
    """Combine Terraform error summary with its first concise explanation paragraph."""
    summary = summary.strip()
    if not detail_lines:
        return summary

    # Take first contiguous non-empty detail paragraph
    para: list[str] = []
    for line in detail_lines:
        stripped = line.strip()
        if not stripped:
            if para:
                break
            continue
        # Stop before verbose lock-info or stack dumps
        if stripped.startswith(("Lock Info:", "Operation Type:", "Who:", "Version:", "Created:")):
            break
        para.append(stripped)
        if sum(len(p) for p in para) >= 220:
            break

    if not para:
        return summary

    detail = " ".join(para)
    if len(detail) > 240:
        detail = detail[:237].rstrip() + "..."
    if detail.lower() in summary.lower():
        return summary
    return f"{summary}: {detail}"


def _has_terraform_context(log: CleanedLog) -> bool:
    """Return True if the log contains clear Terraform / OpenTofu markers."""
    for ll in log.lines:
        t = ll.text
        if t.startswith(_TF_INIT_MARKERS) or _TF_VERSION_RE.match(t) or _TF_PLAN_SUMMARY_RE.match(t):
            return True
        if "│ Error:" in t or (" line " in t and _TF_STRICT_LOC_RE.search(t)):
            return True
    for _ln, cmd, _grp in log.commands:
        if re.search(r"\b(?:terraform|tofu|opentofu|terragrunt)\b", cmd):
            return True
    return False


class TerraformParser(BaseParser):
    """Parser for Terraform and OpenTofu box-drawn and classic error diagnostics."""

    name = "terraform"
    aliases = ("tf", "tofu", "opentofu")
    priority = 76

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        saw_box_frame = False
        box_err_match = _TF_BOX_ERR_RE.match
        box_warn_match = _TF_BOX_WARN_RE.match
        on_loc_match = _TF_ON_LOC_RE.match
        strict_loc_search = _TF_STRICT_LOC_RE.search
        plan_match = _TF_PLAN_SUMMARY_RE.match
        version_match = _TF_VERSION_RE.match
        init_markers = _TF_INIT_MARKERS
        box_start = _TF_BOX_START
        box_end = _TF_BOX_END
        box_pipe = _TF_BOX_PIPE
        init_lead = frozenset("ITOARP")
        lead_chars = frozenset("ITOARP╷╵│o \t\r\n\v\f")
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            ch = text[0]
            if ch in lead_chars or ch > "\x7f":
                if not saw_box_frame and (box_start in text or box_end in text):
                    if text.strip() in (box_start, box_end):
                        saw_box_frame = True
                        continue
                if box_pipe in text:
                    if "Error:" in text and box_err_match(text):
                        return 0.98
                    if score < 0.85 and "Warning:" in text and box_warn_match(text):
                        score = 0.85
                    elif saw_box_frame and " line " in text and on_loc_match(_strip_box_pipe(text)):
                        return 0.95
                if " line " in text and strict_loc_search(text):
                    return 0.95
                if score < 0.85 and ch in init_lead:
                    if text.startswith(init_markers) or (
                        ch == "P" and text.startswith("Plan: ") and plan_match(text)
                    ):
                        score = 0.85
                    elif (
                        score < 0.8
                        and (ch == "T" or ch == "O")
                        and text.startswith(("Terraform v", "OpenTofu v"))
                        and version_match(text)
                    ):
                        score = 0.8
            elif " line " in text and strict_loc_search(text):
                return 0.95

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\b(?:terraform|tofu|opentofu|terragrunt)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        consumed: set[int] = set()

        # Pass 1: Box-drawn diagnostics (Terraform 0.15+ / OpenTofu)
        i = 0
        while i < n:
            ll = lines[i]
            stripped = ll.text.strip()

            block_start_idx: int | None = None
            if stripped == _TF_BOX_START:
                block_start_idx = i
                j = i + 1
            elif _TF_BOX_PIPE in ll.text and _TF_BOX_ERR_RE.match(ll.text):
                block_start_idx = i
                j = i
            else:
                i += 1
                continue

            block_lines: list[LogLine] = []
            start_raw = lines[block_start_idx].raw_line_no
            end_raw = start_raw

            while j < n:
                cur = lines[j]
                cstripped = cur.text.strip()
                if cstripped == _TF_BOX_END:
                    end_raw = cur.raw_line_no
                    consumed.add(j)
                    j += 1
                    break
                if cstripped == _TF_BOX_START and j > block_start_idx:
                    break
                if cstripped.startswith(_TF_BOX_PIPE):
                    block_lines.append(cur)
                    end_raw = cur.raw_line_no
                    consumed.add(j)
                    j += 1
                    continue
                break

            if block_start_idx is not None:
                consumed.add(block_start_idx)

            item = self._parse_box_block(
                log,
                block_lines,
                start_raw=start_raw,
                end_raw=end_raw,
                max_context=max_context,
            )
            if item is not None:
                items.append(item)

            i = max(j, i + 1)

        # Pass 2: Classic unboxed `Error:` format (Terraform <= 0.14 or piped errors)
        tf_context = _has_terraform_context(log)
        i = 0
        while i < n:
            if i in consumed:
                i += 1
                continue

            ll = lines[i]
            text = ll.text
            if not text.startswith("Error:"):
                i += 1
                continue

            # Classic single-line inline format: `Error: ... on main.tf line 42`
            im = _TF_CLASSIC_INLINE_RE.match(text) if (" on " in text and " line " in text) else None
            if im:
                fpath = im.group("file").strip()
                lineno = int(im.group("line"))
                block_name = im.group("block").strip() if im.group("block") else None
                summary = im.group("summary").strip()
                detail_inline = (im.group("detail") or "").strip()
                msg = _build_message(summary, [detail_inline] if detail_inline else [])
                loc = Location(file=fpath, line=lineno, function=block_name)
                items.append(
                    FailureItem(
                        framework=self.name,
                        target=loc.format(),
                        message=msg,
                        location=loc,
                        error_type="TerraformError",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context([text], max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                i += 1
                continue

            cm = _TF_CLASSIC_ERR_RE.match(text)
            if not cm:
                i += 1
                continue

            summary = cm.group("summary").strip()
            start_raw = ll.raw_line_no
            end_raw = start_raw
            ctx_lines: list[str] = [text]
            detail_lines: list[str] = []
            loc: Location | None = None
            with_addr: str | None = None
            saw_strict_tf_loc = False
            saw_snippet = False
            blank_run = 0
            j = i + 1

            while j < n and j not in consumed and len(ctx_lines) < 30:
                cur = lines[j]
                ct = cur.text
                cs = ct.strip()

                if cs.startswith(_CLASSIC_STOP_PREFIXES) or cs in (_TF_BOX_START, _TF_BOX_END):
                    break
                if cs.startswith(_TF_BOX_PIPE):
                    break

                if not cs:
                    blank_run += 1
                    if blank_run >= 2:
                        break
                    # Allow one blank line between Error header -> `on ...` -> detail text
                    if j + 1 < n:
                        nxt = lines[j + 1].text.strip()
                        if not nxt or nxt.startswith(_CLASSIC_STOP_PREFIXES) or nxt in (_TF_BOX_START, _TF_BOX_END):
                            break
                        if detail_lines and not lines[j + 1].text.startswith((" ", "\t")):
                            break
                    j += 1
                    continue

                blank_run = 0
                wm = _TF_WITH_RE.match(ct)
                if wm and with_addr is None:
                    with_addr = wm.group("addr").strip()
                    ctx_lines.append(ct)
                    end_raw = cur.raw_line_no
                    j += 1
                    continue

                lm = _TF_ON_LOC_RE.match(ct)
                if lm and loc is None:
                    fpath = lm.group("file").strip()
                    lineno = int(lm.group("line"))
                    block_name = lm.group("block").strip() if lm.group("block") else None
                    loc = Location(file=fpath, line=lineno, function=with_addr or block_name)
                    if _TF_STRICT_LOC_RE.search(ct):
                        saw_strict_tf_loc = True
                    ctx_lines.append(ct)
                    end_raw = cur.raw_line_no
                    j += 1
                    continue

                if _TF_SNIPPET_RE.match(ct):
                    saw_snippet = True
                    ctx_lines.append(ct)
                    end_raw = cur.raw_line_no
                    j += 1
                    continue

                # Prose detail lines after `on ...` / snippet, or indented under Terraform Error
                if loc is not None or saw_snippet or (tf_context and ct.startswith((" ", "\t", "Error message:"))):
                    detail_lines.append(cs)
                    ctx_lines.append(ct)
                    end_raw = cur.raw_line_no
                    j += 1
                    continue
                break

            # Only accept unboxed `Error:` if we matched a .tf/.tofu/.hcl location or confirmed Terraform log context
            if saw_strict_tf_loc or (tf_context and (loc is not None or with_addr is not None or detail_lines)):
                target = loc.format() if loc else (with_addr or "terraform")
                items.append(
                    FailureItem(
                        framework=self.name,
                        target=target,
                        message=_build_message(summary, detail_lines),
                        location=loc,
                        error_type="TerraformError",
                        step=log.step_for_line(start_raw),
                        command=log.command_for_line(start_raw),
                        context=fold_context(ctx_lines, max_lines=max_context),
                        raw_line_start=start_raw,
                        raw_line_end=end_raw,
                    )
                )
                i = j
            else:
                i += 1

        return items

    def _parse_box_block(
        self,
        log: CleanedLog,
        block_lines: list[LogLine],
        *,
        start_raw: int,
        end_raw: int,
        max_context: int,
    ) -> FailureItem | None:
        if not block_lines:
            return None

        first_text = block_lines[0].text
        # Ignore `│ Warning:` blocks
        if _TF_BOX_WARN_RE.match(first_text):
            return None

        em = _TF_BOX_ERR_RE.match(first_text)
        if not em:
            return None

        summary = em.group("summary").strip()
        with_addr: str | None = None
        loc: Location | None = None
        block_name: str | None = None
        detail_lines: list[str] = []
        ctx_lines: list[str] = [f"Error: {summary}"]

        for bl in block_lines[1:]:
            inner = _strip_box_pipe(bl.text)
            stripped = inner.strip()
            if not stripped:
                continue

            wm = _TF_WITH_RE.match(inner)
            if wm and with_addr is None:
                with_addr = wm.group("addr").strip()
                ctx_lines.append(inner.rstrip())
                continue

            lm = _TF_ON_LOC_RE.match(inner)
            if lm and loc is None:
                fpath = lm.group("file").strip()
                lineno = int(lm.group("line"))
                block_name = lm.group("block").strip() if lm.group("block") else None
                loc = Location(file=fpath, line=lineno, function=with_addr or block_name)
                ctx_lines.append(inner.rstrip())
                continue

            if _TF_SNIPPET_RE.match(inner):
                ctx_lines.append(inner.rstrip())
                continue

            detail_lines.append(stripped)
            ctx_lines.append(inner.rstrip())

        if loc is not None and loc.function is None and (with_addr or block_name):
            loc.function = with_addr or block_name

        target = loc.format() if loc else (with_addr or "terraform")
        return FailureItem(
            framework=self.name,
            target=target,
            message=_build_message(summary, detail_lines),
            location=loc,
            error_type="TerraformError",
            step=log.step_for_line(start_raw),
            command=log.command_for_line(start_raw),
            context=fold_context(ctx_lines, max_lines=max_context),
            raw_line_start=start_raw,
            raw_line_end=end_raw,
        )
