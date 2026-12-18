# Development

This project uses [Hatch](https://hatch.pypa.io/), set up like the `aws-deadline/deadline-cloud-for-*`
repositories. The version comes from git tags through `hatch-vcs`.

```
pip install -r requirements-development.txt
```

The panel is written in TypeScript, in `frontend/`. Changing it needs Node.js 22 or later:

```
cd frontend
npm ci
```

## Layout

| Path | Contents |
|---|---|
| `__init__.py` | The source custom-node entry point. A source installation imports it from `custom_nodes/`; the packaged installer imports its owned payload through the loader below. |
| `installer/comfyui_loader.py` | The small registration installed in ComfyUI's `custom_nodes/`. It reads the pointer to the payload owned by the installation prefix. |
| `install_submitter.py` | The setup script for users. It's tested in `test/unit/test_install_submitter.py`. It copies only the files in its `RUNTIME_FILES` and `PANEL_FILES`, so a module added to the package has to be added there too, which a unit test checks. |
| `docs/tasks.md` | The customer page for the value nodes and lists that run as tasks, which the README links to. `install_submitter.py` copies it. |
| `src/deadline/comfyui_submitter/submit.py` | Helpers for the job bundle, its parameters and validating the request. They don't import ComfyUI, so they're unit tested. |
| `src/deadline/comfyui_submitter/value_nodes.py` | The **Int Values**, **Float Values**, **Text Values** and **Combine Values** nodes (`DeadlineIntValues`, `DeadlineFloatValues`, `DeadlineTextValues` and `DeadlineCombineValues`), on ComfyUI's `comfy_api.latest` node API. The root `__init__.py` adds them to its `NODE_CLASS_MAPPINGS`, which the installer's loader forwards. |
| `src/deadline/comfyui_submitter/values.py` | The values each node makes, Combine Values' combinations, the nodes' own messages, and how floats are written. It doesn't import ComfyUI, so the nodes, the task planning and the tests share it. |
| `src/deadline/comfyui_submitter/tasks.py` | Plans how a workflow's lists run as tasks: the value nodes, Combine Values, core Create List and Load Image (from Folder). It works out the task parameters and their combination, their names (the field each list connects to, through Combine Values) and the file name suffixes, the limits, the Save nodes that only the first task saves, the one-task fallback, and the panel's messages: `OVER_THE_LIMITS`, `CONNECTED_FIELD`, `UNNAMED_SAVER`, `UNCONNECTED_OUTPUT`, `CANT_SPLIT`, `TEMPLATE_REFUSAL`, `ONE_TASK_WARNING`, `TEMPLATE_WARNING` and `PAIRING_WARNING`, which `_runs_in_pairs` alone decides. It marks the workflow with `deadline_*` `_meta` keys for the job template's task script, replaces the value nodes it doesn't split with core Create List nodes that hold the same values, replaces a Combine Values that no Save node uses with its inputs, leaves out the value nodes and Combine Values that no output node uses, with the nodes after them, and names a local run's outputs with core Create List nodes. It doesn't import ComfyUI. |
| `src/deadline/comfyui_submitter/routes.py` | The `/deadline/...` routes on the ComfyUI server: `plan`, `cloud/<command>`, `bundle`, `jobs`, `jobs/confirm`, `jobs/cancel` and `choose`. It reads which nodes take whole lists or make them, and which are output nodes, from ComfyUI's node classes, leaves the extension's own nodes out of the attached custom node packs, and registers the prompt handler that adds each run's values to a local **Run**'s file names. |
| `src/deadline/comfyui_submitter/bridge.py` | Calls `deadline.client.api` for the routes. It runs in the Deadline Cloud CLI's Python (`python -I bridge.py <command>`), or, in an installer's installation, in ComfyUI's Python with the extension's `dependencies` folder (`python -I -S bridge.py --dependencies <folder> <command>`). It speaks JSON lines, so it only imports the standard library and `deadline`. |
| `frontend/src/extensions/deadline-cloud/` | The frontend extension's TypeScript. `deadline_submit.ts` registers the commands, the action bar button and the sidebar tab; `deadline_ui.ts` is the panel and the quick submit popover, in plain DOM with ComfyUI's theme variables; `deadline_values.ts` is the value nodes' frontend: the fields of each mode, the preview line and Combine Values' slots; `value_preview.ts` has the preview's value rules, which follow `values.py`, and imports nothing, so its tests run it in Node. The folder mirrors where ComfyUI serves the extension. Imports such as `../../scripts/app.js` load ComfyUI's runtime modules; their ambient types are declared in `frontend/src/comfy_app.d.ts` and `frontend/src/comfy_api.d.ts`. |
| `src/deadline/comfyui_submitter/web/` | The compiled JavaScript that ComfyUI serves, built from `frontend/`. It isn't committed. |
| `src/deadline/comfyui_submitter/comfy_cli_job_template.yaml` | The job template. Each submission copies it into a new job bundle in `deadline_submissions/` in ComfyUI's user directory, with the workflow, the models and custom nodes it attaches and the list of input files, and with a task parameter for each list that `tasks.py` splits. See [The job bundle](docs/job-reference.md#the-job-bundle). Its `RunWorkflow` task script reads each task's values (the `TASK_VALUES = {}` line marks it), replaces each value node it splits with a one-item core Create List that holds the task's value, so the value reaches its field through a link as in a local run, connects the fields after Combine Values to what its inputs then are, keeps only the task's item of each Create List, loads each Load Image (from Folder) from a folder that holds only the task's image, adds the values to the Save nodes' file name prefixes, lets only the first task save a Save node that no list reaches, fails if a value node or Combine Values is left for a worker that doesn't have it, and stops the workflow when the task is canceled. Its server environment starts ComfyUI with **Input Directory** as its input folder, or, for a job that splits a Load Image (from Folder) or whose **Input Directory** isn't on the worker, with a session-local one, `<session>/comfyui/input`, that holds a hard link to, or a copy of, each input file the workflow names, so a job only reads the input folder; the folder that holds a Load Image (from Folder) task's image is made there. |
| `installer/` | The InstallBuilder project for the standalone Linux, Windows and macOS installers that developers build and test, with its images and icons. |
| `install_builder/` | The InstallBuilder component that keeps the extension and dependencies under the installation prefix and registers the loader in the selected ComfyUI folder. The standalone installers and the Deadline Cloud submitter installer, which customers use, both include it. |
| `scripts/` | The installer build: `build_installer_cli.py` and `build_installer.py` run it, `deps_bundle.py` builds the dependency bundle, and `find_installbuilder.py` finds InstallBuilder. |
| `pipeline/` | The build and test entry points that the organization's reusable installer build workflow runs. |
| `test/unit/` | Unit tests. |
| `test/installer/` | Tests that run a built installer and its uninstaller. |
| `test/integ/` | Playwright tests that submit from the panel and the quick submit popover in a real ComfyUI, with the Deadline Cloud tools faked. See [Integration tests](#integration-tests). |
| `docs/` | The user documentation that the README links to. Its screenshots are in `docs/images/`. |

## Commands

| Command | Description |
|---|---|
| `hatch run test` | Run the unit tests with coverage. |
| `hatch run all:test` | Run the unit tests on Python 3.13 and 3.14. |
| `hatch run lint` | Run ruff, black and mypy. |
| `hatch run fmt` | Format with black, then run ruff. |
| `hatch build` | Build the sdist and the wheel into `dist/`. |
| `hatch version` | Print the version that hatch-vcs derives from git. |
| `hatch run integ:test` | Run the integration tests, which drive the panel in the ComfyUI that `COMFYUI_PATH` names. |
| `npm run build` | In `frontend/`: type-check the TypeScript and compile it into `src/deadline/comfyui_submitter/web/`. |
| `npm run check` | In `frontend/`: type-check only. |

The panel tests in `test/unit`, and the value nodes' `test_value_preview.py` and
`test_value_nodes_frontend.py`, compile the TypeScript into a temporary folder and run it in Node.
They're skipped until `npm ci` has run in `frontend/`.

## Building the installer

Customers install the extension with the Deadline Cloud submitter installer, which includes
`install_builder/deadline-cloud-for-comfyui.xml`. The standalone installer that this section builds
is for development and testing.

The installer is built on the operating system and CPU it's for: Linux x86_64, Windows x64 or
macOS on Apple silicon. The dependency bundle's compiled modules are for the build machine's CPU.
It needs [InstallBuilder](https://installbuilder.com/), and the Hatch and Node.js setup above:

```
hatch run installer:build-installer --local-dev --install-builder-path /path/to/InstallBuilder --output-dir dist
```

The build:

1. Builds the panel, so the installer includes it.
2. Builds `dependency_bundle/deadline_cloud_for_comfyui_submitter-deps.zip` from the `installer`
   dependency group in `pyproject.toml`. Packages with compiled modules are installed for Python
   3.13 and 3.14 and flattened into one folder.
3. Runs InstallBuilder on `installer/DeadlineCloudForComfyUISubmitter.xml`.

Without a license, InstallBuilder builds an evaluation installer, which `--local-dev` allows.
Release builds use `--dev` or `--install-builder-license-path`, with `--install-builder-s3-bucket`
to download InstallBuilder.

To test the installer, copy it into the repository root and run `hatch run test-installer`, or set
`COMFYUI_INSTALLER_PATH` to it. The tests install into temporary folders and uninstall again. Linux
uses the `linux-x64` InstallBuilder target and a `.run` executable with an `uninstall` executable.
Native dependencies are built on Linux so the bundle matches the host.

Run the installer tests manually against a built installer. They cover installation,
compiled dependency imports, file ownership/permissions, invalid destinations,
and uninstallation while preserving the rest of ComfyUI. Linux Desktop cases cover
the home-directory registry, ignoring a custom `XDG_DATA_HOME`, first-build selection, existing
`~/ComfyUI` and explicit folder precedence, and manual selection when the registry
is missing or invalid. They skip if a Desktop registry or `~/ComfyUI` already exists
to preserve user files.

The manually triggered **Build Installers** workflow supports Linux, Windows and macOS and runs
the AWS Deadline Cloud organization's reusable installer build workflow. The local build and test
commands above work on each platform. The source installer and ComfyUI/OpenJD integration tests
run on Linux in CI; packaged installer lifecycle tests are separate manual checks.

## Testing in ComfyUI

The route tests in `test/unit` stub ComfyUI's `server` and `folder_paths` modules, and use a fake
`deadline` CLI and a fake CLI Python (`COMFYUI_DEADLINE_PYTHON`) in place of the bridge. The bridge
tests use a stand-in for `deadline.client.api`. The frontend extension and the real library need
a running ComfyUI, so test them by hand:

1. Install ComfyUI 0.45 or later, then install this checkout into it
   [from source](docs/installation.md#installing-from-source) with `--link`, so that it loads your
   changes when ComfyUI restarts.
2. Check the server log for errors that start with `Deadline Cloud Submitter:`. Then open
   ComfyUI, open the **Deadline Cloud** sidebar tab, and check that **Job submission settings**
   shows your login status and your default farm and queue, and
   **Advanced settings > Attachments** the models, custom nodes and input files the workflow uses.
   When you aren't logged in, check that **Submit to Deadline Cloud** next to **Run** opens the
   panel with **Job submission settings** open and **Log in**.
3. Click **Submit to Deadline Cloud** next to **Run**, and submit an image-to-image workflow from
   its popover, with its model on this machine. Check the upload progress in the popover, then the
   job's name and ID. Check the job in Deadline Cloud monitor. When it finishes, run
   `deadline job download-output --job-id <job ID>` and check that the image is in ComfyUI's
   output directory.
4. Set a host requirement under **Advanced settings > Host requirements**, such as
   **GPU memory (GiB)**, submit, and check the job's host requirements in Deadline Cloud monitor.
   Then check that **Reset all to defaults** goes back to the template's, which has none.
5. Submit a workflow that uses a custom node installed on this machine, to a worker that doesn't
   have it. Check that the job log lists it under `Attached custom nodes` and that the job
   succeeds. Then remove the pack with its **✕** under **Advanced settings > Attachments**, submit
   again, and check that the job fails on the missing node.
6. Wire three prompts into a **Create List** that feeds a text-to-image workflow's prompt. Click
   **Run**, and check that ComfyUI saves three images with the item in each file name, from
   `ComfyUI_text-1_00001_.png` to `ComfyUI_text-3_00001_.png`. Submit, and check that the job's
   `RunWorkflow` step has three tasks, one for each prompt, with parameters such as `text=1`, and
   that the downloaded outputs have the same file names as the local ones.
7. Put three images in a folder in ComfyUI's input directory, and load it with
   **Load Image (from Folder)** in an image-to-image workflow. Click **Run**, and check that each
   file name has its image's name, such as `ComfyUI_image-shoe_00001_.png`. Submit, and check that
   the job has a task for each image, with parameters such as `image=shoe`, that nothing was added
   to the input folder, and that the downloaded outputs have the same file names as the local
   ones.
8. Add **Int Values** with **Range** from 1 to 4 and **Float Values** with **List** `5, 6.5, 8`,
   and connect them to a text-to-image workflow's KSampler: Int Values to **seed** and
   Float Values to **cfg**. Check that the nodes show `4 values: 1, 2, 3, 4` and
   `3 values: 5.0, 6.5, 8.0`. Click **Run**, and check that ComfyUI saves 4 images, from
   `ComfyUI_seed-1_cfg-5.0_00001_.png` to `ComfyUI_seed-4_cfg-8.0_00001_.png`, the fourth seed
   with the last cfg again. Check that **Advanced settings > Attachments** doesn't list this
   extension's custom node pack. Check that the panel, under **Job name**, and the quick submit
   popover show the full warning that the lists are matched one to one, and that **Submit** stays
   on. Quick submit, and check that Deadline Cloud monitor lists 4 tasks, from `seed=1, cfg=5.0` to
   `seed=4, cfg=8.0`, and that the downloaded outputs have the same file names as the local ones.
9. Connect step 8's two value nodes to **Combine Values** instead, then its **a** output to
   KSampler's **seed** and its **b** output to **cfg**. Check that Combine Values shows
   `4 × 3 = 12 combinations`, and that the warning that the lists are matched one to one is gone.
   Click **Run**, and check that ComfyUI saves 12 images, from `ComfyUI_seed-1_cfg-5.0_00001_.png`
   to `ComfyUI_seed-4_cfg-8.0_00001_.png`. Quick submit, and check that Deadline Cloud monitor lists
   12 tasks, from `seed=1, cfg=5.0` to `seed=4, cfg=8.0`, and that the downloaded outputs have the
   same file names as the local ones.

To exercise the routes without the frontend:

```
curl -s -X POST -H 'Content-Type: application/json' http://127.0.0.1:8188/deadline/cloud/status --data '{}'
curl -s -X POST -H 'Content-Type: application/json' http://127.0.0.1:8188/deadline/plan \
  --data '{"name": "curl test", "workflow": {"1": {"class_type": "SaveImage", "inputs": {}}}}'
```

To run a bridge command by hand, with the CLI's Python:

```
echo '{}' | /path/to/deadline-cli-python -I src/deadline/comfyui_submitter/bridge.py status
```

## Integration tests

The integration tests in `test/integ` submit a mock image workflow from the panel and the quick
submit popover, and workflows with lists and the value nodes, in a real ComfyUI, with the
Deadline Cloud tools faked, then run each captured job bundle locally with OpenJD. For setup,
commands and what they check, see [Local integration tests](test/integ/README.md).

Arguments after `hatch run test` replace the default test path, so name it when you pass any, as
in `hatch run test test/unit -k contract`.
