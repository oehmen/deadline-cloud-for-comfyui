# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
The preview line each value node shows, and the values the frontend counts for it. The frontend's
TypeScript is compiled into a temporary folder, and value_preview.js runs in Node. Its values must
be the ones values.py makes, which the nodes output and the job's tasks run, or the preview would
say something a run doesn't do. Skipped without the build tools that `npm ci` in frontend/ installs.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from deadline.comfyui_submitter import values

NODE = shutil.which("node")
FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
TSC = FRONTEND / "node_modules" / ".bin" / ("tsc.cmd" if os.name == "nt" else "tsc")
MISSING_TOOLS = NODE is None or not TSC.exists()
if MISSING_TOOLS and os.environ.get("COMFYUI_DEADLINE_REQUIRE_PANEL_TESTS") == "1":
    raise RuntimeError("The preview tests need Node.js, and npm ci run in frontend/")
pytestmark = pytest.mark.skipif(MISSING_TOOLS, reason="Needs Node.js, and npm ci run in frontend/")

# Calls each case's function of value_preview.js, and prints each result or error as JSON. BigInts
# are printed as strings.
RUNNER = """
import { readFileSync } from "node:fs";
const preview = await import(process.argv[2]);
const cases = JSON.parse(readFileSync(process.argv[3], "utf-8"));
const results = cases.map(([name, args]) => {
  try {
    const value = preview[name](...args);
    return { value: JSON.parse(JSON.stringify(value, (key, item) => typeof item === "bigint" ? String(item) : item)) };
  } catch (error) {
    return { error: String(error.message ?? error) };
  }
});
console.log(JSON.stringify(results));
"""


