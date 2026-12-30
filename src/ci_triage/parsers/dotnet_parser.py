"""Dotnet (`dotnet build`, `msbuild`, `dotnet test` xUnit/NUnit/MSTest) failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# MSBuild / Roslyn compiler error with file location:
# "src/Api/Order.cs(42,15): error CS0246: The type or namespace name 'Foo' could not be found [src/Api/Api.csproj]"
# "  C:\repo\src\Api\Order.cs(42,15,42,22): error CS1002: ; expected [C:\repo\Api.csproj]"
# Explicitly excludes TypeScript `TS\d+` codes so `tsc` logs are never misclassified.
_MSBUILD_FILE_ERR_RE = re.compile(
    r"^\s*(?P<file>[^\s(][^()]*?)\((?P<line>\d+)(?:,(?P<col>\d+)(?:,\d+,\d+)?)?\):\s+"
    r"error\s+(?P<code>(?!TS\d)[A-Z]{2,8}\d{4,5}):\s+(?P<msg>.+)$"
)

# MSBuild / NuGet / CSC project-level error without (line,col):
# "MSBUILD : error MSB1009: Project file does not exist."
# "src/Api/Api.csproj : error NU1101: Unable to find package Foo.Bar. [/workspace/Api.sln]"
# "C:\repo\Api.csproj : error NU1101: Unable to find package Foo.Bar."
_MSBUILD_PROJ_ERR_RE = re.compile(
    r"^\s*(?P<source>MSBUILD|CSC|VBC|FSC|(?:[A-Za-z]:)?[^\s:]+\.(?:csproj|fsproj|vbproj|sln|props|targets))\s*:\s*"
    r"error\s+(?P<code>(?!TS\d)[A-Z]{2,8}\d{4,5}):\s+(?P<msg>.+)$"
)

# Trailing MSBuild project suffix: " [/workspace/src/Api/Api.csproj]"
_MSBUILD_PROJ_SUFFIX_RE = re.compile(
    r"\s+\[[^\]]+\.(?:csproj|fsproj|vbproj|sln|props|targets)(?:::[^\]]+)?\]\s*$"
)

# `dotnet test` console logger failure line (xUnit / NUnit / MSTest):
# "  Failed Acme.Tests.OrderTests.CalculatesDiscount [142 ms]"
# "  Failed Acme.Tests.OrderTests.ValidatesCode(code: \"EXPIRED\") [< 1 ms]"
# "  X Acme.Tests.OrderTests.CalculatesDiscount [142ms]"
_DOTNET_TEST_FAIL_RE = re.compile(
    r"^\s*(?:Failed|X)\s+(?P<test>[A-Za-z_][A-Za-z0-9_.+`<>]+(?:\([^)]*\))?)\s+"
    r"\[(?P<dur><?\s*\d+(?:\.\d+)?\s*(?:ms|s|m(?:\s+\d+\s*s)?))\]\s*$"
)

# `dotnet test` failure line without inline duration (must be followed by Error Message/Stack Trace)
_DOTNET_TEST_FAIL_NODUR_RE = re.compile(
    r"^\s*Failed\s+(?P<test>[A-Za-z_][A-Za-z0-9_.+`<>]+(?:\([^)]*\))?)\s*$"
)

# xUnit runner format: "[xUnit.net 00:00:01.42]     Acme.Tests.OrderTests.Foo [FAIL]"
_XUNIT_FAIL_RE = re.compile(
    r"^\[xUnit\.net\s+\d{2}:\d{2}:\d{2}\.\d+\]\s+(?P<test>[A-Za-z_][A-Za-z0-9_.+`<>]+(?:\([^)]*\))?)\s+\[FAIL\]\s*$"
)

# xUnit runner detail line: "[xUnit.net 00:00:01.42]       Assert.Equal() Failure"
_XUNIT_DETAIL_RE = re.compile(
    r"^\[xUnit\.net\s+\d{2}:\d{2}:\d{2}\.\d+\]\s{4,}(?P<body>.*)$"
)

# `dotnet test` passing line: "  Passed Acme.Tests.OrderTests.Ok [12 ms]"
_DOTNET_TEST_PASS_RE = re.compile(
    r"^\s*(?:Passed|Skipped)\s+[A-Za-z_][A-Za-z0-9_.+`<>]+(?:\([^)]*\))?\s+\[[^\]]+\]\s*$"
)

# `dotnet test` summary line:
# "Failed!  - Failed:     2, Passed:  1540, Skipped:     0, Total:  1542, Duration: 12 s - Acme.Tests.dll (net8.0)"
_DOTNET_TEST_SUMMARY_RE = re.compile(
    r"^(?:Failed|Passed)!\s+-\s+Failed:\s+\d+,\s+Passed:\s+\d+,\s+Skipped:\s+\d+,\s+Total:\s+\d+"
)

# Exception header inside Error Message:
# "System.InvalidOperationException : Sequence contains no elements"
# "System.NullReferenceException: Object reference not set to an instance of an object."
_DOTNET_EXC_RE = re.compile(
    r"^(?P<exc>(?:[A-Za-z_][A-Za-z0-9_]*\.)+[A-Za-z_][A-Za-z0-9_]*(?:Exception|Error|Failure))\s*:\s*(?P<msg>.*)$"
)

_FRAMEWORK_FRAME_PREFIXES = (
    "System.",
    "Microsoft.VisualStudio.TestTools.",
    "Microsoft.TestPlatform.",
    "Xunit.",
    "NUnit.",
    "FluentAssertions.",
)

_BUILD_SUMMARY_STOP_PREFIXES = (
    "Failed!",
    "Passed!",
    "Total tests:",
    "Test Run Failed.",
    "Test Run Successful.",
    "Build FAILED.",
    "Build succeeded.",
    "Process completed with exit code",
)


def _is_framework_frame(func: str) -> bool:
    return func.startswith(_FRAMEWORK_FRAME_PREFIXES)


def _classify_msbuild_error_type(code: str) -> str:
    if code.startswith(("MSB", "NU", "NETSDK")):
        return "MsBuildError"
    return "DotnetCompileError"


def _extract_test_error_info(msg_lines: list[str]) -> tuple[str, str]:
    """Derive (error_type, concise_message) from Error Message lines."""
    cleaned = [m.strip() for m in msg_lines if m.strip()]
    if not cleaned:
        return "DotnetTestFailure", "dotnet test failed"

    first = cleaned[0]
    em = _DOTNET_EXC_RE.match(first)
    if em:
        exc_short = em.group("exc").rsplit(".", 1)[-1]
        rest = em.group("msg").strip()
        if not rest and len(cleaned) > 1:
            rest = cleaned[1]
        return exc_short, rest or first

    # Combine concise Expected/Actual lines for xUnit / NUnit / MSTest assertions
    if len(cleaned) >= 2 and any(
        line.startswith(("Expected:", "Actual:", "But was:")) for line in cleaned[1:4]
    ):
        summary_parts = [first]
        for extra in cleaned[1:4]:
            if extra.startswith(("Expected:", "Actual:", "But was:")):
                summary_parts.append(" ".join(extra.split()))
        err_type = "AssertionFailure" if "Assert" in first else "DotnetTestFailure"
        return err_type, " | ".join(summary_parts)

    err_type = "AssertionFailure" if "Assert" in first else "DotnetTestFailure"
    return err_type, first


def _strip_msbuild_proj_suffix(msg: str) -> str:
    """Strip trailing `[project.csproj]` suffix from an MSBuild diagnostic message."""
    s = msg.strip()
    if s.endswith("]"):
        s = _MSBUILD_PROJ_SUFFIX_RE.sub("", s).strip()
    return s


def _extract_stack_location(stack_lines: list[str]) -> Location | None:
    """Return the first user-code .cs/.fs/.vb frame location from a .NET stack trace."""
    fallback: Location | None = None
    for line in stack_lines:
        if ":line " not in line or " in " not in line:
            continue
        head, sep, line_part = line.rpartition(":line ")
        if not sep:
            continue
        line_str = line_part.strip()
        if not line_str.isdigit():
            continue
        func_part, sep2, file_part = head.rpartition(" in ")
        if not sep2:
            continue
        fpath = file_part.strip()
        if not fpath.lower().endswith((".cs", ".fs", ".vb")):
            continue
        func_stripped = func_part.strip()
        if not func_stripped.startswith("at "):
            continue
        func = func_stripped[3:].strip()
        if not func:
            continue
        loc = Location(
            file=fpath,
            line=int(line_str),
            function=func,
        )
        if not _is_framework_frame(func):
            return loc
        if fallback is None:
            fallback = loc
    return fallback


class DotnetParser(BaseParser):
    """Parser for MSBuild/Roslyn compiler errors and `dotnet test` (xUnit/NUnit/MSTest) failures."""

    name = "dotnet"
    aliases = ("msbuild", "csharp", "xunit", "nunit")
    priority = 79

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        msbuild_file_match = _MSBUILD_FILE_ERR_RE.match
        msbuild_proj_match = _MSBUILD_PROJ_ERR_RE.match
        test_fail_match = _DOTNET_TEST_FAIL_RE.match
        xunit_fail_match = _XUNIT_FAIL_RE.match
        summary_match = _DOTNET_TEST_SUMMARY_RE.match
        test_pass_match = _DOTNET_TEST_PASS_RE.match
        banner_prefixes = (
            "MSBuild version ",
            "Determining projects to restore...",
            "All projects are up-to-date for restore.",
            "Test run for ",
            "VSTest version ",
            "Microsoft (R) Test Execution Command Line Tool",
        )
        lead_chars = frozenset("[FPXMDATVBS \t\r\n\v\f")
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            if ": error " in text and (msbuild_file_match(text) or msbuild_proj_match(text)):
                return 1.0
            ch = text[0]
            if ch not in lead_chars and ch <= "\x7f":
                continue
            if ch == "[":
                if text.startswith("[xUnit.net ") and xunit_fail_match(text):
                    return 1.0
            elif ch == "F":
                if "[" in text and text.startswith("Failed ") and test_fail_match(text):
                    return 1.0
                if text.startswith("Failed!") and summary_match(text):
                    return 0.95
            elif ch == "P":
                if text.startswith("Passed!") and summary_match(text):
                    return 0.95
                if score < 0.7 and "[" in text and text.startswith("Passed ") and test_pass_match(text):
                    score = 0.7
            elif ch == "X":
                if "[" in text and text.startswith("X ") and test_fail_match(text):
                    return 1.0
            elif ch == " " or ch == "\t" or ch > "\x7f" or ch in "\r\n\v\f":
                if "[" in text:
                    if ("Failed " in text or "X " in text) and test_fail_match(text):
                        return 1.0
                    if score < 0.7 and ("Passed " in text or "Skipped " in text) and test_pass_match(text):
                        score = 0.7
                elif score < 0.75 and "Build FAILED." in text and text.strip() == "Build FAILED.":
                    score = 0.75
            elif ch in "MDATV":
                if score < 0.8 and text.startswith(banner_prefixes):
                    score = 0.8
            elif ch == "B":
                if score < 0.75 and text.strip() == "Build FAILED.":
                    score = 0.75
            elif ch == "S":
                if score < 0.7 and "[" in text and text.startswith("Skipped ") and test_pass_match(text):
                    score = 0.7

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(
                    r"\b(?:dotnet|msbuild|vstest\.console|xunit\.console|nunit3-console)\b",
                    cmd,
                ):
                    score = max(score, 0.35)
                    break
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        failures: list[FailureItem] = []
        failures.extend(self._parse_msbuild_errors(log, max_context=max_context))
        failures.extend(self._parse_dotnet_tests(log, max_context=max_context))
        return failures

    def _parse_msbuild_errors(
        self,
        log: CleanedLog,
        *,
        max_context: int,
    ) -> list[FailureItem]:
        lines = log.lines
        items: list[FailureItem] = []

        # Track non-annotated errors so GHA ##[error] echoes are not double-counted
        seen_non_annotated: set[tuple[str, int | None, int | None, str]] = set()
        for ll in lines:
            if ll.annotation == "error" or ": error " not in ll.text:
                continue
            fm = _MSBUILD_FILE_ERR_RE.match(ll.text)
            if fm:
                seen_non_annotated.add(
                    (
                        fm.group("file").strip(),
                        int(fm.group("line")),
                        int(fm.group("col")) if fm.group("col") else None,
                        fm.group("code"),
                    )
                )
                continue
            pm = _MSBUILD_PROJ_ERR_RE.match(ll.text)
            if pm:
                seen_non_annotated.add((pm.group("source").strip(), None, None, pm.group("code")))

        # MSBuild prints errors once during compilation and repeats them verbatim
        # under `Build FAILED.`. Skip exact repeats inside the summary footer.
        seen_before_summary: set[tuple[str, int | None, int | None, str, str]] = set()
        in_build_summary = False

        for ll in lines:
            text = ll.text
            stripped = text.strip()
            if stripped == "Build FAILED.":
                in_build_summary = True
                continue
            if stripped.startswith(("Time Elapsed ", "Determining projects to restore")):
                in_build_summary = False
                continue

            if ": error " not in text:
                continue

            fm = _MSBUILD_FILE_ERR_RE.match(text)
            if fm:
                fpath = fm.group("file").strip()
                lineno = int(fm.group("line"))
                col = int(fm.group("col")) if fm.group("col") else None
                code = fm.group("code")
                msg = _strip_msbuild_proj_suffix(fm.group("msg"))

                if ll.annotation == "error" and (fpath, lineno, col, code) in seen_non_annotated:
                    continue
                summary_key = (fpath, lineno, col, code, msg)
                if in_build_summary and summary_key in seen_before_summary:
                    continue
                if not in_build_summary:
                    seen_before_summary.add(summary_key)

                loc = Location(file=fpath, line=lineno, column=col)
                items.append(
                    FailureItem(
                        framework=self.name,
                        target=loc.format(),
                        message=msg,
                        location=loc,
                        error_type=_classify_msbuild_error_type(code),
                        error_code=code,
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context([stripped], max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                continue

            pm = _MSBUILD_PROJ_ERR_RE.match(text)
            if pm:
                src = pm.group("source").strip()
                code = pm.group("code")
                msg = _strip_msbuild_proj_suffix(pm.group("msg"))

                if ll.annotation == "error" and (src, None, None, code) in seen_non_annotated:
                    continue
                summary_key = (src, None, None, code, msg)
                if in_build_summary and summary_key in seen_before_summary:
                    continue
                if not in_build_summary:
                    seen_before_summary.add(summary_key)

                loc = Location(file=src) if "." in src else None
                items.append(
                    FailureItem(
                        framework=self.name,
                        target=f"{src} ({code})" if loc is None else src,
                        message=msg,
                        location=loc,
                        error_type=_classify_msbuild_error_type(code),
                        error_code=code,
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context([stripped], max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )

        return items

    def _parse_dotnet_tests(
        self,
        log: CleanedLog,
        *,
        max_context: int,
    ) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            ll = lines[i]
            text = ll.text

            # Style 1: `dotnet test` console logger (`  Failed Ns.Class.Method [142 ms]`)
            test_name: str | None = None
            is_xunit_prefix = False

            if "Failed " in text or "X " in text:
                fm = _DOTNET_TEST_FAIL_RE.match(text)
                if fm:
                    test_name = fm.group("test").strip()
                else:
                    nd = _DOTNET_TEST_FAIL_NODUR_RE.match(text)
                    if nd and i + 1 < n:
                        nxt_s = lines[i + 1].text.strip()
                        if nxt_s in ("Error Message:", "Stack Trace:"):
                            test_name = nd.group("test").strip()

            if test_name is None and "[xUnit.net " in text:
                xm = _XUNIT_FAIL_RE.match(text)
                if xm:
                    test_name = xm.group("test").strip()
                    is_xunit_prefix = True

            if test_name is None:
                i += 1
                continue

            start_line = ll.raw_line_no
            end_line = start_line
            ctx_lines: list[str] = [text.strip()]
            msg_lines: list[str] = []
            stack_lines: list[str] = []
            section = "header"  # "header" | "error" | "stack" | "stdout"
            i += 1

            while i < n:
                cur = lines[i]
                ctext = cur.text
                cstripped = ctext.strip()

                if is_xunit_prefix:
                    if not ctext.startswith("[xUnit.net "):
                        break
                    if _XUNIT_FAIL_RE.match(ctext) or "[PASS]" in ctext or "Finished:" in ctext:
                        break
                    dm = _XUNIT_DETAIL_RE.match(ctext)
                    if not dm:
                        break
                    body = dm.group("body").strip()
                    end_line = cur.raw_line_no
                    if body == "Stack Trace:":
                        section = "stack"
                        ctx_lines.append("Stack Trace:")
                    elif body == "Output:":
                        section = "stdout"
                    elif section == "stack":
                        if body:
                            stack_lines.append(body)
                            ctx_lines.append(body)
                    elif section != "stdout":
                        if body:
                            msg_lines.append(body)
                            ctx_lines.append(body)
                    i += 1
                    continue

                # Standard `dotnet test` console logger continuation
                if not cstripped:
                    # Peek ahead: blank line ends block unless Error Message / Stack Trace / indented body follows
                    if i + 1 < n:
                        peek = lines[i + 1].text
                        peek_s = peek.strip()
                        if peek_s in ("Error Message:", "Stack Trace:", "Standard Output Messages:"):
                            i += 1
                            continue
                        if section in ("error", "stack") and peek.startswith("   ") and not (
                            _DOTNET_TEST_FAIL_RE.match(peek)
                            or _DOTNET_TEST_PASS_RE.match(peek)
                            or _DOTNET_TEST_SUMMARY_RE.match(peek)
                            or peek_s.startswith(_BUILD_SUMMARY_STOP_PREFIXES)
                        ):
                            i += 1
                            continue
                    break

                if (
                    _DOTNET_TEST_FAIL_RE.match(ctext)
                    or _DOTNET_TEST_PASS_RE.match(ctext)
                    or _DOTNET_TEST_SUMMARY_RE.match(ctext)
                    or _XUNIT_FAIL_RE.match(ctext)
                    or cstripped.startswith(_BUILD_SUMMARY_STOP_PREFIXES)
                ):
                    break

                if cstripped == "Error Message:":
                    section = "error"
                    ctx_lines.append(cstripped)
                    end_line = cur.raw_line_no
                    i += 1
                    continue
                if cstripped == "Stack Trace:":
                    section = "stack"
                    ctx_lines.append(cstripped)
                    end_line = cur.raw_line_no
                    i += 1
                    continue
                if cstripped in ("Standard Output Messages:", "Standard Error Messages:"):
                    section = "stdout"
                    end_line = cur.raw_line_no
                    i += 1
                    continue

                if ctext.startswith((" ", "\t")):
                    end_line = cur.raw_line_no
                    if section == "error":
                        msg_lines.append(cstripped)
                        ctx_lines.append(cstripped)
                    elif section == "stack":
                        stack_lines.append(cstripped)
                        ctx_lines.append(cstripped)
                    elif section == "header":
                        # Some minimal runners emit error text directly indented under Failed
                        msg_lines.append(cstripped)
                        ctx_lines.append(cstripped)
                    i += 1
                    continue

                break

            err_type, msg = _extract_test_error_info(msg_lines)
            loc = _extract_stack_location(stack_lines)
            # Also check msg_lines in case stack trace lines appeared inline
            if loc is None:
                loc = _extract_stack_location(msg_lines)

            items.append(
                FailureItem(
                    framework=self.name,
                    target=test_name,
                    message=msg,
                    location=loc,
                    error_type=err_type,
                    step=log.step_for_line(start_line),
                    command=log.command_for_line(start_line),
                    context=fold_context(ctx_lines, max_lines=max_context),
                    raw_line_start=start_line,
                    raw_line_end=end_line,
                )
            )

        return items
