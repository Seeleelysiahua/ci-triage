"""Native C/C++ (GCC/Clang/MSVC), Linker, CMake, and CTest failure parser (`CppBuildParser`).

Strictly Python 3.11+ stdlib only, zero-ReDoS linear regexes, full Windows and
POSIX path support.
"""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

_CPP_EXTS = r"(?:c|cc|cpp|cxx|c\+\+|h|hh|hpp|hxx|inl|cu|cuh|m|mm)"

# GCC / Clang: `src/foo.cpp:42:15: error: undeclared identifier`
_GCC_CLANG_ERR_RE = re.compile(
    rf"^(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:()]+?\.{_CPP_EXTS}):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?:fatal\s+)?error:\s*(?P<msg>.+)$",
    re.IGNORECASE,
)

# MSVC compiler: `C:\repo\src\foo.cpp(42,15): error C2065: ...` or `foo.cpp(42): fatal error C1083: ...`
_MSVC_ERR_RE = re.compile(
    rf"^(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s()]+?\.{_CPP_EXTS})\((?P<line>\d+)(?:,(?P<col>\d+))?\)\s*:\s*(?:fatal\s+)?error\s+(?P<code>[A-Z]+\d+)\s*:\s*(?P<msg>.+)$",
    re.IGNORECASE,
)

# MSVC linker: `foo.obj : error LNK2019: unresolved external symbol ...` (strictly O(N))
_MSVC_LNK_RE = re.compile(
    r"^(?P<obj>[^\s:][^:]*):\s*(?:fatal\s+)?error\s+(?P<code>LNK\d+)\s*:\s*(?P<msg>.+)$",
    re.IGNORECASE,
)

# GNU/LLD/Apple ld linker errors
_GNU_LD_UNDEF_RE = re.compile(
    r"^(?:(?P<file>(?:[A-Za-z]:[\\/]|/)?[^\s:()]+):(?P<line>\d+):\s*)?(?:undefined reference to\s+(?P<sym>.+)|ld:\s*(?P<ldmsg>symbol\(s\) not found.*|cannot find -l\S+.*))$"
)

# CMake error: `CMake Error at CMakeLists.txt:28 (find_package):`
_CMAKE_ERR_RE = re.compile(
    r"^CMake Error(?:\s+at\s+(?P<file>[^\s:()]+):(?P<line>\d+)(?:\s+\((?P<cmd>[^)]+)\))?)?:\s*(?P<msg>.*)$"
)

# CTest summary: `The following tests FAILED:` followed by `  3 - auth_unit_test (Failed)`
_CTEST_FAIL_HDR_RE = re.compile(r"^The following tests FAILED:$")
_CTEST_ITEM_RE = re.compile(
    r"^\s*(?P<num>\d+)\s*-\s*(?P<name>\S+)\s*\((?P<reason>[^)]+)\)\s*$"
)
_CTEST_OK_RE = re.compile(r"^100%\s+tests passed,\s+0\s+tests failed\b")


