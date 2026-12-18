# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Builds workflows in the browser's graph, as an artist does by adding nodes, setting their widgets
and connecting them, and runs them with ComfyUI's Run button.

Graphs are built through ComfyUI's LiteGraph API rather than loaded from saved UI-format files,
so a test names each widget it sets instead of depending on the order of a node's saved widget
values, and nodes that add input slots as they're connected, such as Create List, grow them
as they do for an artist.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from conftest import ComfyUI, wait_for_history
from playwright.sync_api import Page

# The Run button in ComfyUI's action bar.
RUN_BUTTON_TESTID = "queue-button"


@dataclass
class Node:
    """A node to add: its type, and the widget values to set in order."""

    type: str
    widgets: dict[str, Any] = field(default_factory=dict)


# A connection: the source node's key, its output's name or index, the target node's key and
# the name of its input.
Link = tuple[str, str | int, str, str]

_BUILD_GRAPH = """async ({nodes, links}) => {
    const graph = window.app.graph;
    graph.clear();
    // Some slots and widgets only appear once an earlier change has been handled.
    const settle = () => new Promise((resolve) => setTimeout(resolve, 20));
    async function find(look, what) {
        for (let attempt = 0; attempt < 150; attempt++) {
            const found = look();
            if (found !== undefined && found !== null && found !== -1) return found;
            await settle();
        }
        throw new Error(`Couldn't find ${what}`);
    }
    const made = {};
    let index = 0;
    for (const [key, spec] of nodes) {
        const node = LiteGraph.createNode(spec.type);
        if (!node) throw new Error(`ComfyUI has no node type ${spec.type}`);
        node.pos = [(index % 4) * 380, Math.floor(index / 4) * 360];
        index++;
        graph.add(node);
        for (const [name, value] of spec.widgets) {
            const widget = await find(
                () => node.widgets?.find((widget) => widget.name === name),
                `widget ${name} of ${spec.type}`,
            );
            widget.value = value;
            widget.callback?.(value, window.app.canvas, node);
            await settle();
        }
        made[key] = node;
    }
    for (const [from, output, to, input] of links) {
        const source = made[from];
        const target = made[to];
        const out = typeof output === "number" ? output : await find(
            () => source.outputs.findIndex((slot) => slot.name === output),
            `output ${output} of ${from}`,
        );
        const slot = await find(
            () => target.inputs.findIndex((slot) => slot.name === input),
            `input ${input} of ${to}`,
        );
        if (!source.connect(out, target, slot)) {
            throw new Error(`Couldn't connect ${from}.${output} to ${to}.${input}`);
        }
        await settle();
    }
    graph.setDirtyCanvas(true, true);
    return Object.fromEntries(Object.entries(made).map(([key, node]) => [key, String(node.id)]));
}"""


def build_graph(page: Page, nodes: dict[str, Node], links: list[Link]) -> dict[str, str]:
    """Replaces the graph with nodes, keyed by a name for the test, connected by links. Returns
    each node's ID in the graph, by key."""
    return page.evaluate(
        _BUILD_GRAPH,
        {
            "nodes": [
                [
                    key,
                    {"type": node.type, "widgets": list(node.widgets.items())},
                ]
                for key, node in nodes.items()
            ],
            "links": [list(link) for link in links],
        },
    )


def run_locally(page: Page, timeout: float = 120) -> dict[str, Any]:
    """Clicks Run, as an artist runs a workflow locally, and returns the prompt's history once
    ComfyUI has run it successfully. Clicking the button runs every hook the extension has on
    queueing a prompt."""

    def is_prompt(response: Any) -> bool:
        path = urllib.parse.urlsplit(response.url).path
        return response.request.method == "POST" and path.endswith("/prompt")

    with page.expect_response(is_prompt) as queued:
        page.get_by_test_id(RUN_BUTTON_TESTID).click()
    response = queued.value
    assert response.ok, response.text()
    prompt_id = response.json()["prompt_id"]
    return wait_for_history(page, prompt_id, timeout)


def saved_images(history: dict[str, Any], comfy: ComfyUI, node_id: str) -> list[Path]:
    """The images a Save node wrote in a local run, in the order ComfyUI ran them."""
    images = history["outputs"].get(node_id, {}).get("images", [])
    assert all(image["type"] == "output" for image in images), images
    return [
        comfy.base_directory / "output" / image["subfolder"] / image["filename"] for image in images
    ]


def output_names(directory: Path, paths: list[Path]) -> list[str]:
    """The paths relative to an output directory, as POSIX paths."""
    return [path.relative_to(directory).as_posix() for path in paths]


_PREVIEW = """(id) => {
    const node = window.app.graph.getNodeById(Number(id));
    const widget = node.widgets.find((widget) => widget.name === "preview");
    if (!widget) return null;
    // The line the node draws on the canvas, captured from a stand-in drawing context.
    let drawn = null;
    const context = {
        save() {}, restore() {}, fillText(text) { drawn = text; },
        measureText: () => ({ width: 0 }),
    };
    widget.draw(context, node, 10000, 0, 20);
    return drawn;
}"""

_NODE = """(id) => {
    const node = window.app.graph.getNodeById(Number(id));
    return {
        inputs: node.inputs.map((slot) => slot.name),
        outputs: node.outputs.map((slot) => [slot.name, String(slot.type)]),
        hidden: node.widgets.filter((widget) => widget.hidden).map((widget) => widget.name),
    };
}"""

_SET_WIDGET = """([id, name, value]) => {
    const node = window.app.graph.getNodeById(Number(id));
    const widget = node.widgets.find((widget) => widget.name === name);
    widget.value = value;
    widget.callback?.(value, window.app.canvas, node);
}"""


def node_preview(page: Page, node_id: str) -> str | None:
    """The preview line a value node draws, as it would draw it now."""
    return page.evaluate(_PREVIEW, node_id)


def node_layout(page: Page, node_id: str) -> dict[str, Any]:
    """A node's input names, its output names and types, and the widgets it hides."""
    return page.evaluate(_NODE, node_id)


def set_widget(page: Page, node_id: str, name: str, value: Any) -> None:
    """Sets a widget's value as editing it does, running its callback."""
    page.evaluate(_SET_WIDGET, [node_id, name, value])
