"""Gradle and Maven (`javac`, `kotlinc`, JUnit/Surefire) failure parser."""

from __future__ import annotations

import re

from ci_triage.folding import fold_context
from ci_triage.models import CleanedLog, FailureItem, Location
from ci_triage.parsers.base import BaseParser

# Gradle Kotlin compiler errors:
# "e: file:///workspace/src/Order.kt:64:21 Unresolved reference: Foo"
# "e: file:///C:/workspace/src/Order.kt:64:21 Unresolved reference: Foo"
# "e: /workspace/src/Order.kt: (64, 21): Unresolved reference: Foo"
_KOTLIN_ERR_RE = re.compile(
    r"^e:\s+(?:file://(?:/(?=[A-Za-z]:))?)?(?P<file>(?:[A-Za-z]:)?[^\s:]+\.kts?):\s*(?:\((?P<line2>\d+),\s*(?P<col2>\d+)\):|(?P<line>\d+):(?P<col>\d+))\s+(?P<msg>.+)$"
)
# Java compiler error under Gradle:
# "src/main/java/com/acme/Api.java:42: error: cannot find symbol"
_JAVAC_ERR_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^\s:]+\.java):(?P<line>\d+)(?::(?P<col>\d+))?:\s+error:\s+(?P<msg>.+)$"
)
# Gradle test failure line:
# "com.acme.OrderServiceTest > calculatesDiscount() FAILED"
_GRADLE_TEST_FAIL_RE = re.compile(
    r"^(?P<cls>[A-Za-z0-9_.$]+)\s++>\s++(?P<method>\S(?:.*\S)?)\s++FAILED\s*$"
)
_GRADLE_AT_LOC_RE = re.compile(r"\bat\s+(?P<file>[A-Za-z0-9_.$]+\.(?:java|kt)):(?P<line>\d+)")
_GRADLE_TASK_FAIL_RE = re.compile(r"^Execution failed for task '(?P<task>[^']+)'\.")
_GRADLE_WHAT_WRONG_RE = re.compile(r"^\*\s+What went wrong:")

# Maven compiler error:
# "[ERROR] /workspace/src/Auth.java:[42,18] cannot find symbol"
_MAVEN_COMPILE_RE = re.compile(
    r"^\[ERROR\]\s+(?P<file>(?:[A-Za-z]:)?[^\s:]+\.(?:java|kt)):?\[(?P<line>\d+),(?P<col>\d+)\]\s+(?P<msg>.+)$"
)
# Maven Surefire failure/error summary line:
# "[ERROR]   OrderTest.testTax:48 expected:<10.00> but was:<10.01>"
# "[ERROR]   OrderTest.testTimeout:73 » TimeoutException timed out"
_MAVEN_SUREFIRE_RE = re.compile(
    r"^\[ERROR\]\s{2,}(?P<target>[A-Za-z0-9_.$]+):(?P<line>\d+)\s+(?P<msg>.+)$"
)
_MAVEN_GOAL_FAIL_RE = re.compile(
    r"^\[ERROR\]\s+Failed to execute goal\s+(?P<goal>\S+).*?:\s+(?P<msg>.+)$"
)


_JVM_LEAD_CHARS = frozenset("[E*e>B")


