# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Submits a workflow from the quick submit popover with only its job name changed, and checks the
job bundle the server submitted: the repository's job template with mapped model-root parameters
and values that make a valid job for the comfy conda package's workers.

The shared synthetic image workflow must execute from this path's actual captured bundle
through OpenJD and match the checked-in synthetic golden image.
"""

from __future__ import annotations

from pathlib import Path

from bundle_checks import check_bundle, find_submission
from conftest import FARM_ID, FARM_REGION, QUEUE_ID, ComfyUI, open_popover
from local_job import check_rendered_job
from playwright.sync_api import Page, expect

JOB_NAME = "Quick submit test"


def test_quick_submit(page: Page, comfy: ComfyUI, golden_image: Path, tmp_path: Path) -> None:
    popover = open_popover(page)
    popover.get_by_label("Job name").fill(JOB_NAME)
    popover.get_by_role("button", name="Submit", exact=True).click()

    # The popover's one row names the job it created, until the next submit.
    row = popover.locator(".dl-pop-status [data-role='submitted']")
    expect(row).to_contain_text(f"Submitted {JOB_NAME} as job-")
    submission = find_submission(comfy.submitted, JOB_NAME)
    expect(row).to_have_text(f"Submitted {JOB_NAME} as {submission.job_id}")
    expect(row.get_by_role("button", name="Copy job ID")).to_be_visible()
    assert submission.request["farmId"] == FARM_ID
    assert submission.request["region"] == FARM_REGION
    assert submission.request["queueId"] == QUEUE_ID
    check_bundle(submission, comfy)
    check_rendered_job(submission, comfy, golden_image, tmp_path / "worker")
