# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Checks that a workflow's lists run as tasks named like a local Run: builds the workflow in the
browser's graph, runs it locally with Run, submits it, and executes the captured bundle with
OpenJD. The farm must render exactly what the local Run rendered, split into tasks, with the same
output file names.

Most workflows use the test node pack's DeadlineTestValueSampler, whose fields are named like
KSampler's seed and cfg and CLIP Text Encode's text. The color of its image is derived from its
values, so each image, locally and on the worker, shows which values made it.

The worker's ComfyUI is a copy of the checkout without custom nodes, and the bundle attaches only
the test node pack.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from bundle_checks import (
    Submission,
    check_asset_references,
    check_parameters,
    expected_parameters,
    find_submission,
    task_parameters,
)
from conftest import MOCK_MODEL_NAME, TEST_NODE_PACK, ComfyUI, open_panel, open_popover
from graphs import Link, Node, build_graph, output_names, run_locally, saved_images
from image_checks import check_png_against_golden, check_png_color
from local_job import run_captured_job
from playwright.sync_api import Locator, Page, expect

Color = tuple[int, int, int]

# The value sampler's fields that a workflow doesn't vary. The seed doesn't change after a Run,
# so the job gets the seed the local Run used.
SEED, CFG, TEXT = 0, 8.0, ""
# ComfyUI numbers each Save node's files from 1 for a prefix it hasn't saved before.
FIRST = "_00001_.png"


def sampler(**fields: object) -> Node:
    widgets = {"seed": SEED, "control_after_generate": "fixed", "cfg": CFG, "text": TEXT}
    return Node("DeadlineTestValueSampler", {**widgets, **fields})


def sampler_graph(
    prefix: str, sources: dict[str, Node], links: list[Link]
) -> tuple[dict[str, Node], list[Link]]:
    """The mock model loader, the value sampler and a Save Image with prefix, with sources
    connected to the sampler's fields by links."""
    nodes = {
        "loader": Node("DeadlineTestModelLoader", {"ckpt_name": MOCK_MODEL_NAME}),
        "sampler": sampler(),
        **sources,
        "save": Node("SaveImage", {"filename_prefix": prefix}),
    }
    return nodes, [("loader", 0, "sampler", "model"), ("sampler", 0, "save", "images"), *links]


def png(prefix: str, *values: str) -> str:
    """The first file a Save node writes for a prefix with each task's items added."""
    return "_".join([prefix, *values]) + FIRST


@dataclass
class Case:
    """A workflow, and what a local Run and the job must make of it."""

    id: str
    nodes: dict[str, Node]
    links: list[Link]
    # Each task's items, as its task parameters hold them and Deadline Cloud monitor shows them,
    # in the order the job's tasks are made.
    tasks: list[dict[str, str]]
    # Each image the workflow saves, as its path in the output folder and its color, in the
    # order a local Run saves them. An image without a color, such as a JPEG's, must have the
    # local Run's pixels.
    images: list[tuple[str, Color | None]]
    # The files the workflow loads from ComfyUI's input folder, relative to it.
    inputs: list[str] = field(default_factory=list)
    # Whether lists meet outside Combine Values, so the panel and quick submit warn that they
    # run one to one.
    paired: bool = False

    @property
    def test_pack(self) -> bool:
        """Whether the workflow uses the test node pack, and so its mock model."""
        return any(node.type.startswith("DeadlineTest") for node in self.nodes.values())


# The one warning a job gets when its lists meet outside Combine Values. It doesn't stop Submit.
PAIRING_WARNING = (
    "Your lists are matched one to one (first with first, second with second), not in every "
    "combination. To run every combination, connect them through a Combine Values custom node."
)
# The popover's line that counts the plan's other warnings, which it doesn't show.
WARNING_COUNT = re.compile(r"^This job has [0-9]+ warnings?\. See Additional settings\.$")

# The panel's drawers, unchanged by lists: there's no Tasks section.
DRAWERS = ["Job Properties", "Job submission settings", "Advanced settings"]
INNER_DRAWERS = ["Attachments", "Timeouts", "Host requirements"]