@pytest.fixture(scope="module")
def compiled(tmp_path_factory) -> Path:
    """The compiled value_preview.js, built into a temporary folder, not the extension's."""
    out = tmp_path_factory.mktemp("preview-build")
    result = subprocess.run(
        [str(TSC), "-p", str(FRONTEND), "--outDir", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (out / "package.json").write_text('{"type": "module"}')
    (out / "runner.mjs").write_text(RUNNER)
    return out


@pytest.fixture
def call(compiled, tmp_path):
    """Runs functions of value_preview.js with arguments, and returns each result or error."""

    def run(*cases: tuple[str, list[Any]]) -> list[dict[str, Any]]:
        file = tmp_path / "cases.json"
        file.write_text(json.dumps([[name, args] for name, args in cases]))
        result = subprocess.run(
            [
                str(NODE),
                str(compiled / "runner.mjs"),
                (compiled / "value_preview.js").as_uri(),
                str(file),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    return run


def preview(call, class_type: str, *widgets: Any) -> str:
    """The preview line of a value node with its widget values in NUMBER_WIDGETS' order."""
    names = ["values"] if class_type == "DeadlineTextValues" else NUMBER_WIDGETS
    [result] = call(("valuePreview", [class_type, dict(zip(names, widgets))]))
    assert "value" in result, result
    return result["value"]["text"]


NUMBER_WIDGETS = ["mode", "start", "end", "step", "values"]
INT, FLOAT, TEXT = "DeadlineIntValues", "DeadlineFloatValues", "DeadlineTextValues"


@pytest.mark.parametrize(
    "class_type, widgets, shown",
    [
        # Each node's preview, in each of its modes.
        (INT, ["Range", 1, 4, 1, ""], "4 values: 1, 2, 3, 4"),
        (INT, ["List", 1, 4, 1, "42, 1234, 9001"], "3 values: 42, 1234, 9001"),
        (FLOAT, ["Range", 5.0, 8.0, 0.5, ""], "7 values: 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0"),
        (FLOAT, ["List", 0, 0, 1, "5, 6.5, 8"], "3 values: 5.0, 6.5, 8.0"),
        (TEXT, ["a, b\nc, d\ne, f"], "3 values: lines 1–3"),
        # Long lists are shortened.
        (INT, ["Range", 1, 100, 1, ""], "100 values: 1, 2, 3, …, 100"),
        (INT, ["List", 0, 0, 1, "7"], "1 value: 7"),
        (TEXT, ["only"], "1 value: line 1"),
        # Seeds a JavaScript number can't hold, as typed in a list.
        (INT, ["List", 0, 0, 1, "18446744073709551615"], "1 value: 18446744073709551615"),
        # What's wrong, as a run of the node says it.
        (INT, ["List", 0, 0, 1, ""], "Type at least one value"),
        (FLOAT, ["List", 0, 0, 1, "five"], "'five' isn't a valid value"),
        (INT, ["List", 0, 0, 1, "1, 2, 1"], "'1' is repeated"),
        (INT, ["Range", 1, 10_001, 1, ""], "More than 10,000 values"),
        (TEXT, ["\n\n"], "Type at least one value"),
    ],
)
def test_previews_say_what_the_node_makes(call, class_type, widgets, shown):
    assert preview(call, class_type, *widgets) == shown


@pytest.mark.parametrize(
    "counts, shown",
    [
        ([4, 3], "4 × 3 = 12 combinations"),
        ([100, 20], "100 × 20 = 2,000 combinations"),
        # As many as the node makes, and more, which it refuses as values.py does.
        ([100, 100], "100 × 100 = 10,000 combinations"),
        ([101, 100], "More than 10,000 combinations"),
        ([4, None], "4 × ? combinations"),
        ([4], "4 combinations"),
        ([], "Connect two or more lists"),
    ],
)
def test_combine_values_previews_its_combinations(call, counts, shown):
    [result] = call(("combinePreview", [counts]))
    assert result == {"value": shown}


# Widget values that the preview and the nodes must read alike, including ones they refuse.
INT_CASES = [
    ["Range", 1, 4, 1, ""],
    ["Range", 4, 1, 1, ""],
    ["Range", 1, 10, 3, ""],
    ["Range", 1, 9, 3, ""],
    ["Range", 1, 4, 0, ""],
    ["Range", 1, 100_001, 1, ""],
    # The prompt's JSON writes 1e21 with an exponent, which the node reads as a float.
    ["Range", 1e21, 1e21, 1, ""],
    ["List", 0, 0, 1, "42, 1234, 9001"],
    ["List", 0, 0, 1, " 1 ,2,   3 "],
    ["List", 0, 0, 1, "0, 18446744073709551615"],
    ["List", 0, 0, 1, "18446744073709551616"],
    ["List", 0, 0, 1, "-9223372036854775808"],
    ["List", 0, 0, 1, "1,,2"],
    ["List", 0, 0, 1, "1, 2, 1"],
    ["List", 0, 0, 1, "1.5"],
    ["List", 0, 0, 1, ""],
    ["Pair", 0, 0, 1, "1"],
]
FLOAT_CASES = [
    ["Range", 5.0, 8.0, 0.5, ""],
    ["Range", 0.1, 0.5, 0.1, ""],
    ["Range", 0.0, 1.0, 0.1, ""],
    ["Range", 8.0, 5.0, 1.5, ""],
    ["Range", 1.0, 2.0, 0.3, ""],
    ["Range", 0.01, 0.05, 0.01, ""],
    ["Range", 5.0, 8.0, 0.0, ""],
    ["List", 0, 0, 1, "5, 6.5, 8"],
    ["List", 0, 0, 1, "1e-5, 1e16, -0, 0.1"],
    ["List", 0, 0, 1, "5, 5.0"],
    ["List", 0, 0, 1, "nan"],
    ["List", 0, 0, 1, "1e999"],
    ["List", 0, 0, 1, "5,,6"],
]
TEXT_CASES = [
    ["a red car, studio\na red car, rain"],
    ["one\r\ntwo\rthree"],
    ["one\n\ntwo\n"],
    ["  indented  \nnext"],
    ["\n \n"],
]


def _python(function, *args: Any) -> dict[str, Any]:
    try:
        return {"value": function(*args)}
    except ValueError as e:
        return {"error": str(e)}


@pytest.mark.parametrize(
    "name, function, cases",
    [
        ("intValues", values.int_values, INT_CASES),
        ("floatValues", values.float_values, FLOAT_CASES),
        ("textValues", values.text_values, TEXT_CASES),
    ],
)
def test_the_preview_makes_the_values_the_node_makes(call, name, function, cases):
    """The same values, or the same message for what's wrong."""
    results = call(*[(name, case) for case in cases])
    for case, result in zip(cases, results):
        expected = _python(function, *case)
        if name == "intValues" and "value" in expected:
            expected = {"value": [str(number) for number in expected["value"]]}
        assert result == expected, case


@pytest.mark.parametrize(
    "number", [5.0, 6.5, 0.1, 0.30000000000000004, -2.25, 12.0, 1e-5, 1e16, 1.5e300, 123456.789]
)
def test_floats_are_shown_as_file_names_and_monitor_show_them(call, number):
    """The preview shows each float as the task's file names and Deadline Cloud monitor do."""
    [result] = call(("formatFloat", [number]))
    assert result == {"value": values.format_float(number)}


def test_a_range_past_2_53_previews_the_numbers_the_prompt_sends(call):
    """
    A number widget holds a float, so past 2**53 it holds the nearest one, and the prompt's JSON
    writes that float's shortest digits, which the node reads: 2**63 is sent as
    9223372036854776000.
    """
    [result] = call(("intValues", ["Range", 2**63, 2**63, 1, ""]))
    sent = 9223372036854776000
    expected = values.int_values("Range", sent, sent, 1, "")
    assert result == {"value": [str(number) for number in expected]}
