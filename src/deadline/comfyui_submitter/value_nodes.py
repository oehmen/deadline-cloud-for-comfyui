# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
The Deadline Cloud value nodes. Each outputs a ComfyUI list, so a local run runs the workflow once
for each value, as ComfyUI does with lists, and a Deadline Cloud job runs each value, or each
combination of values, as its own task. Workers don't need these nodes: the submitter or the
job's task script takes them out of the workflow, and core Create List nodes hold their values.
The frontend extension in frontend/src/extensions/deadline-cloud/deadline_values.ts hides the
widgets of the mode that isn't chosen, shows each node's preview line, and grows Combine Values'
slots.
"""

from __future__ import annotations

from typing import Any

from comfy_api.latest import io

from .values import (
    COMBINE_NAMES,
    COMBINE_VALUES,
    DISPLAY_NAMES,
    FLOAT_LIMIT,
    FLOAT_VALUES,
    INT_VALUES,
    MAX_INT,
    MIN_INT,
    MODES,
    RANGE,
    TEXT_VALUES,
    combinations,
    float_values,
    int_values,
    text_values,
)

CATEGORY = "Deadline Cloud"
SEARCH_ALIASES = ["sweep", "wedge", "batch values", "parameter sweep", "Deadline Cloud tasks"]


class DeadlineIntValues(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id=INT_VALUES,
            display_name=DISPLAY_NAMES[INT_VALUES],
            category=CATEGORY,
            description=(
                "Whole numbers from a range or a list. Locally, ComfyUI runs the workflow once for "
                "each value. On Deadline Cloud, each value runs as its own task."
            ),
            search_aliases=["seeds", "seed list", *SEARCH_ALIASES],
            inputs=[
                io.Combo.Input("mode", options=list(MODES), default=RANGE),
                io.Int.Input("start", default=1, min=MIN_INT, max=MAX_INT),
                io.Int.Input(
                    "end",
                    default=4,
                    min=MIN_INT,
                    max=MAX_INT,
                    tooltip="The last value, when a step lands on it.",
                ),
                io.Int.Input("step", default=1, min=1, max=MAX_INT),
                io.String.Input(
                    "values",
                    default="",
                    placeholder="42, 1234, 9001",
                    tooltip="Whole numbers separated by commas.",
                ),
            ],
            outputs=[io.Int.Output(is_output_list=True)],
        )

    @classmethod
    def execute(cls, mode: str, start: int, end: int, step: int, values: str) -> io.NodeOutput:
        return io.NodeOutput(int_values(mode, start, end, step, values))


class DeadlineFloatValues(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id=FLOAT_VALUES,
            display_name=DISPLAY_NAMES[FLOAT_VALUES],
            category=CATEGORY,
            description=(
                "Decimal numbers from a range or a list. Locally, ComfyUI runs the workflow once "
                "for each value. On Deadline Cloud, each value runs as its own task."
            ),
            search_aliases=["cfg list", *SEARCH_ALIASES],
            inputs=[
                io.Combo.Input("mode", options=list(MODES), default=RANGE),
                io.Float.Input("start", default=5.0, min=-FLOAT_LIMIT, max=FLOAT_LIMIT, step=0.01),
                io.Float.Input(
                    "end",
                    default=8.0,
                    min=-FLOAT_LIMIT,
                    max=FLOAT_LIMIT,
                    step=0.01,
                    tooltip="The last value, when a step lands on it.",
                ),
                io.Float.Input("step", default=0.5, min=0.01, max=FLOAT_LIMIT, step=0.01),
                io.String.Input(
                    "values",
                    default="",
                    placeholder="5, 6.5, 8",
                    tooltip="Numbers separated by commas.",
                ),
            ],
            outputs=[io.Float.Output(is_output_list=True)],
        )

    @classmethod
    def execute(
        cls, mode: str, start: float, end: float, step: float, values: str
    ) -> io.NodeOutput:
        return io.NodeOutput(float_values(mode, start, end, step, values))


class DeadlineTextValues(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id=TEXT_VALUES,
            display_name=DISPLAY_NAMES[TEXT_VALUES],
            category=CATEGORY,
            description=(
                "Text, one value per line, so prompts keep their commas. Locally, ComfyUI runs the "
                "workflow once for each line. On Deadline Cloud, each line runs as its own task."
            ),
            search_aliases=["prompt list", "prompts", *SEARCH_ALIASES],
            inputs=[
                io.String.Input(
                    "values",
                    multiline=True,
                    default="",
                    placeholder="One value on each line",
                ),
            ],
            outputs=[io.String.Output(is_output_list=True)],
        )

    @classmethod
    def execute(cls, values: str) -> io.NodeOutput:
        return io.NodeOutput(text_values(values))


class DeadlineCombineValues(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id=COMBINE_VALUES,
            display_name=DISPLAY_NAMES[COMBINE_VALUES],
            category=CATEGORY,
            description=(
                "Every combination of two or more lists. Each output is its input's values, "
                "repeated so that the outputs together make every combination, the first input "
                "changing slowest. Each combination runs as its own task on Deadline Cloud."
            ),
            search_aliases=["every combination", "cartesian product", "grid", *SEARCH_ALIASES],
            is_input_list=True,
            inputs=[io.AnyType.Input(name, optional=True) for name in COMBINE_NAMES],
            outputs=[
                io.AnyType.Output(id=name, display_name=name, is_output_list=True)
                for name in COMBINE_NAMES
            ],
        )

    @classmethod
    def execute(cls, **lists: Any) -> io.NodeOutput:
        connected = [name for name in COMBINE_NAMES if lists.get(name) is not None]
        columns = dict(zip(connected, combinations([list(lists[name]) for name in connected])))
        # An output whose input isn't connected has no values.
        return io.NodeOutput(*(columns.get(name, []) for name in COMBINE_NAMES))


VALUE_NODE_CLASSES: dict[str, type[io.ComfyNode]] = {
    INT_VALUES: DeadlineIntValues,
    FLOAT_VALUES: DeadlineFloatValues,
    TEXT_VALUES: DeadlineTextValues,
    COMBINE_VALUES: DeadlineCombineValues,
}

NODE_CLASS_MAPPINGS: dict[str, Any] = dict(VALUE_NODE_CLASSES)
NODE_DISPLAY_NAME_MAPPINGS = dict(DISPLAY_NAMES)
