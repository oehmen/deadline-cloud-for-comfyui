# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""Run the actual UI-generated bundle in an isolated local OpenJD session."""

from __future__ import annotations

import ast
import configparser
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import yaml
from bundle_checks import Submission
from conftest import ComfyUI
from image_checks import check_png_against_golden


def run_captured_job(submission: Submission, comfy: ComfyUI, work: Path, tasks: int = 1) -> Path:
    """Return the fresh worker output directory; retain runner inputs and logs in work.

    Only the CPU runtime option differs from the captured workload values. OpenJD maps its
    original paths to the retained bundle, copied model attachments, and independent fresh worker
    input/output directories, and runs every task of the RunWorkflow step, which must have tasks
    tasks, in one session. The worker input directory gets a copy of each input file the bundle
    attaches, at its path relative to ComfyUI's input directory, as job attachments downloads
    them. No template scripts are replaced, and no Deadline queue environment or network upload
    is simulated.
    """
    openjd = shutil.which("openjd")
    assert openjd is not None, "Install the integration dependencies: hatch run integ:sync"
    assert shutil.which("comfy") is not None, "Install comfy-cli: hatch run integ:sync"
    work.mkdir()
    checkout = work / "ComfyUI"

    def ignore(directory: str, names: list[str]) -> set[str]:
        excluded = {"__pycache__", ".DS_Store"}
        if Path(directory) == comfy.checkout:
            excluded.update(
                {
                    ".git",
                    ".venv",
                    "venv",
                    "models",
                    "custom_nodes",
                    "input",
                    "output",
                    "user",
                    "temp",
                    "extra_model_paths.yaml",
                }
            )
        return set(names) & excluded

    shutil.copytree(comfy.checkout, checkout, ignore=ignore)
    for name in ("models", "custom_nodes"):
        (checkout / name).mkdir()
    input_dir, output_dir = work / "input", work / "output"
    input_dir.mkdir()
    output_dir.mkdir()
    assert output_dir != comfy.base_directory / "output"
    assert not list(output_dir.iterdir())
    _download_attached_inputs(submission, input_dir)
    original = Path(submission.request["bundleDir"])
    assert not original.exists(), "The original submission must be gone before replaying its copy."
    rules = [
        (str(original), submission.bundle),
        (submission.parameters["InputDir"], input_dir),
        (submission.parameters["OutputDir"], output_dir),
    ]
    # Copy exactly the listed model inputs, outside the worker's default model directories.
    # The render must find them through the template's mapped model-root configuration. A
    # workflow of core nodes alone loads no model, so it has no model root.
    model_root = submission.parameters.get("ComfyModelRoot0")
    worker_model_root = work / "model-attachments"
    if model_root is not None:
        original_model_root = Path(model_root)
        worker_model_root.mkdir()
        references = yaml.safe_load((submission.bundle / "asset_references.yaml").read_text())
        model_files = [
            Path(filename)
            for filename in references["assetReferences"]["inputs"]["filenames"]
            if Path(filename).is_relative_to(original_model_root)
        ]
        assert model_files, "The synthetic workflow must attach its mock checkpoint."
        for source in model_files:
            target = worker_model_root / source.relative_to(original_model_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            assert not target.samefile(source), "Worker models must be independent copies."
        rules.append((str(original_model_root), worker_model_root))
    template_path = submission.bundle / "template.yaml"
    template_bytes = template_path.read_bytes()
    template = yaml.safe_load(template_bytes)
    names = {parameter["name"] for parameter in template["parameterDefinitions"]}
    parameters = {name: value for name, value in submission.parameters.items() if name in names}
    parameters["ComfyUIArgs"] = "--cpu"
    (work / "parameters.json").write_text(json.dumps(parameters, indent=2), encoding="utf-8")
    mappings = {
        "version": "pathmapping-1.0",
        "path_mapping_rules": [
            {"source_path_format": "POSIX", "source_path": source, "destination_path": str(target)}
            for source, target in rules
        ],
    }
    (work / "path-mapping.json").write_text(json.dumps(mappings, indent=2), encoding="utf-8")

    # comfy-cli has no config-directory override. Redirect ONLY its config location before
    # invoking the real entrypoint, including the "comfy launch" background child's invocation.
    # Its real launch/run/stop commands, Python selection and protocol remain unchanged.
    cli_config = work / "cli-config"
    cli_config.mkdir()
    (cli_config / "config.ini").write_text(
        "[DEFAULT]\nenable_tracking = False\nmanager_gui_mode = disable\n", encoding="utf-8"
    )
    launcher = work / "comfy_cli_local.py"
    launcher.write_text(
        "# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.\n"
        "import os\n"
        "from comfy_cli import constants\n"
        "constants.DEFAULT_CONFIG = dict.fromkeys(constants.OS, os.environ['LOCAL_COMFY_CONFIG'])\n"
        "os.environ['PYTHONPATH'] = os.environ['LOCAL_COMFY_PURELIB']\n"
        "from comfy_cli.__main__ import main\n"
        "main()\n",
        encoding="utf-8",
    )
    tools = work / "bin"
    tools.mkdir()
    command = tools / "comfy"
    command.write_text(
        f"#!/bin/sh\nexec env -u PYTHONPATH {shlex.quote(sys.executable)} "
        f'{shlex.quote(str(launcher))} "$@"\n',
        encoding="utf-8",
    )
    command.chmod(0o755)
    # The template layers a system-site-packages venv for attached nodes. Explicitly expose
    # the provisioned ComfyUI libraries there without modifying the user's existing venv.
    purelib = subprocess.check_output(
        [comfy.python, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True
    ).strip()
    # Apply the ComfyUI libraries to session actions, not the OpenJD interpreter. The comfy
    # launcher likewise clears them while starting Hatch's Python, then passes them only to
    # its children. ComfyUI and Hatch can therefore use different Python minor versions.
    runtime_path = work / "runtime-environment.yaml"
    runtime_path.write_text(
        yaml.safe_dump(
            {
                "specificationVersion": "environment-2023-09",
                "environment": {
                    "name": "LocalComfyLibraries",
                    "variables": {"PYTHONPATH": purelib},
                },
            }
        ),
        encoding="utf-8",
    )
    sessions = work / "sessions"
    sessions.mkdir()
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "VIRTUAL_ENV", "CONDA_PREFIX"}
        and not key.startswith("COMFYUI_")
    }
    env.update(
        {
            "PATH": os.pathsep.join(
                [str(tools), str(Path(comfy.python).parent), os.environ.get("PATH", "")]
            ),
            "LOCAL_COMFY_PURELIB": purelib,
            "PYTHONDONTWRITEBYTECODE": "1",
            "COMFYUI_LOCATION": str(checkout),
            "COMFY_NO_TELEMETRY": "1",
            "LOCAL_COMFY_CONFIG": str(cli_config),
            "TMPDIR": str(sessions),
        }
    )
    args = [
        openjd,
        "run",
        str(template_path),
        "--step",
        "RunWorkflow",
        "--environment",
        str(runtime_path),
        "--job-param",
        (work / "parameters.json").as_uri(),
        "--path-mapping-rules",
        (work / "path-mapping.json").as_uri(),
        "--extensions",
        "EXPR",
        "--output",
        "json",
        "--preserve",
    ]
    (work / "command.json").write_text(
        json.dumps(
            {
                "argv": args,
                "runtime": {
                    key: env[key]
                    for key in (
                        "PATH",
                        "LOCAL_COMFY_PURELIB",
                        "COMFYUI_LOCATION",
                        "LOCAL_COMFY_CONFIG",
                        "TMPDIR",
                    )
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    result_path, stderr_path = work / "openjd-result.json", work / "openjd-stderr.log"
    timed_out = False
    with result_path.open("w") as stdout, stderr_path.open("w") as stderr:
        process = subprocess.Popen(args, env=env, cwd=work, stdout=stdout, stderr=stderr)
        try:
            # The server starts once per session; each task then runs on the warm server.
            process.wait(timeout=300 + 30 * tasks)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        finally:
            # OnExit normally stops the server. Also clean up failures before onEnter publishes
            # its port, using ONLY this run's isolated comfy-cli registry.
            config = configparser.ConfigParser()
            config.read(cli_config / "config.ini")
            background = config["DEFAULT"].get("background")
            if background:
                _, port, _ = ast.literal_eval(background)
                stopped = subprocess.run(
                    [str(command), "--skip-prompt", "stop", "--port", str(port)],
                    env=env,
                    stdout=stderr,
                    stderr=stderr,
                    timeout=30,
                    check=False,
                )
                with socket.socket() as probe:
                    probe.settimeout(1)
                    assert probe.connect_ex(("127.0.0.1", int(port))) != 0, (
                        f"Worker port {port} still listening after comfy stop "
                        f"(exit {stopped.returncode}). Logs: {work}"
                    )
    diagnostics = result_path.read_text() + "\n" + stderr_path.read_text()
    assert not timed_out, f"OpenJD timed out. Logs: {work}\n{diagnostics[-12000:]}"
    assert process.returncode == 0, f"OpenJD failed. Logs: {work}\n{diagnostics[-12000:]}"
    result = json.loads(result_path.read_text())
    messages = "\n".join(entry.get("message", "") for entry in result["logs"])
    (work / "openjd.log").write_text(messages, encoding="utf-8")
    assert result["status"] == "success", result
    assert result["step_name"] == "RunWorkflow", result
    assert result["chunks_run"] == tasks, result
    port_match = re.search(r"openjd_env: COMFYUI_PORT=(\d+)", messages)
    assert port_match, f"The worker never published its ComfyUI port. Logs: {work}"
    with socket.socket() as probe:
        probe.settimeout(1)
        assert (
            probe.connect_ex(("127.0.0.1", int(port_match[1]))) != 0
        ), f"Worker server still running after OpenJD onExit. Logs: {work}"
    assert template_path.read_bytes() == template_bytes, "The captured template was modified."
    configs = list(sessions.rglob("extra_model_paths.yaml"))
    assert len(configs) == 1, f"Expected one worker model-path config, found {configs}."
    # The template leaves the file empty when it has no folders to list, as for a workflow of
    # core nodes alone, with no models or custom nodes attached.
    text = configs[0].read_text(encoding="utf-8")
    model_paths = json.loads(text) if text.strip() else {}
    if model_root is not None:
        assert model_paths["attached_model_root_0"] == {"checkpoints": str(worker_model_root)}
    else:
        assert not any(key.startswith("attached_model_root_") for key in model_paths), model_paths
    return output_dir


def _download_attached_inputs(submission: Submission, input_dir: Path) -> None:
    """Copy the input files the bundle attaches from ComfyUI's input directory, as job
    attachments would download them to where InputDir is mapped. Only listed files are copied,
    so a file the submitter forgot to attach is missing on the worker, as on a real one."""
    references = yaml.safe_load((submission.bundle / "asset_references.yaml").read_text())
    local_input = Path(submission.parameters["InputDir"])
    for filename in references["assetReferences"]["inputs"]["filenames"]:
        path = Path(filename)
        if path.is_relative_to(local_input):
            target = input_dir / path.relative_to(local_input)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def check_rendered_job(
    submission: Submission, comfy: ComfyUI, golden_image: Path, work: Path
) -> None:
    """Replay this UI path's own bundle and compare its fresh worker PNG with the golden."""
    output = run_captured_job(submission, comfy, work)
    rendered = list(output.rglob("*.png"))
    assert len(rendered) == 1, rendered
    check_png_against_golden(rendered[0], golden_image)
