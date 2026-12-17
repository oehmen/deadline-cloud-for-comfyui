# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Saves a job bundle from the panel's Save bundle as, in a real ComfyUI: the name and location it
starts with, the bundle it writes without submitting anything, asking before it replaces a bundle,
and refusing a folder that isn't a job bundle.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from conftest import BUNDLES_DIRECTORY_NAME, ComfyUI, open_panel
from playwright.sync_api import Locator, Page, expect

JOB_NAME = "Save bundle test"


def submissions(comfy: ComfyUI) -> list[str]:
    """The jobs the fake bridge has been asked to submit."""
    return sorted(path.name for path in comfy.submitted.iterdir())


def open_form(panel: Locator) -> None:
    """Opens Save bundle as's name and location, once the workflow has been read."""
    button = panel.get_by_role("button", name="Save bundle as")
    expect(button).to_be_enabled()
    button.click()
    expect(panel.locator("[data-role='bundle-form']")).to_be_visible()


def name_field(panel: Locator) -> Locator:
    return panel.locator("input[name='bundle-name']")


def location_field(panel: Locator) -> Locator:
    return panel.locator("input[name='bundle-location']")


def parameter_values(bundle: Path) -> dict[str, str]:
    saved = yaml.safe_load((bundle / "parameter_values.yaml").read_text(encoding="utf-8"))
    return {item["name"]: item["value"] for item in saved["parameterValues"]}


def test_save_bundle_as(page: Page, comfy: ComfyUI) -> None:
    bundles = (comfy.base_directory / BUNDLES_DIRECTORY_NAME).resolve()
    before = submissions(comfy)
    panel = open_panel(page)
    panel.get_by_label("Job name").fill(JOB_NAME)

    # It starts with the job's name, in the folder the Deadline Cloud config names.
    open_form(panel)
    expect(name_field(panel)).to_have_value(JOB_NAME)
    expect(location_field(panel)).to_have_value(str(bundles))
    panel.get_by_role("button", name="Save", exact=True).click()

    bundle = bundles / JOB_NAME
    saved = panel.locator("[data-role='saved-bundle']")
    expect(saved).to_have_text(f"Bundle saved to {bundle}")
    expect(panel.locator("[data-role='bundle-form']")).to_have_count(0)
    # A job bundle that deadline bundle submit can submit, and nothing was submitted.
    assert (bundle / "template.yaml").is_file()
    workflow_files = sorted(path.name for path in bundle.glob("*_api.json"))
    assert len(workflow_files) == 1
    values = parameter_values(bundle)
    assert values["WorkflowFile"] == str(bundle / workflow_files[0])
    assert values["deadline:targetTaskRunStatus"] == "READY"
    assert submissions(comfy) == before

    # A bundle of that name is only replaced when the artist agrees.
    (bundle / "notes.txt").write_text("from before", encoding="utf-8")
    open_form(panel)
    panel.get_by_role("button", name="Save", exact=True).click()
    note = panel.locator("[data-role='bundle-form'] .dl-note")
    expect(note).to_contain_text("is already in that folder")
    expect(saved).to_have_count(0)
    assert (bundle / "notes.txt").read_text(encoding="utf-8") == "from before"
    panel.get_by_role("button", name="Overwrite").click()
    expect(saved).to_have_text(f"Bundle saved to {bundle}")
    assert not (bundle / "notes.txt").exists()
    assert (bundle / "template.yaml").is_file()
    # Nothing is left of the bundle that was kept aside meanwhile.
    assert [path.name for path in bundles.iterdir() if path.name.startswith(".")] == []
    assert bundle.is_dir()
    assert submissions(comfy) == before


def test_save_bundle_as_refuses_a_folder_that_is_not_a_job_bundle(
    page: Page, comfy: ComfyUI
) -> None:
    bundles = (comfy.base_directory / BUNDLES_DIRECTORY_NAME).resolve()
    project = bundles / "My project"
    project.mkdir()
    (project / "scene.blend").write_text("precious", encoding="utf-8")
    panel = open_panel(page)

    open_form(panel)
    name_field(panel).fill(project.name)
    panel.get_by_role("button", name="Save", exact=True).click()
    refused = page.get_by_test_id("toast").get_by_text("is not a job bundle")
    expect(refused).to_be_visible()
    # The form stays, to choose another name or location, and the folder is untouched.
    expect(panel.locator("[data-role='bundle-form']")).to_be_visible()
    assert (project / "scene.blend").read_text(encoding="utf-8") == "precious"
    assert [path.name for path in project.iterdir()] == ["scene.blend"]


def test_save_bundle_as_can_be_canceled(page: Page, comfy: ComfyUI) -> None:
    panel = open_panel(page)
    before = submissions(comfy)
    open_form(panel)
    panel.get_by_role("button", name="Cancel").click()
    expect(panel.locator("[data-role='bundle-form']")).to_have_count(0)
    expect(panel.get_by_role("button", name="Save bundle as")).to_be_enabled()
    assert submissions(comfy) == before
