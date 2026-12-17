# Installation

Install the extension with the Deadline Cloud submitter installer, or from source.

- [The Deadline Cloud submitter installer](#the-deadline-cloud-submitter-installer)
  - [Choosing the ComfyUI folder](#choosing-the-comfyui-folder)
  - [Installing without prompts](#installing-without-prompts)
  - [What the installer installs](#what-the-installer-installs)
  - [When the installer needs the Deadline Cloud CLI](#when-the-installer-needs-the-deadline-cloud-cli)
    - [CLI requirements](#cli-requirements)
  - [Upgrading](#upgrading)
  - [Uninstalling](#uninstalling)
- [Installing from source](#installing-from-source)

## The Deadline Cloud submitter installer

Run the Deadline Cloud submitter installer as
[Install the Deadline Cloud submitter](https://docs.aws.amazon.com/deadline-cloud/latest/userguide/submitter.html#submitter-installation)
in the AWS Deadline Cloud User Guide describes. For ComfyUI:

- Quit ComfyUI first, and start it again when the installer finishes.
- Select **Deadline Cloud for ComfyUI** in the list of submitters.
- On the installer's **ComfyUI** page, choose the ComfyUI folder. See
  [Choosing the ComfyUI folder](#choosing-the-comfyui-folder).

The **Submit to Deadline Cloud** button then appears next to **Run**. If it doesn't, see
[Troubleshooting](troubleshooting.md#the-button-or-the-panel-doesnt-appear).

### Choosing the ComfyUI folder

Choose the folder whose `custom_nodes` folder ComfyUI loads extensions from.

| How you run ComfyUI | Folder to choose |
|---|---|
| Comfy Desktop | The `ComfyUI` folder inside the build's folder in `ComfyUI-Installs`, such as `~/ComfyUI-Installs/ComfyUI/ComfyUI` |
| A git clone or the Windows portable build | The `ComfyUI` folder that contains `main.py` |
| ComfyUI started with `--base-directory` | That folder |

The installer can suggest a folder, such as the one you chose when you installed before. Check
that it's the folder you run ComfyUI from.

### Installing without prompts

When you run the Deadline Cloud submitter installer without prompts, give
**Deadline Cloud for ComfyUI** its folder with `--comfyui-directory`, for example
`--comfyui-directory "$HOME/ComfyUI"`. That's its only option. It checks the folder before it
installs anything, as it does when it asks.

### What the installer installs

The installer keeps the extension, its compiled panel and license files, and the Deadline Cloud
library and its dependencies, in its installation folder. It adds a small loader, an `__init__.py`
and a `deadline_payload_path.txt` with the extension's path, in a folder in the `custom_nodes`
folder of the ComfyUI folder you chose. When ComfyUI starts, the loader loads the extension and its
panel from the installation folder.

The installer doesn't change ComfyUI's Python environment, its YAML files or its application
bundle. The extension runs the Deadline Cloud library from its own `dependencies` folder with
ComfyUI's Python, in a separate process, so ComfyUI's environment doesn't need boto3 or the
`deadline` package.

Keep the installation folder in place while the extension is installed: if you move or delete it,
ComfyUI can't load the extension.

### When the installer needs the Deadline Cloud CLI

The `dependencies` folder has compiled modules for Python 3.13 and 3.14 on the operating system and
CPU that the installer was built for. When ComfyUI runs another Python version, or runs on another
CPU, such as an Intel Mac, the extension can't use them. It uses the Deadline Cloud CLI instead, as
a [source installation](#installing-from-source) does, and until it finds one, the panel's error
says why the dependencies weren't used.

#### CLI requirements

The extension needs the [Deadline Cloud CLI](https://github.com/aws-deadline/deadline-cloud) 0.61.0
or later, and runs it with the CLI's own Python, so a standalone build of the CLI without a Python
of its own doesn't work. That Python needs botocore 1.43.105 or later, which the CLI itself doesn't
require; the extension stops before uploading if it's older. Keep the CLI in its own Python
environment, not ComfyUI's, so its Qt and AWS dependencies can't clash with ComfyUI's.

To set one up:

1. Create a [Python virtual environment](https://docs.python.org/3/library/venv.html) for the
   CLI, and install it there with that environment's pip:

   ```sh
   pip install "deadline[gui]>=0.61.0,<0.62" "boto3>=1.43.105"
   ```

2. Tell the extension where it is: put its `deadline` on the `PATH` of the environment that starts
   ComfyUI, or set `COMFYUI_DEADLINE_CLI` to it, or set `deadline_cli` in the extension's
   [config file](configuration.md#the-config-file).
3. Restart ComfyUI.

### Upgrading

Run a newer Deadline Cloud submitter installer with the same installation folder, and select
**Deadline Cloud for ComfyUI** again. It replaces the extension and its dependencies, keeps
`deadline_cloud_submitter.json`, and suggests the ComfyUI folder you chose before. Restart ComfyUI
afterwards.

### Uninstalling

Uninstall with the Deadline Cloud submitter installer's uninstaller, in its installation folder. It
removes the extension from the installation folder, including its `deadline_cloud_submitter.json`.
Your Deadline Cloud settings, such as your default farm and queue, are kept.

## Installing from source

You need Python 3.13 or later and Node.js 22 or later with npm. The Python that runs the setup
script can be any Python on the machine; it doesn't have to be ComfyUI's. Get this repository, then
run the setup script with the ComfyUI folder that contains `custom_nodes`:

```sh
python install_submitter.py --comfyui /path/to/ComfyUI
```

On Windows, use `py` instead of `python` if `python` isn't on the `PATH`:

```bat
py install_submitter.py --comfyui C:\path\to\ComfyUI
```

The script:

1. Builds the panel: it runs `npm ci` and `npm run build` in `frontend/`, which compile the
   panel's TypeScript into the JavaScript that ComfyUI serves.
2. Copies the extension into `ComfyUI/custom_nodes/deadline-cloud-for-comfyui`. It copies only the
   files the extension runs: its Python package, the job template, the compiled panel, the setup
   script, `__init__.py`, `LICENSE`, `NOTICE`, `README.md` and `docs/tasks.md`. Anything else in
   your checkout, such as `.npmrc`, credentials, logs or old builds, isn't copied. The script stops
   if one of those files is a symlink or a Windows junction, since a link can point anywhere. If you
   cloned the repository into `custom_nodes` yourself, it uses that copy where it is.
3. Finds the Deadline Cloud CLI. It uses the `deadline` on the `PATH` when it meets the
   [CLI requirements](#cli-requirements). Otherwise it creates a Python environment in the
   extension folder, in `.deadline-cli`, and installs `deadline[gui,console]>=0.61.0,<0.62` and
   `boto3>=1.43.105` into it.
4. Writes [`deadline_cloud_submitter.json`](configuration.md#the-config-file) in the extension
   folder, with the CLI to run.
5. Checks the CLI. If no default farm and queue are set, it prints a reminder to run
   `deadline config gui`. You can also choose them in the panel.

Then restart ComfyUI.

| Option | Description |
|---|---|
| `--comfyui PATH` | Required. The ComfyUI folder that contains `custom_nodes`. See [Choosing the ComfyUI folder](#choosing-the-comfyui-folder). |
| `--conda-channels "..."` | Optional. The [Conda Channels](configuration.md#conda-channels) to use for every job instead of the queue's. The setting is kept when you run the script again without this option. Pass `""` to go back to the default. |
| `--deadline-cli PATH` | Use this Deadline Cloud CLI, which must meet the [CLI requirements](#cli-requirements). The default is the first `deadline` on the `PATH`. |
| `--private-cli` | Install a private copy of the CLI in the extension folder, even if one is on the `PATH`. |
| `--link` | Symlink this checkout into `custom_nodes` instead of copying it, for development. |
| `--force` | Replace a `custom_nodes/deadline-cloud-for-comfyui` folder that this script didn't make, such as another folder or a git checkout of the extension. Its files, including a checkout's history and uncommitted changes, are deleted. |

Run the script again to update the extension and the CLI. An update keeps the private CLI in
`.deadline-cli` and the `deadline_cloud_submitter.json` settings. The script doesn't prompt, so it
can run from configuration management such as Ansible. To uninstall, delete the extension folder
from `custom_nodes`.
