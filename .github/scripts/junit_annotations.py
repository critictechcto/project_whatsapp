"""Turn a JUnit XML report into GitHub annotations, which are public without a login.

Usage: python3 junit_annotations.py <report.xml> <label> [path prefix]

Prints one ``::notice::`` with the passed/failed/skipped counts first, then ``::error`` for the
first few failures (GitHub keeps at most 10 error annotations per step). Standard library only.
It prints test ids and the first line of each failure message, never environment values.
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_ERRORS = 8
MAX_MESSAGE = 200


def escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(value: str) -> str:
    return escape_data(value).replace(":", "%3A").replace(",", "%2C")


def first_line(text: str) -> str:
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()[:MAX_MESSAGE]
    return ""


def main() -> int:
    report, label = Path(sys.argv[1]), sys.argv[2]
    prefix = sys.argv[3] if len(sys.argv) > 3 else ""
    if not report.exists():
        missing = f"No test report was written ({report.name})."
        print(f"::error title={escape_property(label)}::{missing}")
        return 0
    # The report is written by this CI run's own test runner, not untrusted input.
    root = ET.parse(report).getroot()  # noqa: S314
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")

    tests = failed = skipped = 0
    failures: list[tuple[str, str, str, str]] = []
    for suite in suites:
        for case in suite.iter("testcase"):
            tests += 1
            problem = case.find("failure")
            if problem is None:
                problem = case.find("error")
            if case.find("skipped") is not None and problem is None:
                skipped += 1
                continue
            if problem is None:
                continue
            failed += 1
            classname = case.get("classname", "")
            name = case.get("name", "")
            test_id = f"{classname}::{name}" if classname else name
            file = case.get("file") or (classname if "/" in classname else "")
            message = first_line(problem.get("message", "")) or first_line(problem.text or "")
            failures.append((test_id, file, case.get("line", ""), message))

    passed = tests - failed - skipped
    summary = f"{label}: {passed} passed, {failed} failed, {skipped} skipped ({tests} total)"
    print(f"::notice title={escape_property(label)}::{escape_data(summary)}")
    for test_id, file, line, message in failures[:MAX_ERRORS]:
        location = ""
        if file:
            location = f"file={escape_property(prefix + file)},"
            if line.isdigit():
                location += f"line={int(line) + 1},"
        text = escape_data(message or "failed")
        print(f"::error {location}title={escape_property(test_id)}::{text}")
    if len(failures) > MAX_ERRORS:
        hidden = len(failures) - MAX_ERRORS
        print(f"::error title={escape_property(label)}::{hidden} more failures not shown.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
