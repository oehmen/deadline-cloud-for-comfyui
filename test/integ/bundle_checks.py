# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Checks of a job bundle that the panel submitted, against what Deadline Cloud and its workers need.

The fake bridge in conftest.py copies each bundle before the server deletes it, with the request
the server sent it: the job parameter values and settings that `deadline` submits with the bundle.
"""

from __future__ import annotations

import difflib
import json
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from conftest import (
    EXTENSION_DIR_NAME,
    MOCK_MODEL_BYTES,
    MOCK_MODEL_NAME,
    QUEUE_PARAMETERS,
    TEST_NODE_PACK,
    ComfyUI,
)
from openjd.model import (
    StepParameterSpaceIterator,
    create_job,
    decode_job_template,
    preprocess_job_parameters,
)
from openjd.model.v2023_09 import Job

from deadline.client.job_bundle.parameters import (
    apply_job_parameters,
    merge_queue_job_parameters,
    read_job_bundle_parameters,
)
from deadline.client.job_bundle.submission import AssetReferences
from deadline.comfyui_submitter import submit


@dataclass
class Submission:
    """A submitted job: the copy of its bundle, and the request the server sent the bridge."""

    job_id: str
    bundle: Path
    request: dict[str, Any]

    @property
    def parameters(self) -> dict[str, str]:
        return self.request["parameters"]

    def local(self, path: str) -> Path:
        """Where a path inside the submitted bundle is in the copy. Other paths stay as they are."""
        try:
            return self.bundle / Path(path).relative_to(self.request["bundleDir"])
        except ValueError:
            return Path(path)


def find_submission(submitted: Path, job_name: str) -> Submission:
    """The one job that was submitted with this name."""
    found = []
    for directory in sorted(submitted.iterdir()):
        request = json.loads((directory / "request.json").read_text(encoding="utf-8"))
        if request["settings"].get("name") == job_name:
            found.append(Submission(directory.name, directory / "bundle", request))
    assert len(found) == 1, f"Expected one job named {job_name!r}, found {len(found)}."
    return found[0]


def _yaml(value: Any) -> list[str]:
    return yaml.safe_dump(value, sort_keys=True, width=100).splitlines()


def check_template(
    submission: Submission,
    description: str | None = None,
    host_requirements: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Checks the repository template plus the mock checkpoint's mapped model root, description,
    and host requirements. These expectations are independent of the production template
    transformation. Returns the template.
    """
    expected = yaml.safe_load(submit.JOB_TEMPLATE.read_text(encoding="utf-8"))
    if description is not None:
        expected["description"] = description
    if host_requirements is not None:
        for step in expected["steps"]:
            step["hostRequirements"] = host_requirements
    expected["parameterDefinitions"].append(
        {
            "name": "ComfyModelRoot0",
            "type": "PATH",
            "objectType": "DIRECTORY",
            "dataFlow": "NONE",
            "default": "",
            "userInterface": {"control": "HIDDEN"},
        }
    )
    [environment] = expected["jobEnvironments"]
    environment["variables"].update(
        {
            "COMFYUI_MODEL_ROOTS": '[["checkpoints", "COMFYUI_MODEL_ROOT_0"]]',
            "COMFYUI_MODEL_ROOT_0": "{{Param.ComfyModelRoot0}}",
        }
    )
    template = yaml.safe_load((submission.bundle / "template.yaml").read_text(encoding="utf-8"))
    if template != expected:
        diff = difflib.unified_diff(
            _yaml(expected), _yaml(template), "expected template", "bundle template", lineterm=""
        )
        raise AssertionError(
            "The bundle's job template isn't the expected one:\n" + "\n".join(diff)
        )
    return template


def create_openjd_job(submission: Submission, template: dict[str, Any]) -> Job:
    """
    Creates the job from the template, with the fake queue's environment parameters, and the
    submitted parameter values with openjd-model, as Deadline Cloud does, so that a value of the
    wrong type, out of range, missing or in neither fails here as it would fail CreateJob.
    """
    definitions = [*template["parameterDefinitions"], *QUEUE_PARAMETERS]
    job_template = decode_job_template(
        template={**template, "parameterDefinitions": definitions}, supported_extensions=["EXPR"]
    )
    job_values = preprocess_job_parameters(
        job_template=job_template,
        job_parameter_values=submission.parameters,
        job_template_dir=submission.bundle,
        current_working_dir=submission.bundle,
    )
    return create_job(job_template=job_template, job_parameter_values=job_values)


def task_parameters(submission: Submission, template: dict[str, Any]) -> list[dict[str, str]]:
    """
    The RunWorkflow step's tasks, in the order OpenJD makes them, each as its task parameters'
    values as Deadline Cloud monitor shows them, such as {"seed": "1", "cfg": "5.0"}. A step
    without task parameters has one task, with none.
    """
    job = create_openjd_job(submission, template)
    [step] = [step for step in job.steps if step.name == "RunWorkflow"]
    if step.parameterSpace is None:
        return [{}]
    return [
        {name: str(value.value) for name, value in task.items()}
        for task in StepParameterSpaceIterator(space=step.parameterSpace)
    ]