class JvmBuildParser(BaseParser):
    """Parser for Gradle and Maven compilation and test failures."""

    name = "jvm"
    aliases = ("gradle", "maven", "mvn")
    priority = 78

    def detect(self, log: CleanedLog) -> float:
        score = 0.0
        for ll in log.lines:
            text = ll.text
            if not text:
                continue
            c = text[0]
            if c in _JVM_LEAD_CHARS:
                if c == "[":
                    if text.startswith("[ERROR]"):
                        if (
                            text.startswith("[ERROR] COMPILATION ERROR")
                            or (text.find("[", 7) != -1 and _MAVEN_COMPILE_RE.match(text))
                            or (text.find(":", 7) != -1 and _MAVEN_SUREFIRE_RE.match(text))
                            or ("Failed to execute goal" in text and _MAVEN_GOAL_FAIL_RE.match(text))
                        ):
                            return 0.95
                    elif text.startswith("[INFO] BUILD FAILURE"):
                        score = max(score, 0.8)
                elif c == "E":
                    if text.startswith("Execution failed for task '") and _GRADLE_TASK_FAIL_RE.match(text):
                        return 0.95
                elif c == "*":
                    if _GRADLE_WHAT_WRONG_RE.match(text):
                        return 0.95
                elif c == "e":
                    if text.startswith("e:") and _KOTLIN_ERR_RE.match(text):
                        return 0.95
                elif c == ">":
                    if text.startswith("> Task :"):
                        score = max(score, 0.8)
                elif c == "B":
                    if text.startswith("BUILD FAILED in "):
                        score = max(score, 0.8)
            if "FAILED" in text and ">" in text and _GRADLE_TEST_FAIL_RE.match(text):
                return 0.95

        if score == 0.0:
            for _ln, cmd, _grp in log.commands:
                if re.search(r"\b(?:gradle|gradlew|mvn|mvnw)\b", cmd):
                    score = max(score, 0.35)
                    break
        return score

    def _is_maven(self, log: CleanedLog) -> bool:
        for ll in log.lines:
            if ll.text.startswith(("[ERROR] ", "[INFO] BUILD ")):
                return True
        for _ln, cmd, _grp in log.commands:
            if re.search(r"\b(?:mvn|mvnw)\b", cmd):
                return True
        return False

    def parse(self, log: CleanedLog, *, max_context: int = 8) -> list[FailureItem]:
        if self._is_maven(log):
            items = self._parse_maven(log, max_context=max_context)
            if items:
                return items
        return self._parse_gradle(log, max_context=max_context)

    def _parse_gradle(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            ll = lines[i]
            text = ll.text

            # Kotlin compiler error
            km = _KOTLIN_ERR_RE.match(text)
            if km:
                lineno = int(km.group("line") or km.group("line2"))
                col = int(km.group("col") or km.group("col2"))
                loc = Location(file=km.group("file").strip(), line=lineno, column=col)
                items.append(
                    FailureItem(
                        framework="gradle",
                        target=loc.format(),
                        message=km.group("msg").strip(),
                        location=loc,
                        error_type="KotlinCompileError",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=[text],
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                i += 1
                continue

            # javac error under Gradle
            jm = _JAVAC_ERR_RE.match(text)
            if jm:
                loc = Location(
                    file=jm.group("file").strip(),
                    line=int(jm.group("line")),
                    column=int(jm.group("col")) if jm.group("col") else None,
                )
                ctx_lines = [text]
                end_line = ll.raw_line_no
                j = i + 1
                while j < n and lines[j].text.startswith("  "):
                    ctx_lines.append(lines[j].text)
                    end_line = lines[j].raw_line_no
                    j += 1
                items.append(
                    FailureItem(
                        framework="gradle",
                        target=loc.format(),
                        message=jm.group("msg").strip(),
                        location=loc,
                        error_type="JavaCompileError",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context(ctx_lines, max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=end_line,
                    )
                )
                i = j
                continue

            # Gradle JUnit test failure
            tm = _GRADLE_TEST_FAIL_RE.match(text)
            if tm:
                target = f"{tm.group('cls')} > {tm.group('method').strip()}"
                start_line = ll.raw_line_no
                end_line = start_line
                ctx_lines = [text]
                loc: Location | None = None
                msg = "Gradle test failed"
                err_type = "JUnitFailure"
                j = i + 1
                while j < n:
                    nt = lines[j].text
                    if not nt.strip() or _GRADLE_TEST_FAIL_RE.match(nt) or nt.startswith(("> Task ", "* What")):
                        break
                    if nt.startswith("    "):
                        stripped = nt.strip()
                        ctx_lines.append(stripped)
                        end_line = lines[j].raw_line_no
                        if msg == "Gradle test failed" and not stripped.startswith("at "):
                            if ":" in stripped:
                                head, rest = stripped.split(":", 1)
                                if head.endswith(("Error", "Exception", "Failure")):
                                    err_type = head.rsplit(".", 1)[-1]
                                    msg = rest.strip() or stripped
                                else:
                                    msg = stripped
                            else:
                                msg = stripped
                        am = _GRADLE_AT_LOC_RE.search(stripped)
                        if am and loc is None:
                            loc = Location(file=am.group("file"), line=int(am.group("line")))
                        j += 1
                        continue
                    break

                items.append(
                    FailureItem(
                        framework="gradle",
                        target=target,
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
                i = j
                continue

            i += 1

        if items:
            return items

        # Fallback: capture Gradle `* What went wrong:` task failure
        for idx, ll in enumerate(lines):
            fm = _GRADLE_TASK_FAIL_RE.match(ll.text)
            if fm:
                task = fm.group("task")
                ctx_lines = [ll.text]
                end_line = ll.raw_line_no
                for nxt in lines[idx + 1 : idx + 6]:
                    if not nxt.text.strip() or nxt.text.startswith("* Try:"):
                        break
                    ctx_lines.append(nxt.text)
                    end_line = nxt.raw_line_no
                msg = ctx_lines[1].lstrip("> ").strip() if len(ctx_lines) > 1 else ll.text
                items.append(
                    FailureItem(
                        framework="gradle",
                        target=task,
                        message=msg,
                        error_type="GradleTaskFailure",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context(ctx_lines, max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=end_line,
                    )
                )

        return items

    def _parse_maven(self, log: CleanedLog, *, max_context: int) -> list[FailureItem]:
        lines = log.lines
        n = len(lines)
        items: list[FailureItem] = []
        i = 0

        while i < n:
            ll = lines[i]
            text = ll.text

            # Maven compiler error
            cm = _MAVEN_COMPILE_RE.match(text)
            if cm:
                loc = Location(
                    file=cm.group("file").strip(),
                    line=int(cm.group("line")),
                    column=int(cm.group("col")),
                )
                ctx_lines = [text]
                end_line = ll.raw_line_no
                j = i + 1
                while j < n and lines[j].text.startswith("[ERROR]   "):
                    ctx_lines.append(lines[j].text)
                    end_line = lines[j].raw_line_no
                    j += 1
                items.append(
                    FailureItem(
                        framework="maven",
                        target=loc.format(),
                        message=cm.group("msg").strip(),
                        location=loc,
                        error_type="MavenCompileError",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=fold_context(ctx_lines, max_lines=max_context),
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=end_line,
                    )
                )
                i = j
                continue

            # Maven Surefire failure / error line
            sm = _MAVEN_SUREFIRE_RE.match(text)
            if sm:
                target = sm.group("target").strip()
                lineno = int(sm.group("line"))
                msg = sm.group("msg").strip()
                cls_name = target.split(".", 1)[0]
                loc = Location(file=f"{cls_name}.java", line=lineno)
                items.append(
                    FailureItem(
                        framework="maven",
                        target=target,
                        message=msg,
                        location=loc,
                        error_type="MavenSurefireFailure",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=[text],
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )
                i += 1
                continue

            i += 1

        if items:
            return items

        # Fallback: `[ERROR] Failed to execute goal ...`
        for ll in lines:
            gm = _MAVEN_GOAL_FAIL_RE.match(ll.text)
            if gm:
                items.append(
                    FailureItem(
                        framework="maven",
                        target=gm.group("goal").strip(),
                        message=gm.group("msg").strip(),
                        error_type="MavenGoalFailure",
                        step=log.step_for_line(ll.raw_line_no),
                        command=log.command_for_line(ll.raw_line_no),
                        context=[ll.text],
                        raw_line_start=ll.raw_line_no,
                        raw_line_end=ll.raw_line_no,
                    )
                )

        return items
