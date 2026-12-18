# Local integration tests

These tests launch an external ComfyUI checkout on the CPU, bind it to
`127.0.0.1`, and drive the submitter with Playwright. Deadline Cloud calls use a
fake bridge; no AWS credentials or remote workers are used.

## GitHub Actions

The `Integration Tests` workflow runs when a pull request is opened, updated with new commits,
or reopened, including draft pull requests. It uses the read-only `pull_request` event, so
fork contributions do not need secrets or write permissions. It also runs after each merge to
`main`, except a release commit that only updates `CHANGELOG.md`, and `Release: Publish` runs
it against the release tag before it builds the installers. It resolves the latest stable
ComfyUI release once per run, fetches its exact Git commit, and verifies the checkout's HEAD
against that resolved commit SHA. The release tag and commit are recorded in the job logs
and summary. This verifies Git commit identity; the release does not publish a SHA256
checksum for its generated source archives. ComfyUI is provisioned outside this repository
on a standard Ubuntu 24.04 CPU runner, which installs CPU PyTorch
and Chromium, and runs the entire `test/integ` suite through `hatch run integ:test`. No GPU, AWS
credentials, licensed software, or model weights are required for this synthetic workflow.
It also declares `workflow_dispatch`; GitHub exposes its manual run button once the workflow
exists on the default branch. Existing Actions runs can be re-run from their run page.

The workflow requires a nonempty JUnit report with every collected test passing and no
skips, failures, or errors, including collection errors. Test names, browser labels and
case counts are unrestricted. The tests themselves validate their workload and image
results; the collector retains diagnostics without imposing render or worker requirements
on other tests. Download its `comfyui-integration-cpu-…` artifact from the
Actions run to inspect the JUnit report, pytest and ComfyUI logs, each OpenJD result and task
log, the checked-in golden, and the local/worker PNGs. The artifact deliberately excludes the
external ComfyUI checkout, Python environments, and attached source trees.

Browser UI screenshots are captured on both successful and failed tests and appear separately
under `browser/`, grouped by test. A successful run includes quick submit and both panel
contexts (the original panel and the reopened workflow) for the current submission tests.
These full-page UI screenshots are
distinct from the 64×64 golden/local/worker render images.

## Setup and run

