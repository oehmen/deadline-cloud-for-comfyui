# Run lists as tasks

Two core ComfyUI nodes output lists: **Create List**, with the items wired into it, and
**Load Image (from Folder)**, with the images in a folder. When you click **Run**, ComfyUI runs the
workflow for every item, as it does with any list. When you submit to Deadline Cloud, each item
runs as its own task in the job's `RunWorkflow` step.

The farm renders what a local **Run** renders, split into tasks, with the same output file names.
If you already have workflows with these nodes, their jobs now have a task for each item, and
their output file names have the item in them, locally too. See
[Output file names](#output-file-names).

- [Before you start](#before-you-start)
- [Render a list of prompts as tasks](#render-a-list-of-prompts-as-tasks)
- [Render each image in a folder as a task](#render-each-image-in-a-folder-as-a-task)
- [What tasks mean for a job](#what-tasks-mean-for-a-job)
- [How lists combine](#how-lists-combine)
- [Create List and Load Image (from Folder)](#create-list-and-load-image-from-folder)
- [Run locally first](#run-locally-first)
- [Output file names](#output-file-names)
- [Submit and follow the tasks](#submit-and-follow-the-tasks)
- [Limits](#limits)
- [When the job runs as one task](#when-the-job-runs-as-one-task)
- [Troubleshooting](#troubleshooting)

## Before you start

- Lists run as tasks with the extension's job template, which every submission uses unless your
  studio set up a [custom job template](configuration.md#custom-job-templates). There's nothing
  to turn on, in the panel or on the queue.
- Create List and Load Image (from Folder) are core nodes of ComfyUI 0.45 and later, the versions
  the extension supports. The workers need them too: the `comfy` conda package has them, and
  [other workers](job-reference.md#workers) need ComfyUI 0.45 or later.
- Each task renders the whole workflow, so a job with more items uses more worker time. See
  [What tasks mean for a job](#what-tasks-mean-for-a-job).

## Render a list of prompts as tasks

This renders three prompts as three tasks, starting from a text-to-image workflow, such as
ComfyUI's default workflow.

1. Add a **Text (Multiline)** node for each prompt: double-click an empty part of the canvas,
   search for `Text (Multiline)`, and type the prompt in it.
2. Add a **Create List** node, and connect each Text node's output to it. Create List adds an
   input each time you connect one, and lists the items in the order of its inputs.
3. Connect Create List's **list** output to the **text** of the CLIP Text Encode that makes the
   positive prompt.

   <img src="images/tasks-create-list.png" alt="Three Text (Multiline) nodes, each with a prompt about a red fox, connected to the inputs of a Create List, whose list output is connected to the positive CLIP Text Encode, next to a KSampler with control after generate set to fixed.">
4. Set the KSampler's **control after generate** to **fixed**, so the job renders with the seed
   that your local **Run** used. With **randomize**, ComfyUI picks a new seed after each **Run**.
5. Click **Run**. ComfyUI renders the three prompts and saves `ComfyUI_text-1_00001_.png`,
   `ComfyUI_text-2_00001_.png` and `ComfyUI_text-3_00001_.png`.
6. Click **Submit to Deadline Cloud** next to **Run**, and click **Submit**, as for any job.
7. In [Deadline Cloud monitor][monitor], open the job. Its `RunWorkflow` step has three tasks,
   `text=1`, `text=2` and `text=3`, which run in parallel when the queue has the workers.
8. When the job finishes, [download its outputs][download]. They have the same file names as the
   local **Run**'s.

To render one prompt with several seeds instead, connect **Int** nodes to a Create List, and the
list to the KSampler's **seed**. The tasks are then `seed=1`, `seed=2` and so on, and the files
`ComfyUI_seed-1_00001_.png` and so on.

[monitor]: https://docs.aws.amazon.com/deadline-cloud/latest/userguide/working-with-deadline-monitor.html
[download]: https://docs.aws.amazon.com/deadline-cloud/latest/userguide/download-finished-output.html

## Render each image in a folder as a task

This upscales every image in a folder, with a task for each image.

1. Put the images in a folder in ComfyUI's input directory, such as `input/products`. Load Image
   (from Folder) loads PNG, JPEG and WebP images. If ComfyUI is already open, reload the page so
   the new folder appears in the node's list.
2. Add a **Load Image (from Folder)** node, and choose `products` in its **folder**.
3. Connect its output to an **Upscale Image By** node's **image**, and that node's output to a
   **Save Image** node's **images**.
4. Click **Run**. ComfyUI saves a file for each image, named after it, such as
   `ComfyUI_image-shoe_00001_.png` for `shoe.png`.
5. Submit the workflow. The submitter attaches the folder's images to the job, and the
   `RunWorkflow` step has a task for each image, such as `image=shoe`.

The job attaches the images that were in the folder when the panel read the workflow. If you add
images to the folder after that, click **Read the workflow again**, the arrows at the top of the
**Deadline Cloud** panel, before you submit. Otherwise the job doesn't render them, and says so
when you submit.

The job only reads your input folder, even when it's on shared storage. Other input files that
the workflow loads, such as a **Load Image** node's image, are attached and load as usual, in every
task.

## What tasks mean for a job

Each task runs the whole workflow once, with its own items. A job with 12 tasks renders 12 times,
so it uses about 12 times the worker time of one render, whether the tasks run one after another
on one worker or side by side on 12. More workers finish the job sooner; they don't make it
cheaper. To keep the cost of a large job down, try a few items first.

Tasks run in parallel on as many workers as the queue's fleets provide. To limit how many workers
the job uses at once, set **Maximum worker count** under **Job Properties** in the panel. Each
worker starts ComfyUI once and runs task after task with it, so a worker's first task, which also
loads the models, takes longer than the rest.

Each task fails and retries on its own. **Maximum retries per task** applies to each task, and
**Maximum failed tasks count** to the job. When a task fails, you can requeue just that task in
Deadline Cloud monitor, without rendering the other items again.

## How lists combine

When two or more lists meet, ComfyUI matches them one to one: first with first, second with
second. They can meet at one node, such as seeds on KSampler's **seed** and cfg values on its
**cfg**, or through nodes in between, such as prompts that reach KSampler's **positive** through
CLIP Text Encode. When one list is shorter, it repeats its last item. The job does the same, so it
renders what a local **Run** renders.

For example, a Create List of 4 seeds on KSampler's **seed**, and a Create List of 3 prompts that
reaches its **positive** through CLIP Text Encode, give 4 tasks, not 12:

| Task | seed | text | Output file |
|---|---|---|---|
| 1 | Item 1 | Item 1 | `ComfyUI_seed-1_text-1_00001_.png` |
| 2 | Item 2 | Item 2 | `ComfyUI_seed-2_text-2_00001_.png` |
| 3 | Item 3 | Item 3 | `ComfyUI_seed-3_text-3_00001_.png` |
| 4 | Item 4 | Item 3, the last prompt again | `ComfyUI_seed-4_text-3_00001_.png` |

## Create List and Load Image (from Folder)

- **Create List**: each item wired into it is one task. Its file names and Deadline Cloud monitor
  show the item's number, from 1, not its value. Three prompts in a Create List on CLIP Text
  Encode's **text** give `ComfyUI_text-1_00001_.png`, `ComfyUI_text-2_00001_.png` and
  `ComfyUI_text-3_00001_.png`.
- **Load Image (from Folder)**: each image in the chosen folder of ComfyUI's input directory is one
  task. The submitter attaches the folder's images to the job, and each task loads only its own
  image.

For example, with 5 images in `input/products`, Load Image (from Folder) into Upscale Image By and
Save Image gives 5 tasks. Each output is named after its image's file name, without the extension:

| Task | image | Output file |
|---|---|---|
| 1 | `bag.png` | `ComfyUI_image-bag_00001_.png` |
| 2 | `hat.png` | `ComfyUI_image-hat_00001_.png` |
| 3 | `lamp.png` | `ComfyUI_image-lamp_00001_.png` |
| 4 | `shoe.png` | `ComfyUI_image-shoe_00001_.png` |
| 5 | `watch.png` | `ComfyUI_image-watch_00001_.png` |

The tasks follow the order ComfyUI loads the images in, which is the order the file system lists
them. ComfyUI doesn't sort them, so it isn't always alphabetical; the file names stay the same
either way. When two images have the same name with different extensions, such as `shoe.png` and
`shoe.jpg`, both keep their extensions in the name.

Each task's Load Image (from Folder) loads a folder that holds only the task's image, so the worker
loads it as a local **Run** does. The worker makes that folder in its own session folder, not in
your input folder: the job only reads the input folder, even when it's on shared storage.

An image in the folder that links to a file outside ComfyUI's input folder isn't attached to the
job, and the panel warns about it. A local **Run** still renders it and names it like the others,
and the job renders the rest. For a folder `mixed` with `a.png`, `c.png` and `out.png`, a link
outside, and a Save Image whose **filename_prefix** is `mixed`, a local **Run** saves
`mixed_image-a_00001_.png`, `mixed_image-c_00001_.png` and `mixed_image-out_00001_.png`, and the
job runs 2 tasks, for `a` and `c`. When such a folder is matched one to one with another list, the
job [runs as one task](#when-the-job-runs-as-one-task) instead.

## Run locally first

Click **Run** to render every item on this machine before you submit. It's one queued run that
saves an image for each item.

A local **Run** names its files the same way the farm does, so you can compare a local render with
the job's outputs by file name. The job renders the workflow as it is when you submit, so set
**control after generate** to **fixed** on each seed you want to compare: with **randomize**,
ComfyUI picks a new seed after each **Run**. When you click **Run**, the extension adds each run's items to
every Save node's **filename_prefix**, as a task does. It changes only the queued run, not your
workflow. Workflows that you made before get these names too: a folder's images get names such
as `ComfyUI_image-shoe_00001_.png`, where they used to be numbered `ComfyUI_00001_.png`,
`ComfyUI_00002_.png` and so on.

A workflow whose lists [can't be split into tasks](#when-the-job-runs-as-one-task) keeps ComfyUI's
own names, locally and on the farm, and so does a local **Run** of more than 10,000 items.

The extension names the outputs of every run queued to this ComfyUI whose lists split into tasks,
including runs that other tools queue through ComfyUI's API.

## Output file names

Each task adds its items to the **filename_prefix** of every Save node that a list reaches, such
as Save Image or Save Video, so tasks never overwrite each other's outputs. Each item is `_`, the
list's name, `-` and the item:

| List | Added to the prefix | Example |
|---|---|---|
| Create List | The item's number, from 1 | `ComfyUI_text-2_00001_.png` |
| Load Image (from Folder) | The image's file name, without its extension | `ComfyUI_image-shoe_00001_.png` |

A list's name is the field it connects to, such as KSampler's `seed`, CLIP Text Encode's `text` or
Upscale Image By's `image`. A Load Image (from Folder) connected straight to Save Image's
**images** gives `ComfyUI_images-shoe_00001_.png`. Renaming a node doesn't change the name. A list
that connects to more than one field takes the name of the first, in the workflow's order. When two
lists connect to fields with the same name, such as the seeds of two KSamplers, the second is
`seed_2`, the third `seed_3`, and so on. Deadline Cloud monitor shows the same names.

With more than one list, the items are in the order of the inputs where the lists meet: the fields
of the node they meet at, such as KSampler's **seed** before its **cfg**. A node's fields, such as
**seed**, come before the inputs that only take a connection, such as **positive**. So seeds on
KSampler's **seed** and prompts that reach its **positive** through CLIP Text Encode give
`ComfyUI_seed-1_text-1_00001_.png`.

The `_00001_` counter is ComfyUI's own, counted for each prefix, so each item's first image ends in
`_00001_`.

A file name can be at most 255 bytes. When a task's items would add more than 100 bytes to it,
such as a long image name, or one in a script whose letters take more than one byte each, the task
adds the items' numbers instead, from 1, in the same order: the second image of a folder gives
`ComfyUI_items-2_00001_.png`. A local **Run** names that run's files the same way, and the task's
log says which lists the numbers are for, such as `Output files end in _items-2, for image.`

A Save node that none of the lists reach, such as a Save Image for an image that every item
shares, saves once, as it does in a local **Run**. The job's first task saves it, with ComfyUI's
own name, such as `ComfyUI_00001_.png`, and the other tasks skip it.

## Submit and follow the tasks

Submit as usual, with **Submit to Deadline Cloud** next to **Run** or from the **Deadline Cloud**
panel. The panel has nothing to set for the lists, and the popover shows the job's name and ID, as
for any job.

In Deadline Cloud monitor, the job's `RunWorkflow` step lists one task for each item, such as 5
tasks for the folder example. While a task runs, its status message says which items it renders,
such as `Running the workflow with image=shoe`. Each task's parameters have the same names and
values as its file names:

| List | Task parameters in Deadline Cloud monitor |
|---|---|
| Create List | `text=2`, the item's number |
| Load Image (from Folder) | `image=shoe`, the image's file name without its extension |

For a folder of more than 1,024 images, Deadline Cloud monitor shows each image's number, from 1,
and the file names still have the image's name.

Download the outputs with Deadline Cloud monitor or `deadline job download-output`, as for any
job.

## Limits

A job can have up to:

- **10,000 tasks.**
- **16 lists.** Deadline Cloud allows 16 task parameters in a step, and each list is one.
- **1,024 values in a list**, unless they're an even range of whole numbers. Create List and
  Load Image (from Folder) number their items in a range, so a list on its own can have more.
  Lists matched one to one can make up to 1,024 tasks, unless each list's items in those tasks are
  an even range too. A shorter list repeats its last item, so it isn't: a folder of 2,000 images
  matched with a Create List of 3 prompts is over the limit.

Over a limit, the panel shows this under **Job name**, the quick submit popover shows it too, and
**Submit** stays off:

```text
This job is over Deadline Cloud's limits: at most 10,000 tasks and 16 lists, and 1,024 values in a list. Use fewer values or lists.
```

<img src="images/tasks-over-the-limits.png" width="620" alt="The quick submit popover for a folder of 2,000 images matched with a Create List of 3 scale values, showing that the job is over Deadline Cloud's limits, with Submit turned off.">

Use fewer items, or split the work into more than one job. A local **Run** still renders every
item, and adds the items to the file names, up to 10,000 items.

## When the job runs as one task

A workflow runs as one task, with every item in it, when its lists can't be split into tasks that
render exactly what a local **Run** does. That happens when:

- the lists are in branches of the workflow that never meet, and the branches' Save nodes save a
  different number of times
- a node takes the whole list at once, such as one that makes a batch or a video from a list of
  images
- another node outputs a list, such as a custom node's, or a Create List of lists
- the folder of a Load Image (from Folder) can't be attached: it isn't in ComfyUI's input
  directory, it's a link that leads outside it, it has no images the job can attach, or it has
  more than 10,000 files
- a Load Image (from Folder) folder with images that the job doesn't attach, such as images that
  link outside the input folder, is matched one to one with another list. Without those images,
  the job's tasks would pair the other images with different items than a local **Run** does.

The panel then shows this warning under **Job name**, and the quick submit popover counts it:

```text
This job runs as one task, because its lists can't be split into tasks that match a local Run. To get a task for each item, connect the lists so they meet at one node.
```

<img src="images/tasks-one-task-warning.png" width="438" alt="The Deadline Cloud panel with the job name ComfyUI - fox prompts and, under it, the warning that the job runs as one task.">

In this one task, ComfyUI on the worker renders every item, as a local **Run** does. No items are
added to file names, locally or on the farm, so the outputs have ComfyUI's own names, such as
`ComfyUI_00001_.png` to `ComfyUI_00012_.png`.

A [custom job template](configuration.md#custom-job-templates) whose task script doesn't have the
`TASK_VALUES = {}` line, or whose step already has task parameters, can't split lists. The job
runs the lists whole, in one task, with this warning:

```text
This job template can't split lists into tasks, so the job runs as one task. Use the extension's job template to get a task for each item.
```

That task still names each output as a local **Run** does, such as `ComfyUI_text-1_00001_.png`,
unless a list is a Load Image (from Folder): the worker loads the folder in the order its own file
system lists it, which needn't be your machine's, so those outputs keep ComfyUI's own names. See
[Troubleshooting](#troubleshooting).

## Troubleshooting

Messages in the panel show under **Job name**. The quick submit popover shows a message that stops
**Submit** as its note, and counts warnings, as in
`This job has 1 warning. See Additional settings.`

When you submit:

| Message | Causes and what to do |
|---|---|
| `This job runs as one task, because its lists can't be split into tasks that match a local Run. …` | A warning: see [When the job runs as one task](#when-the-job-runs-as-one-task) for the causes. Connect the lists so they meet at one node. |
| `This job template can't split lists into tasks, so the job runs as one task. …` | A warning: the [custom job template](configuration.md#custom-job-templates) can't split lists. Base it on the extension's `comfy_cli_job_template.yaml`, or submit with the extension's template. |
| `This job is over Deadline Cloud's limits: at most 10,000 tasks and 16 lists, and 1,024 values in a list. …` | **Submit** stays off. The job has more than 10,000 tasks or 16 lists, or lists matched one to one make more than 1,024 tasks. See [Limits](#limits). |
| `Entries in the folder 'products' that link outside ComfyUI's input folder aren't attached: shoe.png.` | Those images are links to files outside the input directory. A local **Run** still renders them, but the job runs only the folder's other images, or runs as one task when the folder is matched one to one with another list. To render them on the farm, copy the images into the folder. |
| `Images in the folder 'products' aren't attached, so the job doesn't render them: shoe.png. …` | A warning after you submit. Those images weren't in the job's attachments: they were added to the folder after the panel read the workflow, or you removed them under **Attachments**. The job renders the folder's other images, or runs as one task when the folder is matched one to one with another list. To render them, click **Read the workflow again** at the top of the panel, check **Attachments**, and submit again. |

In a task's log:

| Message | Causes and what to do |
|---|---|
| `This task's values don't match its workflow. Submit the workflow again from ComfyUI's Deadline Cloud panel.` | The job bundle was edited, or the workflow was submitted some other way, without the submitter preparing it. Submit it from ComfyUI, with **Submit to Deadline Cloud** or the **Deadline Cloud** panel. |
| `This task's image isn't in the job's input files: products/shoe.png` | The worker didn't get the task's image with the job's input files. Check that the image is under **Advanced settings > Attachments**, and submit again. |
| `A Save node's file name prefix is wired from another node, which needs ComfyUI 0.3.35 or later on the worker …` | The worker's ComfyUI can't add the task's items to a prefix that another node makes. Update ComfyUI on the workers, or type the prefix on the Save node. |