def check_parameters(
    submission: Submission, template: dict[str, Any], expected: dict[str, str]
) -> None:
    """
    Runs the Deadline library's bundle validation before applying submitted values, then checks
    the resolved model roots and OpenJD job creation with the fake queue's parameters, then the
    expected parameter values.
    """
    values = submission.parameters
    # Match the SDK's order: hidden parameters must pass bundle validation before overrides.
    parameters = merge_queue_job_parameters(
        job_parameters=read_job_bundle_parameters(str(submission.bundle)),
        queue_parameters=QUEUE_PARAMETERS,
    )
    apply_job_parameters(
        [{"name": name, "value": value} for name, value in values.items()],
        str(submission.bundle),
        parameters,
        AssetReferences(),
    )
    for parameter in parameters:
        if parameter["name"].startswith("ComfyModelRoot"):
            assert parameter["value"] == values[parameter["name"]]
    create_openjd_job(submission, template)
    # The queue environment installs the comfy conda package, which provides ComfyUI and
    # comfy-cli on the worker, from CondaPackages, and from the channels in CondaChannels: the
    # queue's, with deadline-cloud-v2 before deadline-cloud, as the other submitters send them.
    expected = {
        "CondaChannels": "deadline-cloud-v2 deadline-cloud",
        **expected,
    }
    wrong = {name: values.get(name) for name in expected if values.get(name) != expected[name]}
    assert not wrong, f"Job parameter values {wrong} aren't the expected {expected}."


def check_workflow(submission: Submission) -> None:
    """
    Checks that WorkflowFile is inside the bundle, so it's uploaded with the job, and that it's
    the API-format version of the canonical mock image workflow, with its model/sampler wiring.
    """
    workflow_file = submission.parameters["WorkflowFile"]
    assert Path(workflow_file).is_relative_to(submission.request["bundleDir"]), workflow_file
    workflow = json.loads(submission.local(workflow_file).read_text(encoding="utf-8"))
    assert workflow["1"]["class_type"] == "DeadlineTestModelLoader"
    assert workflow["1"]["inputs"]["ckpt_name"] == MOCK_MODEL_NAME
    assert workflow["2"]["class_type"] == "DeadlineTestSampler"
    assert workflow["2"]["inputs"]["model"] == ["1", 0]
    assert workflow["3"]["class_type"] == "SaveImage"
    assert workflow["3"]["inputs"]["images"] == ["2", 0]
    assert workflow["3"]["inputs"]["filename_prefix"] == "DeadlineMock"


def check_asset_references(
    submission: Submission, inputs: list[Path] | None = None, test_pack: bool = True
) -> None:
    """
    Check the original mock checkpoint, staged custom-node source, and exact attachment list,
    with inputs, the files of ComfyUI's input directory that the workflow loads, attached too.
    Only the test node pack is attached: never this extension, whose nodes workers don't need. A
    workflow of core nodes alone (test_pack False) attaches no model or node pack.
    """
    path = submission.bundle / "asset_references.yaml"
    references = yaml.safe_load(path.read_text(encoding="utf-8"))
    filenames = sorted(str(path) for path in inputs or [])
    directories = []
    if test_pack:
        model = Path(submission.parameters["ComfyModelRoot0"]) / MOCK_MODEL_NAME
        pack = Path(submission.parameters["CustomNodesDirectory"]) / TEST_NODE_PACK.name
        assert submission.local(str(model)).read_bytes() == MOCK_MODEL_BYTES
        assert (
            submission.local(str(pack / "__init__.py")).read_bytes()
            == (TEST_NODE_PACK / "__init__.py").read_bytes()
        )
        attached_nodes = submission.local(submission.parameters["CustomNodesDirectory"])
        assert sorted(child.name for child in attached_nodes.iterdir()) == [TEST_NODE_PACK.name]
        filenames = sorted([str(model), *filenames])
        directories = [str(pack)]
    else:
        assert "ComfyModelRoot0" not in submission.parameters
        assert "CustomNodesDirectory" not in submission.parameters
    # Models are attached at their original paths, never staged into the bundle.
    assert not (submission.bundle / "local_models").exists()
    assert not submission.parameters.get("ModelDirectory")
    # This extension is never attached.
    assert not (submission.bundle / "local_nodes" / EXTENSION_DIR_NAME).exists()
    assert references == {
        "assetReferences": {
            "inputs": {"filenames": filenames, "directories": directories},
            "outputs": {"directories": []},
            "referencedPaths": [],
        }
    }


def check_bundle(
    submission: Submission,
    comfy: ComfyUI,
    description: str | None = None,
    host_requirements: dict[str, Any] | None = None,
    parameters: dict[str, str] | None = None,
) -> None:
    """
    Every check of a submitted bundle. The template's replaced fields and the parameter values
    are the ones the test changed.
    """
    template = check_template(submission, description, host_requirements)
    check_parameters(
        submission, template, {**expected_parameters(submission, comfy), **(parameters or {})}
    )
    check_workflow(submission)
    check_asset_references(submission)


def expected_parameters(
    submission: Submission, comfy: ComfyUI, test_pack: bool = True
) -> dict[str, str]:
    """The parameter values every submission from the test server has. A workflow of core nodes
    alone (test_pack False) attaches no model or node pack."""
    # Use the running server's version, independently of the submitter's version-spec helper.
    with urllib.request.urlopen(f"{comfy.url}/system_stats", timeout=10) as response:
        version = json.load(response)["system"]["comfyui_version"]
    release = (
        re.fullmatch(r"v?(\d+)\.(\d+)(?:\.\d+)?", version) if isinstance(version, str) else None
    )
    conda_packages = "comfy"
    if release is not None:
        major, minor = int(release[1]), int(release[2])
        if (major, minor) >= (0, 45):
            conda_packages = f"comfy<{major}.{minor + 1}"
    base_directory = comfy.base_directory
    expected = {
        "CondaPackages": conda_packages,
        "InputDir": str(base_directory / "input"),
        "OutputDir": str(base_directory / "output"),
    }
    if test_pack:
        expected["ComfyModelRoot0"] = str(base_directory / "models" / "checkpoints")
        expected["CustomNodesDirectory"] = str(
            Path(submission.request["bundleDir"]) / "local_nodes"
        )
    return expected
