# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Compiles the frontend and runs the value nodes' extension, deadline_values.js, in Node against nodes
that lay themselves out like LiteGraph's, to check that each node is only as tall as the slots and
widgets it shows, and its preview line and slot markers. It needs the build tools that `npm ci` in
frontend/ installs, and is skipped without them.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
TSC = FRONTEND / "node_modules" / ".bin" / ("tsc.cmd" if os.name == "nt" else "tsc")
MISSING_TOOLS = NODE is None or not TSC.exists()
if MISSING_TOOLS and os.environ.get("COMFYUI_DEADLINE_REQUIRE_PANEL_TESTS") == "1":
    raise RuntimeError("The frontend tests need Node.js, and npm ci run in frontend/")
pytestmark = pytest.mark.skipif(MISSING_TOOLS, reason="Needs Node.js, and npm ci run in frontend/")

HARNESS = Path(__file__).parent / "value_nodes_frontend"


@pytest.fixture(scope="module")
def measured(tmp_path_factory) -> dict:
    """What the harness measured, with the extension compiled into a temporary folder."""
    root = tmp_path_factory.mktemp("value-nodes-frontend")
    web = root / "extension" / "web"
    built = subprocess.run(
        [str(TSC), "-p", str(FRONTEND), "--outDir", str(web)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    # deadline_values.js imports ../../scripts/app.js.
    (root / "scripts").mkdir()
    shutil.copy(HARNESS / "app.js", root / "scripts" / "app.js")
    shutil.copy(HARNESS / "harness.mjs", root / "harness.mjs")
    (root / "package.json").write_text('{"type": "module"}')
    completed = subprocess.run(
        [str(NODE), "--no-warnings", str(root / "harness.mjs")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_value_nodes_are_only_as_tall_as_what_they_show(measured):
    """
    The frontend sizes a new node for every slot and widget its definition has, such as Int
    Values' values in Range mode, before nodeCreated shows only some. The node is resized then,
    before it's in a graph, so the Vue node view's layout never records the wrong size.
    """
    # Int Values hides values in Range mode.
    assert measured["intCreated"]["hidden"] == ["values"]
    assert measured["intCreated"]["height"] == measured["intCreated"]["content"]
    assert measured["intAdded"]["height"] == measured["intAdded"]["content"]
    assert measured["textCreated"]["height"] == measured["textCreated"]["content"]
    # Combine Values defines 16 inputs and outputs, and a new one shows only a.
    assert measured["combineDefined"]["height"] > measured["combineCreated"]["height"]
    created = measured["combineCreated"]
    assert created["inputs"] == ["a"] and created["outputs"] == ["a:*"]
    assert created["height"] == created["content"]
    assert measured["combineAdded"]["height"] == measured["combineAdded"]["content"]
    # A workflow saved with a node taller than its slots.
    loaded = measured["combineLoadedTall"]
    assert loaded["height"] == loaded["content"] < 400


def test_a_pasted_value_node_in_list_mode_shows_its_list(measured):
    """
    Pasting, Alt-drag cloning or putting a node into a subgraph restores its mode after
    nodeCreated, which loadedGraphNode doesn't follow, so onConfigure shows the mode's widgets.
    """
    pasted = measured["pastedList"]
    assert pasted["shown"] == ["mode", "values"]
    assert pasted["height"] == pasted["content"]


def test_the_preview_follows_the_widgets(measured):
    """It's kept between draws, and worked out again when a widget changes."""
    preview = measured["preview"]
    assert preview["firstText"].startswith("10,000 values: 0.0, 0.01, 0.02, …, 99.99")
    assert preview["againText"] == preview["firstText"]
    assert preview["changedText"].startswith("101 values: 0.0, 0.01")


def test_whats_wrong_with_a_nodes_values_is_drawn_in_comfyuis_error_red(measured):
    """The color palette's error text, which follows the theme, or else LiteGraph's node error
    color. A valid preview is drawn as a widget's secondary text."""
    colors = measured["colors"]
    assert colors["withTheme"] == ["'1' is repeated", "#ff4444"]
    assert colors["withoutTheme"] == ["'1' is repeated", "#E00"]
    assert colors["valid"] == ["2 values: 1, 2", "#999"]
    # Combine Values makes at most 10,000 combinations, and says so.
    assert colors["tooManyCombinations"] == ["More than 10,000 combinations", "#ff4444"]
    assert colors["combinations"] == ["101 × 99 = 9,999 combinations", "#999"]


def test_every_combine_values_slot_has_the_marker_of_a(measured):
    """
    The frontend draws a's input as an optional one (a hollow circle) and its output as a list (a
    grid), from the node's definition. Every slot the extension adds is drawn the same, including
    slots a workflow saved without markers.
    """
    assert measured["shapesCreated"] == {"inputs": ["a:7"], "outputs": ["a:6"]}
    grown = {"inputs": ["a:7", "b:7", "c:7"], "outputs": ["a:6", "b:6", "c:6"]}
    assert measured["shapesGrown"] == grown
    assert measured["shapesRestored"] == grown


def test_a_chain_of_combine_values_previews_at_once(measured):
    """
    Each Combine Values of a chain of 30 takes a and b from the one before, so it reaches the
    first ones in about a billion ways. The preview counts each node once, so drawing it doesn't
    freeze the tab.
    """
    assert measured["chain"]["text"] == "More than 10,000 combinations"
    assert measured["chain"]["ms"] < 2000


def test_a_long_line_is_cut_to_fit_with_a_few_measures(measured):
    """
    Seeds typed with spaces instead of commas make one value, which the line quotes in full. It's
    cut to the node's width by halving, not a character at a time, which would measure it once for
    each of its 30,000 characters.
    """
    line = measured["longLine"]
    # The fake canvas measures a character as 1 wide, and the node has 70 for the line.
    assert line["text"].startswith("'1000000 1000001 ")
    assert line["text"].endswith("…") and len(line["text"]) == 70
    assert line["measures"] <= 12


def test_an_output_through_a_reroute_is_typed_like_the_output_it_comes_from(measured):
    """An old Reroute node connects to output b of another Combine Values, a FLOAT."""
    assert measured["rerouted"] == ["a:FLOAT", "b:*"]


def test_a_value_node_with_a_connected_field_says_so(measured):
    """
    Only a run knows the values of a field its mode uses that's connected to another node, or of
    a field its mode hides that's connected to a list, which ComfyUI runs the node for each item
    of. Submitting refuses both, so the line says so in red.
    """
    connected = measured["connected"]
    assert connected["used"] == ["A field is connected to another node", "#E00"]
    assert connected["hiddenList"] == ["A field is connected to another node", "#E00"]
    # A single value in a hidden field changes nothing.
    assert connected["hiddenValue"] == ["4 values: 1, 2, 3, 4", "#999"]
    assert connected["unlinked"] == ["4 values: 1, 2, 3, 4", "#999"]


def test_a_create_list_of_a_list_is_counted_as_unknown(measured):
    """
    A Create List's socket connected to a list adds each of its items, which only a run counts:
    Int Values 1 to 4 into its one socket makes 4, not 1.
    """
    assert measured["createList"]["ofAList"] == ["? × 3 combinations", "#999"]
    assert measured["createList"]["ofValues"] == ["1 × 3 = 3 combinations", "#999"]
