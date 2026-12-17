# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""Check the synthetic checkpoint contract without installing ComfyUI or PyTorch."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

NODE_SOURCE = (
    Path(__file__).resolve().parents[2]
    / "integ"
    / "custom_nodes"
    / "deadline_test_nodes"
    / "__init__.py"
)


@pytest.fixture
def mock_nodes(tmp_path, monkeypatch):
    checkpoint = tmp_path / "fixture.safetensors"
    folder_paths = types.SimpleNamespace(
        get_filename_list=lambda folder: [checkpoint.name],
        get_full_path_or_raise=lambda folder, name: str(tmp_path / name),
    )
    monkeypatch.setitem(sys.modules, "folder_paths", folder_paths)
    spec = importlib.util.spec_from_file_location("deadline_test_nodes", NODE_SOURCE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, checkpoint


def test_mock_loader_reads_the_selected_checkpoint(mock_nodes):
    nodes, checkpoint = mock_nodes
    loader = nodes.DeadlineTestModelLoader()
    assert loader.INPUT_TYPES()["required"]["ckpt_name"] == ([checkpoint.name],)
    checkpoint.write_text("[17, 34, 51]", encoding="utf-8")
    assert loader.load(checkpoint.name) == ((17, 34, 51),)
    # The file's content, rather than a hard-coded color in the loader, controls its result.
    checkpoint.write_text("[255, 0, 128]", encoding="utf-8")
    assert loader.load(checkpoint.name) == ((255, 0, 128),)


@pytest.mark.parametrize("color", [[0, 1], [0, 1, 256], [-1, 0, 1], [True, 0, 1], {"rgb": []}])
def test_mock_loader_rejects_invalid_checkpoint_contents(mock_nodes, color):
    nodes, checkpoint = mock_nodes
    checkpoint.write_text(json.dumps(color), encoding="utf-8")
    with pytest.raises(ValueError, match="three RGB byte values"):
        nodes.DeadlineTestModelLoader().load(checkpoint.name)


def test_mock_loader_requires_a_file(mock_nodes):
    nodes, checkpoint = mock_nodes
    with pytest.raises(FileNotFoundError):
        nodes.DeadlineTestModelLoader().load(checkpoint.name)


def test_value_colors_tell_every_value_apart(mock_nodes):
    nodes, _ = mock_nodes
    model = (17, 34, 51)
    colors = {
        nodes.value_color(model, seed, cfg, text)
        for seed in (1, 2, 2**64 - 1)
        for cfg in (5.0, 6.5)
        for text in ("a red car, studio", "a red car, rain")
    }
    assert len(colors) == 12
    assert nodes.value_color((0, 0, 0), 1, 5.0, "") != nodes.value_color(model, 1, 5.0, "")
    # A cfg of 5 renders as 5.0 does, as in KSampler.
    assert nodes.value_color(model, 1, 5, "x") == nodes.value_color(model, 1, 5.0, "x")
    assert all(0 <= channel <= 255 for color in colors for channel in color)
