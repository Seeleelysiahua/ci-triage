"""Docker BuildKit (`docker build` / `docker buildx`) stage failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location, LogLine
from ci_triage.parsers.base import BaseParser

# BuildKit step declaration: "#12 [builder 5/7] RUN npm run build"
_BK_STEP_HDR_RE = re.compile(r"^#(?P<id>\d+)\s+(?P<desc>\[[^\]]+\].+)$")
# BuildKit step output line: "#12 1.432 some stderr message"
_BK_STEP_OUT_RE = re.compile(r"^#(?P<id>\d+)\s+\d+(?:\.\d+)?\s+(?P<msg>.+)$")
# BuildKit step error line: "#12 ERROR: process \"/bin/sh -c ...\" did not complete successfully: exit code: 1"
_BK_STEP_ERR_RE = re.compile(r"^#(?P<id>\d+)\s+ERROR:\s+(?P<msg>.+)$")
# BuildKit summary failing stage header: " > [builder 5/7] RUN npm run build:"
_BK_SUMMARY_STAGE_RE = re.compile(r"^\s*>\s+(?P<desc>\[[^\]]+\].*?[^\s:]):?\s*+$")
# Dockerfile line indicator: "Dockerfile:24" or "docker/api.Dockerfile:18"
_DOCKERFILE_LOC_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?(?>[^\s:]*?Dockerfile)[^\s:]*+):(?P<line>\d+)\s*$"
)
# BuildKit final solve error: "ERROR: failed to solve: ..."
_BK_SOLVE_ERR_RE = re.compile(r"^ERROR:\s+failed to solve:\s+(?P<msg>.+)$")
_EXIT_CODE_RE = re.compile(r"exit code:\s*(\d+)", re.IGNORECASE)
_BK_DONE_RE = re.compile(r"^#\d+\s+(?:DONE\s+\d+(?:\.\d+)?s|CACHED)\b")


def _extract_exit_code(msg: str) -> str | None:
    m = _EXIT_CODE_RE.search(msg)
    return f"exit_code={m.group(1)}" if m else None


class DockerParser(BaseParser):
    """Parser for Docker BuildKit (`docker build` / `docker buildx`) stage failures."""

    name = "docker"
    aliases = ("buildkit", "docker-build")
    priority = 80

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            c = text[0]
            if c == "#":
                if "ERROR:" in text and _BK_STEP_ERR_RE.match(text):
                    return 1.0
                if "[" in text and _BK_STEP_HDR_RE.match(text):
                    score = max(score, 0.75)
                    continue
                if ("DONE" in text or "CACHED" in text) and _BK_DONE_RE.match(text):
                    score = max(score, 0.7)
                    continue
            elif c == "E":
                if (
                    text.startswith("ERROR:")
                    and "failed to solve:" in text
                    and _BK_SOLVE_ERR_RE.match(text)
                ):
                    return 1.0
            if "Dockerfile" in text and ":" in text and _DOCKERFILE_LOC_RE.match(text):
                score = max(score, 0.65)

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\bdocker\s+(?:build|buildx|compose\s+build)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)

        step_desc: dict[str, str] = {}
        step_output: dict[str, list[str]] = {}
        step_errors: list[tuple[str, str, LogLine]] = []

        # Pass 1: Collect BuildKit step metadata, per-step logs, and `#N ERROR:` entries
        for ll in lines:
            text = ll.text
            if not text.startswith("#"):
                continue

            em = _BK_STEP_ERR_RE.match(text)
            if em:
                step_errors.append((em.group("id"), em.group("msg").strip(), ll))
                continue

            hm = _BK_STEP_HDR_RE.match(text)
            if hm:
                sid = hm.group("id")
                step_desc.setdefault(sid, hm.group("desc").strip())
                continue

            om = _BK_STEP_OUT_RE.match(text)
            if om:
                sid = om.group("id")
                step_output.setdefault(sid, []).append(om.group("msg"))

        # Pass 2: Extract Dockerfile:line & summary snippets from `------` footer blocks
        dockerfile_loc: Location | None = None
        summary_stage_desc: str | None = None
        summary_stage_ctx: list[str] = []
        dockerfile_snippet: list[str] = []
        solve_err: tuple[str, LogLine] | None = None

        i = 0
        while i < n:
            text = lines[i].text
            if text.strip() == "------":
                i += 1
                if i < n:
                    sm = _BK_SUMMARY_STAGE_RE.match(lines[i].text)
                    if sm:
                        summary_stage_desc = sm.group("desc").strip()
                        i += 1
                        while i < n and lines[i].text.strip() != "------":
                            if lines[i].text.strip():
                                summary_stage_ctx.append(lines[i].text)
                            i += 1
                i += 1
                continue

            dm = _DOCKERFILE_LOC_RE.match(text.strip())
            if dm:
                dockerfile_loc = Location(
                    file=dm.group("file").strip(),
                    line=int(dm.group("line")),
                )
                # Capture optional `---` framed Dockerfile snippet immediately below
                if i + 1 < n and set(lines[i + 1].text.strip()) == {"-"} and len(lines[i + 1].text.strip()) >= 5:
                    i += 2
                    while i < n and not (
                        set(lines[i].text.strip()) == {"-"} and len(lines[i].text.strip()) >= 5
                    ):
                        if lines[i].text.strip():
                            dockerfile_snippet.append(lines[i].text)
                        i += 1
                i += 1
                continue

            svm = _BK_SOLVE_ERR_RE.match(text)
            if svm:
                solve_err = (svm.group("msg").strip(), lines[i])

            i += 1

        failures: list[FailureItem] = []

        if step_errors:
            for idx_err, (sid, err_msg, ll) in enumerate(step_errors):
                stage = step_desc.get(sid) or summary_stage_desc or f"buildkit step #{sid}"
                # Attach Dockerfile location when it matches this stage (or single failure)
                loc: Location | None = None
                if dockerfile_loc is not None and (
                    len(step_errors) == 1
                    or (summary_stage_desc and summary_stage_desc == stage)
                    or idx_err == len(step_errors) - 1
                ):
                    loc = dockerfile_loc

                ctx_raw: list[str] = []
                tail_budget = max(3, max_context - 3) if max_context > 0 else 8
                if sid in step_output and step_output[sid]:
                    ctx_raw.extend(step_output[sid][-tail_budget:])
                elif summary_stage_ctx and (len(step_errors) == 1 or summary_stage_desc == stage):
                    ctx_raw.extend(summary_stage_ctx[-tail_budget:])
                if loc is not None and dockerfile_snippet:
                    # Keep the highlighted `>>>` instruction line (plus immediate neighbor) to stay concise
                    hi = [ln for ln in dockerfile_snippet if ">>>" in ln]
                    ctx_raw.extend(hi if hi else dockerfile_snippet[:2])
                ctx_raw.append(ll.text)

                failures.append(
                    FailureItem(
                        framework=self.name,
                        target=stage,
                        message=err_msg,
                        location=loc,
                        error_type="DockerBuildError",
                        error_code=_extract_exit_code(err_msg),
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context(ctx_raw, max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
            return failures

        # Fallback: `ERROR: failed to solve: ...` without `#N ERROR:` (e.g. truncated BuildKit log)
        if solve_err is not None:
            err_msg, ll = solve_err
            stage = summary_stage_desc or "docker build"
            ctx_raw = list(summary_stage_ctx[-max(max_context, 6) :]) + list(dockerfile_snippet)
            ctx_raw.append(ll.text)
            failures.append(
                FailureItem(
                    framework=self.name,
                    target=stage,
                    message=err_msg,
                    location=dockerfile_loc,
                    error_type="DockerBuildError",
                    error_code=_extract_exit_code(err_msg),
                    step=log.step_for_line(ll.raw_line_no),
                    command=log.command_for_line(ll.raw_line_no),
                    context=fold_context(ctx_raw, max_lines=max_context),
                    raw_line_start=ll.raw_line_no,
                    raw_line_end=ll.raw_line_no,
                )
            )

        return failures
