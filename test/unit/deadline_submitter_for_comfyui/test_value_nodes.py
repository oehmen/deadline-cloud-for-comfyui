# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
The value nodes' schemas and what they output, with a stand-in for ComfyUI's node API
(comfy_api.latest.io) that records what each node declares. The integration tests in test/integ
run the nodes in a real ComfyUI.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]


class Declared:
    """An input or output a node declares: its kind, such as Int, and its options."""

    def __init__(self, role: str, kind: str, name: str | None = None, **options: Any):
        self.role, self.kind, self.name, self.options = role, kind, name, options


def _fake_io() -> types.SimpleNamespace:
    def kind(name: str) -> types.SimpleNamespace:
        return types.SimpleNamespace(
            Input=lambda *args, **options: Declared("input", name, *args, **options),
            Output=lambda *args, **options: Declared("output", name, *args, **options),
        )

    class ComfyNode:
        pass

    class NodeOutput:
        def __init__(self, *outputs: Any):
            self.outputs = outputs

    return types.SimpleNamespace(
        ComfyNode=ComfyNode,
        Schema=types.SimpleNamespace,
        NodeOutput=NodeOutput,
        **{name: kind(name) for name in ("Combo", "Int", "Float", "String", "AnyType")},
    )


@pytest.fixture
def nodes(monkeypatch):
    io = _fake_io()
    latest = types.SimpleNamespace(io=io)
    monkeypatch.setitem(sys.modules, "comfy_api", types.SimpleNamespace(latest=latest))
    monkeypatch.setitem(sys.modules, "comfy_api.latest", latest)
    monkeypatch.delitem(sys.modules, "deadline.comfyui_submitter.value_nodes", raising=False)
    module = importlib.import_module("deadline.comfyui_submitter.value_nodes")
    yield module
    sys.modules.pop("deadline.comfyui_submitter.value_nodes", None)


def schema(nodes, class_id: str):
    return nodes.NODE_CLASS_MAPPINGS[class_id].define_schema()


def inputs(nodes, class_id: str) -> dict[str, Declared]:
    return {declared.name: declared for declared in schema(nodes, class_id).inputs}


NAMES = {
    "DeadlineIntValues": "Int Values",
    "DeadlineFloatValues": "Float Values",
    "DeadlineTextValues": "Text Values",
    "DeadlineCombineValues": "Combine Values",
}


def test_the_nodes_keep_the_ids_and_widget_names_saved_workflows_use(nodes):
    """Workflows saved with these node IDs, widget names and slots must keep loading."""
    assert nodes.NODE_CLASS_MAPPINGS.keys() == NAMES.keys()
    assert nodes.NODE_DISPLAY_NAME_MAPPINGS == NAMES
    for class_id, name in NAMES.items():
        declared = schema(nodes, class_id)
        assert (declared.node_id, declared.display_name) == (class_id, name)
        assert declared.category == "Deadline Cloud"
    for class_id, kind in (("DeadlineIntValues", "Int"), ("DeadlineFloatValues", "Float")):
        widgets = inputs(nodes, class_id)
        assert list(widgets) == ["mode", "start", "end", "step", "values"]
        assert widgets["mode"].options["options"] == ["Range", "List"]
        assert [widgets[name].kind for name in ("start", "end", "step")] == [kind] * 3
        [output] = schema(nodes, class_id).outputs
        assert (output.kind, output.options["is_output_list"]) == (kind, True)
    # 64-bit seeds, as KSampler's seed takes them.
    assert inputs(nodes, "DeadlineIntValues")["end"].options["max"] == 2**64 - 1
    assert list(inputs(nodes, "DeadlineTextValues")) == ["values"]
    combine = schema(nodes, "DeadlineCombineValues")
    names = list("abcdefghijklmnop")
    assert [declared.name for declared in combine.inputs] == names
    assert [output.options.get("id") for output in combine.outputs] == names
    assert combine.is_input_list is True
    assert all(output.options["is_output_list"] for output in combine.outputs)


def test_combine_values_outputs_every_combination_first_input_slowest(nodes):
    """Each output is its own input's values: an input left empty doesn't shift the outputs."""
    combine = nodes.NODE_CLASS_MAPPINGS["DeadlineCombineValues"]
    outputs = combine.execute(a=[1, 2], c=[5.0, 6.5, 8.0]).outputs
    assert len(outputs) == 16
    assert outputs[0] == [1, 1, 1, 2, 2, 2]
    assert outputs[1] == []
    assert outputs[2] == [5.0, 6.5, 8.0] * 2
    assert all(output == [] for output in outputs[3:])


def test_the_extension_registers_the_value_nodes(nodes):
    """The custom-node entry point, which the installer's loader forwards, lists the nodes.
    Its routes can't register outside ComfyUI, which it logs and survives."""
    spec = importlib.util.spec_from_file_location(
        "deadline_entry_point_fixture",
        REPO_ROOT / "__init__.py",
        submodule_search_locations=[str(REPO_ROOT)],
    )
    assert spec is not None and spec.loader is not None
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    assert entry.NODE_CLASS_MAPPINGS.keys() >= NAMES.keys()
    assert {key: entry.NODE_DISPLAY_NAME_MAPPINGS[key] for key in NAMES} == NAMES
    assert entry.NODE_CLASS_MAPPINGS["DeadlineIntValues"].define_schema().node_id == (
        "DeadlineIntValues"
    )