class CppBuildParser(BaseParser):
    """Parser for C/C++ (GCC/Clang/MSVC), Linker, CMake, and CTest CI failures."""

    name = "cpp"
    aliases = ("gcc", "clang", "msvc", "cmake", "ctest", "ninja")
    priority = 48

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        has_ld_only = False
        has_swift_xcode = False
        for ll in log.lines:
            text = ll.text.strip()
            if not text:
                continue
            if (
                text == "** BUILD FAILED **"
                or text.startswith("Building for debugging")
                or ".swift:" in text
            ):
                has_swift_xcode = True
            if text.startswith("CMake Error") and _CMAKE_ERR_RE.match(text):
                score = max(score, 0.92)
                continue
            if text == "The following tests FAILED:":
                score = max(score, 0.92)
                continue
            if ":" in text and ("error" in text or "ERROR" in text or "Error" in text):
                if "(" in text and _MSVC_ERR_RE.match(text):
                    return 0.95
                if ("LNK" in text or "lnk" in text) and _MSVC_LNK_RE.match(text):
                    return 0.95
                if _GCC_CLANG_ERR_RE.match(text):
                    score = max(score, 0.90)
                    continue
            if "undefined reference to " in text:
                score = max(score, 0.85)
            elif text.startswith("ld: symbol(s) not found"):
                has_ld_only = True
            elif text.startswith("100%") and _CTEST_OK_RE.match(text):
                score = max(score, 0.35)
        if has_ld_only and not has_swift_xcode:
            score = max(score, 0.85)
        return score

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            text = lines[i].text.strip()
            if not text:
                i += 1
                continue

            # 1. CMake Error block
            cm = _CMAKE_ERR_RE.match(text)
            if cm:
                file_p = cm.group("file")
                line_no = int(cm.group("line")) if cm.group("line") else None
                cmd = cm.group("cmd")
                loc = Location(file=file_p, line=line_no, function=cmd) if file_p else None
                target = f"{file_p}:{line_no}" if file_p and line_no else (file_p or "CMake")

                ctx = [lines[i].text]
                msg_parts: list[str] = []
                if cm.group("msg").strip():
                    msg_parts.append(cm.group("msg").strip())
                end_raw = lines[i].raw_line_no
                j = i + 1
                while j < n and j <= i + 16:
                    nxt = lines[j].text
                    nxt_s = nxt.strip()
                    if not nxt_s:
                        break
                    if (
                        nxt_s.startswith(("CMake Error", "-- Configuring incomplete", "Call Stack"))
                        or _GCC_CLANG_ERR_RE.match(nxt_s)
                        or _MSVC_ERR_RE.match(nxt_s)
                    ):
                        break
                    ctx.append(nxt)
                    if len(msg_parts) < 2:
                        msg_parts.append(nxt_s)
                    end_raw = lines[j].raw_line_no
                    j += 1

                items.append(
                    FailureItem(
                        framework="cpp",
                        target=target,
                        message=" ".join(msg_parts) or "CMake configuration failed",
                        location=loc,
                        error_type="CMakeError",
                        step=lines[i].group,
                        context=fold_context(ctx, max_lines=max_context),
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=end_raw,
                    )
                )
                i = j
                continue

            # 2. CTest failure summary list
            if _CTEST_FAIL_HDR_RE.match(text):
                j = i + 1
                while j < n:
                    ct_m = _CTEST_ITEM_RE.match(lines[j].text)
                    if not ct_m:
                        break
                    tname = ct_m.group("name")
                    reason = ct_m.group("reason").strip()
                    items.append(
                        FailureItem(
                            framework="cpp",
                            target=tname,
                            message=f"CTest #{ct_m.group('num')} failed ({reason})",
                            location=None,
                            error_type=f"CTest:{reason}",
                            step=lines[j].group,
                            context=[lines[j].text][:max_context] if max_context > 0 else [],
                            raw_line_start=lines[j].raw_line_no,
                            raw_line_end=lines[j].raw_line_no,
                        )
                    )
                    j += 1
                i = j
                continue

            # 3. MSVC compiler error
            mv = _MSVC_ERR_RE.match(text)
            if mv:
                file_p = mv.group("file")
                line_no = int(mv.group("line"))
                col_no = int(mv.group("col")) if mv.group("col") else None
                code = mv.group("code").upper()
                msg = mv.group("msg").strip()
                items.append(
                    FailureItem(
                        framework="cpp",
                        target=f"{file_p}:{line_no}",
                        message=msg,
                        location=Location(file=file_p, line=line_no, column=col_no),
                        error_type="MSVCError",
                        error_code=code,
                        step=lines[i].group,
                        context=[lines[i].text][:max_context] if max_context > 0 else [],
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=lines[i].raw_line_no,
                    )
                )
                i += 1
                continue

            # 4. MSVC linker error
            lnk = _MSVC_LNK_RE.match(text) if "LNK" in text.upper() else None
            if lnk:
                obj = lnk.group("obj").strip()
                code = lnk.group("code").upper()
                msg = lnk.group("msg").strip()
                items.append(
                    FailureItem(
                        framework="cpp",
                        target=obj,
                        message=msg,
                        location=None,
                        error_type="LinkerError",
                        error_code=code,
                        step=lines[i].group,
                        context=[lines[i].text][:max_context] if max_context > 0 else [],
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=lines[i].raw_line_no,
                    )
                )
                i += 1
                continue

            # 5. GCC / Clang compiler error
            gm = _GCC_CLANG_ERR_RE.match(text)
            if gm:
                file_p = gm.group("file")
                line_no = int(gm.group("line"))
                col_no = int(gm.group("col")) if gm.group("col") else None
                msg = gm.group("msg").strip()

                ctx = [lines[i].text]
                end_raw = lines[i].raw_line_no
                j = i + 1
                while j < n and j <= i + 6:
                    nxt = lines[j].text
                    nxt_s = nxt.strip()
                    if not nxt_s:
                        break
                    if (
                        _GCC_CLANG_ERR_RE.match(nxt_s)
                        or _MSVC_ERR_RE.match(nxt_s)
                        or _CMAKE_ERR_RE.match(nxt_s)
                        or nxt_s.startswith(("ninja:", "make:", "FAILED:", "["))
                    ):
                        break
                    if "|" in nxt or "^" in nxt or nxt_s.startswith("note:"):
                        ctx.append(nxt)
                        end_raw = lines[j].raw_line_no
                        j += 1
                        continue
                    break

                items.append(
                    FailureItem(
                        framework="cpp",
                        target=f"{file_p}:{line_no}",
                        message=msg,
                        location=Location(file=file_p, line=line_no, column=col_no),
                        error_type="CompileError",
                        step=lines[i].group,
                        context=fold_context(ctx, max_lines=max_context),
                        raw_line_start=lines[i].raw_line_no,
                        raw_line_end=end_raw,
                    )
                )
                i = j
                continue

            # 6. GNU / LLD / Apple ld linker error
            if "undefined reference to " in text or text.startswith("ld: "):
                lm = _GNU_LD_UNDEF_RE.match(text)
                if lm:
                    file_p = lm.group("file")
                    line_no = int(lm.group("line")) if lm.group("line") else None
                    loc = Location(file=file_p, line=line_no) if file_p else None
                    msg = (
                        f"undefined reference to {lm.group('sym').strip()}"
                        if lm.group("sym")
                        else lm.group("ldmsg").strip()
                    )
                    target = f"{file_p}:{line_no}" if file_p and line_no else "linker"
                    items.append(
                        FailureItem(
                            framework="cpp",
                            target=target,
                            message=msg,
                            location=loc,
                            error_type="LinkerError",
                            step=lines[i].group,
                            context=[lines[i].text][:max_context] if max_context > 0 else [],
                            raw_line_start=lines[i].raw_line_no,
                            raw_line_end=lines[i].raw_line_no,
                        )
                    )
                    i += 1
                    continue

            i += 1

        return items