def check_panel(panel: Locator, case: Case) -> None:
    """The panel once it has read the workflow: the same drawers as for a workflow without lists,
    with no Tasks section, and under Job name the pairing warning in full, only when lists meet
    outside Combine Values, with Submit on."""
    titles = "details.dl-section > summary .dl-grow"
    expect(panel.locator(titles)).to_have_text([*DRAWERS, *INNER_DRAWERS])
    expect(panel.get_by_text("Tasks", exact=True)).to_have_count(0)
    expect(panel.get_by_role("button", name="Submit to Deadline Cloud")).to_be_enabled()
    status = panel.locator(".dl-status")
    expect(status.get_by_label("Job name")).to_be_visible()
    expect(status.get_by_text(PAIRING_WARNING, exact=True)).to_have_count(int(case.paired))


def quick_submit(page: Page, comfy: ComfyUI, case: Case) -> Submission:
    """Submits from the quick submit popover, after checking the side panel. When lists meet
    outside Combine Values, both show the pairing warning in full, and Submit stays on. The
    popover's confirmation names the job and the job ID it created."""
    job_name = f"Tasks {case.id}"
    check_panel(open_panel(page), case)
    popover = open_popover(page)
    popover.get_by_label("Job name").fill(job_name)
    button = popover.get_by_role("button", name="Submit", exact=True)
    expect(button).to_be_enabled()
    expect(popover.get_by_text(PAIRING_WARNING, exact=True)).to_have_count(int(case.paired))
    # The count line counts only the other warnings, and there are none.
    expect(popover.get_by_text(WARNING_COUNT)).to_have_count(0)
    button.click()
    row = popover.locator(".dl-pop-status [data-role='submitted']")
    expect(row).to_contain_text(f"Submitted {job_name} as job-")
    submission = find_submission(comfy.submitted, job_name)
    expect(row).to_have_text(f"Submitted {job_name} as {submission.job_id}")
    return submission


def check_tasks_on_the_farm(page: Page, comfy: ComfyUI, work: Path, case: Case) -> Submission:
    """
    Builds the case's workflow, runs it locally with Run and checks every image it saves, then
    submits it, checks the job's tasks, executes its bundle with OpenJD, and checks that the
    worker saved the same files, with the same images.
    """
    ids = build_graph(page, case.nodes, case.links)
    history = run_locally(page)
    output = comfy.base_directory / "output"
    local = [
        path
        for key, node in case.nodes.items()
        if node.type == "SaveImage"
        for path in saved_images(history, comfy, ids[key])
    ]
    names = [name for name, _ in case.images]
    assert output_names(output, local) == names, "A local Run's files aren't the expected ones."
    for path, (_, color) in zip(local, case.images):
        if color is not None:
            check_png_color(path, color)
    local_images = dict(zip(names, local))

    submission = quick_submit(page, comfy, case)
    template = yaml.safe_load((submission.bundle / "template.yaml").read_text(encoding="utf-8"))
    check_parameters(submission, template, expected_parameters(submission, comfy, case.test_pack))
    # Only the test node pack is attached, not this extension: workers don't need it.
    inputs = [comfy.base_directory / "input" / name for name in case.inputs]
    check_asset_references(submission, inputs, case.test_pack)
    assert task_parameters(submission, template) == case.tasks

    worker_output = run_captured_job(submission, comfy, work, tasks=len(case.tasks))
    log = (work / "openjd.log").read_text(encoding="utf-8")
    if case.test_pack:
        assert f"Attached custom nodes: '{TEST_NODE_PACK.name}'" in log, log[-4000:]
    else:
        assert "Attached custom nodes" not in log, log[-4000:]
    rendered = sorted(path for path in worker_output.rglob("*") if path.is_file())
    assert sorted(output_names(worker_output, rendered)) == sorted(
        names
    ), "The worker's files aren't the local Run's."
    colors = dict(case.images)
    for path in rendered:
        name = path.relative_to(worker_output).as_posix()
        color = colors[name]
        if color is None:
            check_png_against_golden(path, local_images[name])
        else:
            check_png_color(path, color)
    return submission
