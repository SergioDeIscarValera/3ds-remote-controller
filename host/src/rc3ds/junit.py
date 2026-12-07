"""Scenario results as JUnit XML, the report CI services read."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from collections.abc import Sequence
from pathlib import Path

from rc3ds.runner import Result

SUITE = "rc3ds"
_NOT_XML = re.compile("[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")
"""Characters XML 1.0 cannot hold, such as the control bytes a game may print."""


def document(results: Sequence[Result], seconds: float) -> str:
    failures = sum(not result.passed for result in results)
    counts = {"tests": str(len(results)), "failures": str(failures), "errors": "0"}
    suites = ElementTree.Element("testsuites", {**counts, "time": _seconds(seconds)})
    suite = ElementTree.SubElement(
        suites, "testsuite", {"name": SUITE, **counts, "skipped": "0", "time": _seconds(seconds)}
    )
    for result in results:
        case = ElementTree.SubElement(
            suite,
            "testcase",
            {
                "name": _xml(result.scenario.name),
                "classname": _xml(result.scenario.path.stem),
                "file": _xml(str(result.scenario.path)),
                "time": _seconds(result.seconds),
            },
        )
        failure = result.failure
        if failure is not None:
            details = []
            if failure.crash is not None:
                details.append(f"the game crashed:\n{failure.crash}")
            if failure.screenshot is not None:
                details.append(f"screenshot {failure.screenshot}")
            marked = ElementTree.SubElement(
                case,
                "failure",
                {"message": _xml(f"step {failure.step}, {failure.action}: {failure.reason}")},
            )
            marked.text = _xml("\n\n".join(details)) or None
        output = [*result.notes, *([failure.log] if failure is not None and failure.log else [])]
        if output:
            ElementTree.SubElement(case, "system-out").text = _xml("\n".join(output))
    ElementTree.indent(suites)
    return ElementTree.tostring(suites, encoding="unicode", xml_declaration=True) + "\n"


def write(path: Path, results: Sequence[Result], seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document(results, seconds), encoding="utf-8")


def _xml(text: str) -> str:
    return _NOT_XML.sub("?", text)


def _seconds(seconds: float) -> str:
    return f"{seconds:.3f}"