Use Linux or macOS, Python 3.13 or later, [Hatch](https://hatch.pypa.io/), and
Node.js 22 or later with npm. The fake Deadline tools use POSIX shell scripts,
so the current tests skip on Windows.

Install ComfyUI separately, with its requirements and PyTorch in its own
virtual environment, as in [ComfyUI's manual install](https://docs.comfy.org/installation/manual_install).
The supported ComfyUI and frontend versions are listed in the root
[requirements](../../README.md#requirements). CI installs the CPU build of
PyTorch with uv:

```sh
"$COMFYUI_PATH/.venv/bin/python" -m pip install uv
"$COMFYUI_PATH/.venv/bin/python" -m uv pip install --python "$COMFYUI_PATH/.venv/bin/python" \
  --torch-backend=cpu -r "$COMFYUI_PATH/requirements.txt"
```

Hatch installs the test tooling, OpenJD CLI, comfy-cli, and Pillow, not ComfyUI
or its Python dependencies. After pulling dependency changes into an existing
Hatch environment, run `hatch run integ:sync`.

From this repository's root, set the checkout path once in your shell:

```sh
export COMFYUI_PATH="/absolute/path/to/ComfyUI"
hatch run integ:test
```

The tests find ComfyUI's Python in the checkout's `.venv` or `venv` directory.
If its environment is elsewhere, also set its interpreter before running:

```sh
export COMFYUI_PYTHON="/absolute/path/to/comfyui-environment/bin/python"
```

The first run creates Hatch's `integ` environment, installs the test
dependencies, and downloads Playwright's Chromium. The fixture builds the
panel with npm when needed, starts ComfyUI, and stops it after the tests.
You do not need to start a server or install the submitter into your own
ComfyUI checkout.

To run one submission path, or watch both in a browser:

```sh
hatch run integ:test test/integ/test_quick_submit.py
hatch run integ:test test/integ --headed --slowmo=1000
```

Arguments replace the default test path, so include the path when filtering:

```sh
hatch run integ:test test/integ -k quick
```

## What the mock workflow checks

The fake bridge logs the panel in to a fake farm and queue, runs the real bridge's
`queue` command on a fake Conda queue environment, and copies each submitted bundle
before the server deletes it.

Captured bundles also pass through the real Deadline library's parameter reader before
submitted values are applied, matching the submission validation order. This catches hidden
parameters without defaults that OpenJD execution with supplied values alone would accept.
The checks then merge queue parameters, apply submitted values, and verify mapped model roots.
No AWS calls are made.

`test_comfy_version_default.py` checks the supported-version happy path separately:
it reads the running ComfyUI's `/system_stats`, independently calculates the next-minor
upper bound, and checks both the real `/deadline/plan` response and the parameters
captured after quick submission. On ComfyUI 0.47.0, both must contain
`CondaPackages: comfy<0.48`. It does not call the production version-spec helper
to calculate its expectation. This case skips on versions older than 0.45, whose
fallback is covered by unit tests.

Both `test_quick_submit.py` and `test_panel_submit.py` run the same canonical
synthetic graph from `workflows/mock_image_workflow_ui.json`:

```text
DeadlineTestModelLoader → DeadlineTestSampler → SaveImage
```

The fixture copies our test-only custom-node pack into ComfyUI's temporary
`custom_nodes` directory and generates a small JSON file named
`deadline_mock.safetensors` in its temporary checkpoint directory. This file
contains RGB values, not neural-network weights. Only our mock loader
understands it. The sampler creates a deterministic 64×64 image on the CPU,
and ComfyUI's built-in `SaveImage` writes the PNG.

Before each case, the shared `golden_image` fixture loads that workflow, checks
successful local execution, and compares the saved local PNG directly with
[`golden/mock_image.png`](golden/mock_image.png). This checked-in golden was authored
from the fixed 64×64 RGB(17, 34, 51) pixel specification, independently of ComfyUI,
the mock nodes, and OpenJD. Its [provenance and generation recipe](golden/README.md)
are checked in beside it. The shared Pillow helper requires both images to be PNGs
with matching dimensions, color modes and decoded pixel bytes; the committed golden
defines the expected image.
Each case then submits through its own UI path and checks that its captured bundle lists
the original mock checkpoint, includes the staged custom-node source, and supplies the correct
mapped model-root and node parameters.

Each case then runs its own captured `template.yaml` with `openjd run --step RunWorkflow`.
The template and embedded workload scripts stay unchanged. A separate flat
parameter file keeps captured workload values, drops queue-only parameters,
and explicitly selects `ComfyUIArgs=--cpu` for this local test. OpenJD path mappings
point deleted original bundle paths to the retained bundle, map the original model folder to
independent copies of exactly the listed model attachments, and map input and output paths
to new worker directories. The output directory starts empty; the input directory gets a copy
of only the input files the bundle's `asset_references.yaml` attaches, at their paths relative
to ComfyUI's input folder, as job attachments would download them. Models are copied outside
the worker's default model directories; the test checks that the worker's extra model paths
configuration uses the mapped folder. A workflow of core nodes alone loads no model, so it has
no model folder to map. A separate ComfyUI source copy excludes the UI's models, custom nodes,
state, and `extra_model_paths.yaml`.

The real template starts its own ComfyUI server through comfy-cli, executes the
captured workflow with `comfy run`, and stops the server. The test requires a
successful OpenJD session and one completed task, then compares the worker PNG's
format, dimensions, mode, and every decoded pixel directly with the same checked-in golden.
The worker must produce its own image; the earlier local render cannot satisfy this
check. There is no separate bundle-only case or duplicate standalone mock-workflow test.

`test_quick_submit.py` sets the job name in the popover and submits; the popover's row
must name the submitted job ID. `test_panel_submit.py` sets the job name, description,
priority, the maximum retries, failed tasks and workers, Output Directory, Workflow
Timeout and the GPU memory host requirement in the panel, and submits from its footer.
The settings saved in the workflow's `extra.deadlineCloud` must hold these values, with
no paths but Output Directory and no farm or queue IDs, and opening the workflow in a new
browser must show them again.

`bundle_checks.py` checks both bundles the same way. It creates the job from the template
and the parameter values with openjd-model, as Deadline Cloud does, so a value of the
wrong type, out of range or missing fails. Conda Channels must be the fake queue's
`deadline-cloud` with `deadline-cloud-v2` before it, the workflow file must be the
API-format workflow inside the bundle, and `asset_references.yaml` must list exactly the
generated mock checkpoint and custom-node pack. What the `comfy` conda package needs of
the job template on the workers, such as `comfy launch --background` with a base
directory that has `custom_nodes/`, is checked by
`test/unit/deadline_submitter_for_comfyui/test_worker_contract.py`, which
`hatch run test` runs.

The runtime reuses the configured ComfyUI interpreter and explicitly exposes its
installed libraries to the template's child virtual environment. A small launcher
redirects only comfy-cli's configuration location before invoking its real CLI;
the user's existing server registry and installation stay separate. Automatic
ComfyUI-Manager activation is disabled in this temporary CLI configuration.

Runner inputs, the exact command/runtime paths, `openjd-result.json`, `openjd.log`,
stderr, the preserved session directory, `local.png`, and worker output remain under pytest's
temporary test directory. To retain them at a chosen location, pass a **new**
directory: `hatch run integ:test test/integ --basetemp=/tmp/my-new-comfyui-run`.
Pytest replaces an existing `--basetemp` directory.

## What the list workflows check

`test_list_tasks.py` runs workflows whose lists come from core nodes: Create List and Load Image
(from Folder). `test_value_nodes.py` varies workflow values with this extension's Int Values, Float
Values, Text Values and Combine Values nodes. Their workflows use the test pack's
`DeadlineTestValueSampler`, whose fields are named like KSampler's `seed` and `cfg` and CLIP Text
Encode's `text`, and whose 64×64 image is a solid color derived from a SHA-256 of its values.
`image_checks.value_color` computes the same color on its own, so every image shows which values
made it. The folder case writes solid-color PNGs, and a JPEG with an EXIF rotation, into ComfyUI's
input folder; they're generated, not checked in.

`graphs.py` builds each workflow in the browser through ComfyUI's LiteGraph API, setting widgets by
name and connecting slots by name, as an artist does, so Create List and Combine Values grow their
slots as they do in the UI. `task_checks.py` holds the checks that the workflow cases share. Each
case:

1. Clicks **Run** and checks every file the local run saves: its name, with each item added to the
   Save node's prefix (`Folder_image-bag_00001_.png`), and its pixels.
2. Checks the side panel: its drawers are unchanged, with no Tasks section, Submit is on, and under
   Job name it has the warning that lists are matched one to one exactly when they meet outside
   Combine Values. Checks the quick submit popover's too, then submits from the popover, whose
   confirmation names the job and the job ID it created.
3. Creates the job with openjd-model and checks its tasks, in OpenJD's order, as Deadline Cloud
   monitor shows their parameters (`seed=1`, `image=bag`).
4. Checks that the bundle attaches the input files the workflow loads, and the test node pack and
   its mock checkpoint only when the workflow uses them, never this extension.
5. Runs every task of the captured bundle with OpenJD on the ComfyUI copy, in one session. The copy
   has no custom nodes but the attached test pack, so a task only runs if the task script replaced
   every value node. The worker must write the local run's file names, with the same pixels.

The suite keeps to the basic flows and one refusal, which need a real ComfyUI and OpenJD; the unit
tests cover the rest of the planning, naming, the one-task cases and the limits. Its tests:

- `test_create_list_items_run_as_tasks_named_like_a_local_run`, for each of:
  - `create-list`: a task for each item of a Create List of Int nodes, numbered from 1 in the file
    names and the task parameters, as a local run names them.
  - `matched-lists`: a Create List of Text nodes through a text encoder, meeting a Create List of
    seeds at the sampler, so they're matched one to one, the shorter list repeating its last item,
    with the panel's warning.
- `test_folder_images_run_one_task_per_image_as_a_local_run_loads_them`: Load Image (from Folder)
  tasks in the order ComfyUI lists the folder, named by file name, with a JPEG's EXIF rotation as a
  local run loads it.
- `test_values_run_as_tasks_named_like_a_local_run`, for each of:
  - `combine`: every combination through Combine Values, the first input slowest: an Int Values list
    with a seed only 64 bits hold, which OpenJD must carry to the worker exactly, and a Float Values
    range.
  - `indirect`: Text Values through a text encoder, meeting an Int Values range at the sampler, so
    they're matched one to one, the shorter list repeating its last value, with the panel's warning.
- `test_a_job_over_the_limits_isnt_submitted`: 1,025 cfg values, over the 1,024 values a job lists;
  quick submit and the panel say so, with Submit off, and nothing is submitted.
- `test_value_nodes_show_what_they_make`: the category and display names, that each outputs a
  ComfyUI list, each node's preview line as it's edited, including a repeated value, and the mode
  widgets it shows.
- `test_combine_values_grows_its_slots`: a new empty slot after each connected list, outputs typed
  like their inputs, and the preview's count of combinations as the lists are edited.

This covers real local bundle execution as well as submission packaging. It does
not test AWS submission, uploads, scheduling, service-managed queue environments,
production model loading, neural inference, or image quality.

The mock model and candidate images are generated in temporary directories.
The one checked-in image is our authored synthetic golden fixture. No pretrained
weights, third-party assets, or model downloads are needed.

## Troubleshooting

- If all tests skip, check that `COMFYUI_PATH` is exported and that ComfyUI's
  virtual environment exists. Missing checkout/interpreter configuration is
  reported as a skip.
- If ComfyUI fails to start, check the server-log excerpt in the failure.
  `COMFYUI_PYTHON` must name an interpreter with ComfyUI's requirements and
  PyTorch installed.
- If Playwright reports a missing Chromium executable after a dependency
  update, reinstall it in the integration environment:
  `hatch run integ:python -m playwright install chromium`.
- If the fixture finds an installer-generated `dependencies` directory in
  this repository, it refuses to run because that would select the real
  Deadline library. Use a development checkout without that generated bundle.
