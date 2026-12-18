# AWS Deadline Cloud for ComfyUI

A ComfyUI extension that submits the open workflow to
[AWS Deadline Cloud](https://aws.amazon.com/deadline-cloud/). Click **Submit to Deadline Cloud**
next to **Run**, and the workflow runs on your Deadline Cloud workers, with the models, input files
and custom nodes it uses attached to the job. See
[What happens when you submit](docs/job-reference.md#what-happens-when-you-submit).

<img src="docs/images/quick-submit-full-window.png" alt="ComfyUI with the default workflow open and the Submit to Deadline Cloud popover under the action bar.">

## Requirements

### Your workstation

- **ComfyUI 0.45 or later**, from a git clone, the Windows portable build or Comfy Desktop, with
  the frontend that comes with it.
- **With the Deadline Cloud submitter installer**, Windows x64, Linux x86_64 or macOS on Apple
  silicon, and ComfyUI running on Python 3.13 or 3.14. Otherwise, see
  [When the installer needs the Deadline Cloud CLI](docs/installation.md#when-the-installer-needs-the-deadline-cloud-cli).
- **Deadline Cloud credentials**: a Deadline Cloud monitor profile or an AWS profile. To log in,
  see [Job submission settings](docs/panel.md#job-submission-settings).
- **ComfyUI on your own machine, or your own remote workstation.** The extension submits with the
  Deadline Cloud credentials of the machine that runs the ComfyUI server, so it only accepts a
  browser on that machine that reaches ComfyUI through `localhost`. See
  [Local access](docs/security.md#local-access).
- **On Linux, a desktop with `zenity`** for the file dialogs of **Add files…**,
  **Add folder…** and **Browse…**.

### Your Deadline Cloud queue

- A [conda queue environment](https://docs.aws.amazon.com/deadline-cloud/latest/userguide/create-queue-environment.html).
- A service-managed fleet with Linux workers with an NVIDIA GPU and enough system RAM. GPU quotas
  start at zero: see
  [Use a GPU accelerator](https://docs.aws.amazon.com/deadline-cloud/latest/userguide/smf-gpu.html).
  For choosing workers, see [Workers](docs/job-reference.md#workers) and
  [Host requirements](docs/job-reference.md#host-requirements).

## Install

Install the extension with the
[Deadline Cloud submitter installer](https://docs.aws.amazon.com/deadline-cloud/latest/userguide/submitter.html#submitter-installation),
selecting **Deadline Cloud for ComfyUI**, or from source, then restart ComfyUI: the
**Submit to Deadline Cloud** button appears next to **Run**. See
[Installation](docs/installation.md).

## Submit your first job

1. Open a workflow that saves its outputs with a Save node, such as **Save Image**.
2. Click **Submit to Deadline Cloud** next to **Run**.

   <img src="docs/images/toolbar-submit-button.png" width="626" alt="The Submit to Deadline Cloud button in ComfyUI's action bar, next to the Run button.">

3. If you aren't logged in, the **Deadline Cloud** panel opens instead of the popover. Click
   **Log in**, and finish logging in with Deadline Cloud monitor.

   <img src="docs/images/panel-not-logged-in.png" width="439" alt="The Deadline Cloud panel with Job Properties open and Job submission settings showing Not logged in with a Log in button, and Submit turned off.">

4. Choose the **Farm** and **Queue** under **Job submission settings**, if they aren't chosen yet.
5. If the panel opened, click **Submit to Deadline Cloud** next to **Run** again, or submit from
   the panel. In the popover, check the **Job name** and click **Submit**.

   <img src="docs/images/quick-submit-ready.png" width="626" alt="The quick submit popover with the job name ComfyUI - text-to-image and an enabled Submit button.">

6. The popover shows the upload progress, then the job's name and ID.

   <img src="docs/images/quick-submit-uploading.png" width="626" alt="The popover while submitting, showing Uploading input files at 42 percent, a progress bar and a Cancel button.">
   <img src="docs/images/quick-submit-submitted.png" width="626" alt="The popover after submitting, showing Submitted ComfyUI - text-to-image as a job ID, with a copy button.">

7. Follow the job in [Deadline Cloud monitor][monitor], and [download its outputs][download]
   when it finishes.

[monitor]: https://docs.aws.amazon.com/deadline-cloud/latest/userguide/working-with-deadline-monitor.html
[download]: https://docs.aws.amazon.com/deadline-cloud/latest/userguide/download-finished-output.html

For every part of the popover, see [The quick submit popover](docs/panel.md#the-quick-submit-popover).

## The Deadline Cloud panel

The panel in ComfyUI's sidebar has all of the job's settings. See
[The panel](docs/panel.md#the-panel).

<img src="docs/images/panel-full-window.png" alt="ComfyUI with the Deadline Cloud panel open in the sidebar beside the default workflow.">

## Run a workflow with different values

To run a workflow with different seeds, cfg values, prompts or other values, add the
**Int Values**, **Float Values** or **Text Values** node, in the **Deadline Cloud** category, and
connect it to the field to vary, such as KSampler's **seed**. Locally, **Run** renders every value.
On Deadline Cloud, each value runs as its own task, and tasks run in parallel on as many workers as
the queue's fleets provide. Workers don't need the nodes. The items of a **Create List** and the
images in a **Load Image (from Folder)** folder run as tasks the same way. To render every
combination of two or more lists, such as every seed with every cfg value, connect them through
**Combine Values**. Each task adds its values to the output file names, such as
`ComfyUI_seed-1_00001_.png`, and a local **Run** names its files the same way. If you already use
Create List or Load Image (from Folder), your jobs now have a task for each item, and your file
names have the item in them. There's nothing to set up: see
[Run lists as tasks](docs/tasks.md) for step-by-step examples.

## Limitations

- Windows workers can't run the job yet. See [Workers](docs/job-reference.md#workers).
- Lists that can't be split into tasks, such as lists in branches that never meet, run in one
  task. A workflow whose lists can't be split can't be submitted with a **Combine Values** that a
  Save node uses. See
  [When the job runs as one task](docs/tasks.md#when-the-job-runs-as-one-task).
- A value node's own fields, such as **start** or **values**, can't come from another node. See
  [Workers don't need the nodes](docs/tasks.md#workers-dont-need-the-nodes).
- The panel can't log out or switch the AWS profile it uses. Use `deadline config gui` from the
  [Deadline Cloud CLI](https://github.com/aws-deadline/deadline-cloud).
- Custom nodes are attached from your machine. See [Custom nodes](docs/attachments.md#custom-nodes).

## Security

See [Security](docs/security.md) for the supported setup and what a job shares.

## Documentation

- [Installation](docs/installation.md): the Deadline Cloud submitter installer, installing
  without prompts, upgrading, uninstalling and installing from source
- [Using the submitter](docs/panel.md): the popover and every section of the panel
- [Run lists as tasks](docs/tasks.md): the Int Values, Float Values and Text Values nodes, how
  lists run as tasks, output file names and troubleshooting
- [Attachments](docs/attachments.md): what the job attaches, and what it leaves out
- [Job reference](docs/job-reference.md): the job template, workers, parameters, timeouts, host
  requirements and the job bundle
- [Configuration](docs/configuration.md): the config file, environment variables, conda channels
  and custom job templates
- [Troubleshooting](docs/troubleshooting.md)
- [Security](docs/security.md)

## Getting help

Start with [Troubleshooting](docs/troubleshooting.md). Report bugs and request features in this
repository's [issues](https://github.com/aws-deadline/deadline-cloud-for-comfyui/issues). Report
suspected security issues privately, as described in [SECURITY.md](SECURITY.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [DEVELOPMENT.md](DEVELOPMENT.md), and our
[code of conduct](CODE_OF_CONDUCT.md).

## License

This project is licensed under the [Apache-2.0 License](LICENSE). See also [NOTICE](NOTICE).

This project integrates with [ComfyUI](https://github.com/Comfy-Org/ComfyUI), which is licensed
under the GPL-3.0. ComfyUI isn't bundled with or distributed by this project. Install ComfyUI
separately from its upstream source.
