"""Fails when a test in the source did not run: python3 .github/scripts/tests_ran.py <test source folder>

The owner gate reads a change without running it, so it can't see every way to switch a test off. This runs after the
tests and compares the source with Maven's reports.
"""
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from owner_gate import QUIET, TEST_METHOD

ARCH_RULE = re.compile(r"@ArchTest\b[^;=]*?(\w+)\s*=")


def not_run(sources, reports):
    """The tests in sources (class name to text) that no report (XML text) shows as run."""
    ran = set()
    for report in reports:
        suite = ET.fromstring(report)
        for case in suite.iter("testcase"):
            if case.find("skipped") is None:
                # A nested class counts for its file, and each run of a parameterized test for its method. ArchUnit
                # leaves the package out of the class name, so the suite's name counts too.
                for name in (case.get("classname"), suite.get("name", "")):
                    ran.add((name.split("$")[0], re.match(r"\w*", case.get("name"))[0]))
    missing = []
    for name, text in sources.items():
        # Comments stay in on purpose, so a test that was commented out is missed here.
        code = QUIET.sub(lambda m: '""' if m[0][0] in "\"'" else m[0], text)
        tests = [m.groups()[-1] for m in TEST_METHOD.finditer(code)] + ARCH_RULE.findall(code)
        missing += [f"{name}.{test}" for test in tests if (name, test) not in ran]
    return missing


def main():
    root = Path(sys.argv[1])
    sources = {".".join(p.relative_to(root).with_suffix("").parts): p.read_text() for p in sorted(root.rglob("*.java"))}
    reports = [p.read_text() for p in Path("target/surefire-reports").glob("TEST-*.xml")]
    if not sources or not reports:
        sys.exit("Found no tests or no reports, so this can't be checked.")
    missing = not_run(sources, reports)
    if missing:
        sys.exit("These tests did not run:\n" + "\n".join(f"- {test}" for test in missing))
    print("Every test in the source ran.")


if __name__ == "__main__":
    main()
