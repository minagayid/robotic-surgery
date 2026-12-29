"""Summarise a pytest run from its JUnit XML, and say what did not run.

A green tick is only evidence if it says what it covers. This prints how many
tests ran, how many passed, how many were skipped or marked as expected
failures, and which optional physics backends were importable in the run. It
exits non-zero when anything failed, when nothing was collected, or when the
XML is missing, so a run cannot pass on an empty result.

Usage: python scripts/ci_test_summary.py test-results.xml
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter, OrderedDict

BACKENDS = ("mujoco", "pybullet", "torch", "skimage", "nibabel")


def backend_state() -> dict[str, str]:
    state: dict[str, str] = {}
    for name in BACKENDS:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                __import__(name)
        except Exception:
            state[name] = "absent"
        else:
            state[name] = "present"
    return state


def classify(case: ET.Element) -> tuple[str, str]:
    """Return (outcome, detail) for one <testcase>."""
    for child in case:
        if child.tag == "failure":
            message = (child.get("message") or "").strip().splitlines()
            first = message[0] if message else ""
            if "XPASS" in first.upper():
                return "unexpected_success", first
            return "failed", first
        if child.tag == "error":
            message = (child.get("message") or "").strip().splitlines()
            return "error", message[0] if message else ""
        if child.tag == "skipped":
            kind = child.get("type") or ""
            message = (child.get("message") or "").strip().splitlines()
            first = message[0] if message else kind
            if "xfail" in kind.lower() or "expected failure" in first.lower():
                return "expected_failure", first
            return "skipped", first
    return "passed", ""


def main(argv: list[str]) -> int:
    path = argv[1] if len(argv) > 1 else "test-results.xml"
    if not os.path.exists(path):
        print(f"no test results at {path}: the suite did not report anything, so nothing here is checked")
        return 1
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as error:
        print(f"could not parse {path}: {error}")
        return 1

    cases = root.iter("testcase")
    counts: Counter[str] = Counter()
    details: dict[str, list[tuple[str, str]]] = OrderedDict(
        (key, []) for key in ("failed", "error", "skipped", "expected_failure", "unexpected_success")
    )
    for case in cases:
        outcome, detail = classify(case)
        counts[outcome] += 1
        if outcome in details:
            name = f"{case.get('classname', '')}::{case.get('name', '')}"
            details[outcome].append((name, detail))

    total = sum(counts.values())
    backends = backend_state()
    absent = [name for name, value in backends.items() if value == "absent"]

    print("=== test summary ===")
    print(f"tests reported    : {total}")
    print(f"passed            : {counts['passed']}")
    print(f"failed            : {counts['failed']}")
    print(f"errors            : {counts['error']}")
    print(f"skipped           : {counts['skipped']}  (did not run)")
    print(f"expected failures : {counts['expected_failure']}  (known broken, not passes)")
    print(f"unexpected success: {counts['unexpected_success']}")
    print("optional backends : " + ", ".join(f"{k}={v}" for k, v in backends.items()))
    for key, label in (
        ("failed", "FAILED"),
        ("error", "ERROR"),
        ("unexpected_success", "UNEXPECTED SUCCESS"),
        ("expected_failure", "EXPECTED FAILURE (not a pass)"),
        ("skipped", "SKIPPED (did not run)"),
    ):
        if details[key]:
            print(f"\n{label}:")
            for name, detail in details[key]:
                print(f"  - {name}" + (f" :: {detail}" if detail else ""))
    print(
        f"\ngreen means every test that ran passed. {counts['skipped']} were skipped and "
        f"{counts['expected_failure']} are expected failures; neither is a pass."
    )
    if absent:
        print("not installed here: " + ", ".join(absent) + " - tests needing them did not run.")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        lines = [
            "## Test summary",
            "",
            "| | |",
            "|---|---|",
            f"| tests reported | {total} |",
            f"| passed | {counts['passed']} |",
            f"| failed | {counts['failed']} |",
            f"| errors | {counts['error']} |",
            f"| skipped (did not run) | {counts['skipped']} |",
            f"| expected failures (not passes) | {counts['expected_failure']} |",
            f"| unexpected successes | {counts['unexpected_success']} |",
            f"| optional backends | {', '.join(f'{k}={v}' for k, v in backends.items())} |",
            "",
            f"Green means every test that ran passed. {counts['skipped']} were skipped and "
            f"{counts['expected_failure']} are expected failures; neither is a pass.",
        ]
        if absent:
            lines.append("")
            lines.append("Not installed here: " + ", ".join(absent) + ". Tests needing them did not run.")
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")

    bad = counts["failed"] + counts["error"] + counts["unexpected_success"]
    if total == 0:
        print("\nnothing was collected: an empty run is not a pass.")
        return 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
