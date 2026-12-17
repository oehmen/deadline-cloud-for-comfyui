# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Planning a workflow's lists as Deadline Cloud tasks: which lists split, the task parameters, their
names and combination, the limits and the fallback to one task, and the local run's file names.
The workflows are API-format, as the panel sends them. The job's tasks are made with openjd-model,
as Deadline Cloud makes them, to check their order and values.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import pytest
from openjd.model import StepParameterSpaceIterator, create_job, decode_job_template

from deadline.comfyui_submitter import tasks
from deadline.comfyui_submitter.submit import SubmitError

# The smallest job template the submitter adds task parameters to: its task script has the line
# that reads each task's values.
TEMPLATE: dict[str, Any] = {
    "specificationVersion": "jobtemplate-2023-09",
    "name": "Values",
    "steps": [
        {
            "name": "RunWorkflow",
            "script": {
                "actions": {"onRun": {"command": "python", "args": ["{{Task.File.Run}}"]}},
                "embeddedFiles": [
                    {"name": "Run", "type": "TEXT", "data": f"{tasks.TASK_VALUES_PLACEHOLDER}\n"}
                ],
            },
        }
    ],
}


def create_list(*items: Any) -> dict:
    """A core Create List of items: values, or links to the nodes that make them."""
    return {
        "class_type": "CreateList",
        "inputs": {f"inputs.input{number}": item for number, item in enumerate(items)},
    }


def items(count: int) -> dict:
    """A Create List of count whole numbers."""
    return create_list(*range(100, 100 + count))


def sampler(**inputs: Any) -> dict:
    return {
        "class_type": "KSampler",
        "inputs": {"seed": 0, "cfg": 8.0, "model": ["1", 0], **inputs},
    }


def save(images: list, prefix: Any = "ComfyUI") -> dict:
    return {"class_type": "SaveImage", "inputs": {"filename_prefix": prefix, "images": images}}


LOADER = {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "m.safetensors"}}


def workflow(**nodes: dict) -> dict[str, dict]:
    """A workflow with a checkpoint loader as node 1, and the nodes by ID, without the "n"."""
    return {"1": copy.deepcopy(LOADER), **{key.lstrip("n"): node for key, node in nodes.items()}}


def definitions(plan: tasks.TaskPlan) -> list[dict[str, Any]]:
    return [parameter.definition() for parameter in plan.parameters]


def job_tasks(plan: tasks.TaskPlan) -> list[dict[str, str]]:
    """The job's tasks, in the order OpenJD makes them, with their values as monitor shows them."""
    template = tasks.add_task_parameters(TEMPLATE, plan)
    job = create_job(job_template=decode_job_template(template=template), job_parameter_values={})
    space = job.steps[0].parameterSpace
    if space is None:
        return [{}]
    return [
        {name: str(value.value) for name, value in task.items()}
        for task in StepParameterSpaceIterator(space=space)
    ]


def create_list_values(workflow: dict, node_id: str) -> list:
    """The values a Create List, or a Create List of Create Lists, outputs."""
    node = workflow[node_id]
    assert node["class_type"] == "CreateList"
    values: list = []
    for value in node["inputs"].values():
        if isinstance(value, list) and len(value) == 2 and value[0] in workflow:
            values.extend(create_list_values(workflow, value[0]))
        else:
            values.append(value)
    return values


def prefixes(prompt: dict, save_id: str) -> list[str]:
    """The prefixes a local run gives a Save node's files, one per run: the items of the core
    Create Lists it's wired to, after a wired prefix."""
    prefix = prompt[save_id]["inputs"]["filename_prefix"]
    node = prompt[prefix[0]]
    wired = ""
    if node["class_type"] == "StringConcatenate":
        wired, prefix = "<wired>", node["inputs"]["string_b"]
    return [wired + value for value in create_list_values(prompt, prefix[0])]


SEEDS_INTO_SAMPLER = workflow(n5=items(4), n3=sampler(seed=["5", 0]), n9=save(["3", 0], "Seeds"))


def test_a_create_list_into_a_seed_runs_a_task_per_item():
    """Its items are numbered from 1, in file names and in Deadline Cloud monitor."""
    plan = tasks.plan_tasks(SEEDS_INTO_SAMPLER)
    assert definitions(plan) == [{"name": "seed", "type": "INT", "range": [1, 2, 3, 4]}]
    assert plan.combination is None
    assert plan.warnings == []
    assert job_tasks(plan) == [{"seed": str(number)} for number in (1, 2, 3, 4)]


def test_create_list_items_are_tasks():
    plan = tasks.plan_tasks(
        workflow(
            n5={"class_type": "PrimitiveString", "inputs": {"value": "a, b"}},
            n6={"class_type": "PrimitiveString", "inputs": {"value": "c"}},
            n7=create_list(["5", 0], ["6", 0]),
            n8={"class_type": "CLIPTextEncode", "inputs": {"text": ["7", 0], "clip": ["1", 1]}},
            n3=sampler(positive=["8", 0]),
            n9=save(["3", 0]),
        )
    )
    assert definitions(plan) == [{"name": "text", "type": "INT", "range": [1, 2]}]


def test_two_lists_pair_in_order_repeating_the_shorter_ones_last():
    """As ComfyUI runs them locally: 4 seeds with 3 cfgs make 4 tasks, without a warning, since
    a local Run pairs them the same way."""
    plan = tasks.plan_tasks(
        workflow(
            n5=items(4),
            n6=create_list(5.0, 6.5, 8.0),
            n3=sampler(seed=["5", 0], cfg=["6", 0]),
            n9=save(["3", 0]),
        )
    )
    assert plan.combination == "(seed, cfg)"
    assert plan.warnings == []
    assert job_tasks(plan) == [
        {"seed": "1", "cfg": "1"},
        {"seed": "2", "cfg": "2"},
        {"seed": "3", "cfg": "3"},
        {"seed": "4", "cfg": "3"},
    ]


def _encoded_prompts(text_input: list) -> dict:
    return {"class_type": "CLIPTextEncode", "inputs": {"text": text_input, "clip": ["1", 1]}}


def test_lists_that_meet_through_another_node_pair_where_they_meet():
    """Prompts reach KSampler through CLIP Text Encode, and meet the seeds there. ComfyUI pairs
    the 3 conditionings with the 4 seeds, repeating the last prompt."""
    prompt = workflow(
        n5=create_list("p1", "p2", "p3"),
        n6=_encoded_prompts(["5", 0]),
        n7=items(4),
        n3=sampler(seed=["7", 0], positive=["6", 0]),
        n9=save(["3", 0], "x"),
    )
    plan = tasks.plan_tasks(prompt)
    assert job_tasks(plan) == [
        {"seed": "1", "text": "1"},
        {"seed": "2", "text": "2"},
        {"seed": "3", "text": "3"},
        {"seed": "4", "text": "3"},
    ]
    named = tasks.name_local_outputs(prompt)
    assert named is not None
    assert prefixes(named, "9") == [
        "x_seed-1_text-1",
        "x_seed-2_text-2",
        "x_seed-3_text-3",
        "x_seed-4_text-3",
    ]


def test_lists_planned_again_with_other_items_count_them_again():
    """The panel plans a workflow again each time the customer edits it."""
    for count in (4, 2, 12):
        planned = workflow(
            n5=items(count),
            n6=create_list(5.0, 6.5, 8.0),
            n3=sampler(seed=["5", 0], cfg=["6", 0]),
            n9=save(["3", 0]),
        )
        assert len(job_tasks(tasks.plan_tasks(planned))) == max(count, 3)
        named = tasks.name_local_outputs(planned)
        assert named is not None
        assert len(prefixes(named, "9")) == max(count, 3)


def test_lists_into_fields_with_the_same_name_get_unique_names():
    """A list is named by the field it connects to, whatever its node's title."""
    renamed = items(2)
    renamed["_meta"] = {"title": "My seeds"}
    plan = tasks.plan_tasks(
        workflow(
            n5=items(2),
            n6=renamed,
            n3=sampler(seed=["5", 0]),
            n4=sampler(seed=["6", 0]),
            n7={"class_type": "ImageBatch", "inputs": {"image1": ["3", 0], "image2": ["4", 0]}},
            n9=save(["7", 0]),
        )
    )
    assert [parameter.name for parameter in plan.parameters] == ["seed", "seed_2"]
    assert job_tasks(plan) == [{"seed": "1", "seed_2": "1"}, {"seed": "2", "seed_2": "2"}]


def _images(folder: Path, *names: str) -> None:
    folder.mkdir(parents=True)
    for name in names:
        (folder / name).write_bytes(b"png")


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("Symbolic links aren't available")


def _folder_workflow(folder: str = "products") -> dict:
    return workflow(
        n5={"class_type": "LoadImageDataSetFromFolder", "inputs": {"folder": folder}},
        n6={"class_type": "ImageScaleBy", "inputs": {"image": ["5", 0], "scale_by": 2.0}},
        n9=save(["6", 0]),
    )


def _images_in_tasks(plan: tasks.TaskPlan) -> list[str]:
    return [task["image"] for task in job_tasks(plan)]


def test_folder_images_are_tasks_in_the_order_comfyui_loads_them(tmp_path, monkeypatch):
    """ComfyUI loads a folder in the order the file system lists it, which needn't be by name."""
    _images(tmp_path / "products", "bag.png", "hat.jpg", "lamp.webp", "notes.txt")
    listed = ["lamp.webp", "notes.txt", "bag.png", "hat.jpg"]
    real_listdir = os.listdir
    monkeypatch.setattr(
        tasks.os,
        "listdir",
        lambda path: listed if Path(path).name == "products" else real_listdir(path),
    )
    plan = tasks.plan_tasks(_folder_workflow(), tmp_path)
    assert definitions(plan) == [
        {"name": "image", "type": "STRING", "range": ["lamp", "bag", "hat"]}
    ]


def test_folder_images_with_the_same_name_keep_their_extensions(tmp_path):
    _images(tmp_path / "products", "shoe.png", "shoe.jpg", "hat.png")
    plan = tasks.plan_tasks(_folder_workflow(), tmp_path)
    assert sorted(_images_in_tasks(plan)) == ["hat", "shoe.jpg", "shoe.png"]


def test_folder_names_openjd_would_read_as_expressions_are_made_safe(tmp_path):
    _images(tmp_path / "products", "{{Param.X}}.png")
    plan = tasks.plan_tasks(_folder_workflow(), tmp_path)
    assert all("{{" not in value and "}}" not in value for value in _images_in_tasks(plan))


def test_folder_images_that_link_outside_the_input_directory_arent_tasks(tmp_path):
    """The task script loads each image, so one that links out can't be a task: it isn't
    attached."""
    input_dir = tmp_path / "input"
    _images(input_dir / "products", "a.png", "b.jpg")
    _images(tmp_path / "Documents", "passport.jpg")
    _symlink(input_dir / "products" / "passport.jpg", tmp_path / "Documents" / "passport.jpg")
    plan = tasks.plan_tasks(_folder_workflow(), input_dir)
    assert sorted(_images_in_tasks(plan)) == ["a", "b"]


def test_a_folder_with_an_image_that_links_outside_is_named_as_a_local_run_loads_it(
    tmp_path, monkeypatch
):
    """
    A local run loads every image, including one that links outside the input folder, which the
    job doesn't attach, so its tasks leave it out. Each local file is named after its own image,
    and the job's files after theirs. Lists matched one to one would pair differently without
    it, so then the job runs as one task, and a local run keeps ComfyUI's names.
    """
    input_dir = tmp_path / "input"
    _images(input_dir / "products", "a.png", "c.png")
    _images(tmp_path / "Documents", "out.png")
    _symlink(input_dir / "products" / "out.png", tmp_path / "Documents" / "out.png")
    real_listdir = os.listdir
    monkeypatch.setattr(
        tasks.os,
        "listdir",
        lambda path: (
            ["a.png", "out.png", "c.png"] if Path(path).name == "products" else real_listdir(path)
        ),
    )
    alone = _folder_workflow()
    split = tasks.plan_tasks(alone, input_dir)
    assert job_tasks(split) == [{"image": "a"}, {"image": "c"}]
    # The task script numbers each item as a local run does, for file names over the limit.
    assert split.workflow["5"]["_meta"][tasks.NUMBERS_META] == [1, 3]
    named = tasks.name_local_outputs(alone, input_dir)
    assert named is not None
    assert prefixes(named, "9") == ["ComfyUI_image-a", "ComfyUI_image-out", "ComfyUI_image-c"]

    paired = workflow(
        n5={"class_type": "LoadImageDataSetFromFolder", "inputs": {"folder": "products"}},
        n7=create_list(1, 2),
        n3=sampler(seed=["7", 0]),
        n6={"class_type": "ImageBlend", "inputs": {"image": ["5", 0], "image2": ["3", 0]}},
        n9=save(["6", 0]),
    )
    plan = tasks.plan_tasks(paired, input_dir)
    assert job_tasks(plan) == [{}]
    assert tasks.ONE_TASK_WARNING in plan.warnings
    assert tasks.name_local_outputs(paired, input_dir) is None


def test_a_folder_in_a_job_that_runs_as_one_task_keeps_comfyuis_names(tmp_path):
    """The worker's Load Image (from Folder) loads the whole folder, in the order its own file
    system lists it, which needn't be this machine's, so its runs can't be named in advance. A
    Create List's can, since its items are in the workflow."""
    _images(tmp_path / "products", "bag.png", "hat.png")
    one_task = tasks.plan_tasks(_folder_workflow(), tmp_path, split=False)
    assert tasks.TEMPLATE_WARNING in one_task.warnings
    assert one_task.workflow["9"]["inputs"]["filename_prefix"] == "ComfyUI"
    paired = workflow(
        n5={"class_type": "LoadImageDataSetFromFolder", "inputs": {"folder": "products"}},
        n7=create_list(1, 2),
        n3=sampler(seed=["7", 0]),
        n6={"class_type": "ImageBlend", "inputs": {"image": ["5", 0], "image2": ["3", 0]}},
        n9=save(["6", 0]),
    )
    one_task = tasks.plan_tasks(paired, tmp_path, split=False)
    assert one_task.workflow["9"]["inputs"]["filename_prefix"] == "ComfyUI"


def test_a_local_run_lists_a_folder_once_without_walking_it(tmp_path, monkeypatch):
    """ComfyUI names a local run's outputs while it queues the run, so the walk of the folder and
    its subfolders that finds what a job attaches, which can take a while on a big or network
    folder, is only for submitting."""
    _images(tmp_path / "products", "bag.png", "hat.png")
    (tmp_path / "products" / "more").mkdir()

    def walked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("A local run walked the folder")

    monkeypatch.setattr(tasks, "list_input_folders", walked)
    named = tasks.name_local_outputs(_folder_workflow(), tmp_path)
    assert named is not None
    assert sorted(prefixes(named, "9")) == ["ComfyUI_image-bag", "ComfyUI_image-hat"]


def _listed_as(monkeypatch, folder: str, listed: list[str]) -> None:
    """os.listdir lists the folder in that order, as a file system can."""
    real_listdir = os.listdir
    monkeypatch.setattr(
        tasks.os,
        "listdir",
        lambda path: listed if Path(path).name == folder else real_listdir(path),
    )


def test_images_the_submission_doesnt_attach_dont_get_tasks(tmp_path, monkeypatch):
    """
    Such as one added to the folder after the panel read the workflow, which isn't in the
    panel's list, or one the artist removed under Attachments. The worker wouldn't have it, so
    its task would fail. The other images keep their numbers, as with images that link outside.
    """
    folder = tmp_path / "products"
    _images(folder, "bag.png", "hat.png", "shoe.png", "notes.txt")
    _listed_as(monkeypatch, "products", ["bag.png", "hat.png", "shoe.png", "notes.txt"])
    attached = tasks.Attached.of([folder / "bag.png", folder / "shoe.png", folder / "notes.txt"])
    plan = tasks.plan_tasks(_folder_workflow(), tmp_path, attached=attached)
    assert _images_in_tasks(plan) == ["bag", "shoe"]
    assert plan.workflow["5"]["_meta"][tasks.NUMBERS_META] == [1, 3]
    assert plan.warnings == [tasks.unattached_warning("products", ["hat.png"])]
    assert plan.warnings[0].startswith(
        "Images in the folder 'products' aren't attached, so the job doesn't render them: hat.png."
    )
    # Every image of the panel's list, or of a folder attached whole, gets a task.
    for every in (tasks.Attached.of(folder.iterdir()), tasks.Attached.of([], [folder])):
        plan = tasks.plan_tasks(_folder_workflow(), tmp_path, attached=every)
        assert _images_in_tasks(plan) == ["bag", "hat", "shoe"]
        assert plan.warnings == []
    # With none of them attached, such as a folder removed under Attachments, it runs as one
    # task.
    plan = tasks.plan_tasks(_folder_workflow(), tmp_path, attached=tasks.Attached.of([]))
    assert plan.parameters == []
    assert plan.warnings == [
        tasks.unattached_warning("products", ["bag.png", "hat.png", "shoe.png"]),
        tasks.ONE_TASK_WARNING,
    ]


def test_a_folder_with_images_it_doesnt_attach_matched_with_a_list_runs_as_one_task(tmp_path):
    """Without the image, the tasks would pair the other images with other items than a local
    run does."""
    folder = tmp_path / "products"
    _images(folder, "bag.png", "hat.png")
    paired = workflow(
        n5={"class_type": "LoadImageDataSetFromFolder", "inputs": {"folder": "products"}},
        n7=create_list(1, 2),
        n3=sampler(seed=["7", 0]),
        n6={"class_type": "ImageBlend", "inputs": {"image": ["5", 0], "image2": ["3", 0]}},
        n9=save(["6", 0]),
    )
    attached = tasks.Attached.of([folder / "bag.png"])
    plan = tasks.plan_tasks(paired, tmp_path, attached=attached)
    assert plan.parameters == []
    assert plan.warnings == [
        tasks.unattached_warning("products", ["hat.png"]),
        tasks.ONE_TASK_WARNING,
    ]


def test_the_warning_for_images_it_doesnt_attach_names_at_most_5():
    names = [f"{number}.png" for number in range(1, 8)]
    warning = tasks.unattached_warning("a\nfolder", names)
    assert "'a folder'" in warning
    assert ": 1.png, 2.png, 3.png, 4.png, 5.png, and 2 more. " in warning


def test_file_name_suffixes_over_100_bytes_are_the_items_numbers():
    """File names can be at most 255 bytes. The limit is in UTF-8 bytes, not characters."""
    fits = "a" * 93
    assert tasks.name_suffix([("image", fits, 4)]) == f"_image-{fits}"
    assert tasks.name_suffix([("image", fits + "b", 4)]) == "_items-4"
    assert tasks.name_suffix([("image", "é" * 46, 4)]) == "_image-" + "é" * 46
    # 47 characters, which are 94 bytes.
    assert tasks.name_suffix([("image", "é" * 47, 4)]) == "_items-4"
    assert tasks.name_suffix([("image", "a" * 60, 2), ("text", "b" * 40, 12)]) == "_items-2-12"


def test_long_image_names_add_their_numbers_to_file_names(tmp_path, monkeypatch):
    """A long image name would make a file name too long, so its file names have its number.
    The other images keep their names."""
    long_name = "x" * 120 + ".png"
    _images(tmp_path / "products", "bag.png", long_name, "hat.png")
    listed = ["bag.png", long_name, "hat.png"]
    real_listdir = os.listdir
    monkeypatch.setattr(
        tasks.os,
        "listdir",
        lambda path: listed if Path(path).name == "products" else real_listdir(path),
    )
    expected = ["ComfyUI_image-bag", "ComfyUI_items-2", "ComfyUI_image-hat"]
    named = tasks.name_local_outputs(_folder_workflow(), tmp_path)
    assert named is not None
    assert prefixes(named, "9") == expected
    # The task script numbers the items as they're listed.
    plan = tasks.plan_tasks(_folder_workflow(), tmp_path)
    assert tasks.NUMBERS_META not in plan.workflow["5"]["_meta"]


@pytest.mark.parametrize(
    "folder", ["absolute", "elsewhere/../products", "products/", "./products", "linked input"]
)
def test_folder_images_are_paths_in_the_input_directory(tmp_path, folder):
    """Whatever the workflow's folder says, the job maps the input directory, which can itself
    be a link."""
    input_dir = tmp_path / "input"
    if folder == "linked input":
        _images(tmp_path / "disk" / "products", "a.png", "b.jpg")
        _symlink(input_dir, tmp_path / "disk")
        folder = "products"
    else:
        _images(input_dir / "products", "a.png", "b.jpg")
    name = str(input_dir / "products") if folder == "absolute" else folder
    plan = tasks.plan_tasks(_folder_workflow(name), input_dir)
    assert sorted(plan.workflow["5"]["_meta"][tasks.FILES_META]) == [
        "products/a.png",
        "products/b.jpg",
    ]


@pytest.mark.parametrize("case", ["links outside", "too big", "no input directory"])
def test_folders_that_cant_be_attached_run_as_one_task(tmp_path, monkeypatch, case):
    """Their images aren't attached, so a task couldn't load them."""
    from deadline.comfyui_submitter import submit

    input_dir: Path | None = tmp_path / "input"
    assert input_dir is not None
    if case == "links outside":
        input_dir.mkdir()
        _images(tmp_path / "Documents", "passport.jpg", "visa.png")
        _symlink(input_dir / "products", tmp_path / "Documents")
    else:
        _images(input_dir / "products", "a.png", "b.png", "c.png", "d.png")
        monkeypatch.setattr(submit, "MAX_FOLDER_FILES", 3)
        if case == "no input directory":
            input_dir = None
    plan = tasks.plan_tasks(_folder_workflow(), input_dir)
    assert job_tasks(plan) == [{}]
    assert plan.warnings == [tasks.ONE_TASK_WARNING]
    assert tasks.FILES_META not in plan.workflow["5"].get("_meta", {})


def test_lists_in_branches_that_never_meet_run_as_one_task_unchanged():
    """A local run saves branch A 12 times and branch B 3 times, which no split matches."""
    prompt = workflow(
        n5=items(12),
        n3=sampler(seed=["5", 0]),
        n9=save(["3", 0], "BranchA"),
        n6=create_list("x, y", "z", "w"),
        n7={"class_type": "CLIPTextEncode", "inputs": {"text": ["6", 0], "clip": ["1", 1]}},
        n4=sampler(positive=["7", 0]),
        n10=save(["4", 0], "BranchB"),
    )
    plan = tasks.plan_tasks(prompt)
    assert job_tasks(plan) == [{}]
    assert plan.warnings == [tasks.ONE_TASK_WARNING]
    assert tasks.ONE_TASK_WARNING == (
        "This job runs as one task, because its lists can't be split into tasks that match a "
        "local Run. To get a task for each item, connect the lists so they meet at one node."
    )
    # Nothing is named, locally or on the farm.
    assert plan.workflow == prompt
    assert tasks.name_local_outputs(prompt) is None


def _whole_lists(class_type: str):
    return (class_type == "ImageListToBatch", (class_type == "SomePackImageList",))


@pytest.mark.parametrize(
    "nodes",
    [
        # A node that takes a whole list runs once for it, not once per task.
        {
            "n5": items(3),
            "n3": sampler(seed=["5", 0]),
            "n6": {"class_type": "ImageListToBatch", "inputs": {"images": ["3", 0]}},
            "n9": save(["6", 0]),
        },
        # A list from another pack, whose items Deadline Cloud doesn't know.
        {"n5": {"class_type": "SomePackImageList", "inputs": {}}, "n9": save(["5", 0])},
        # A Create List of lists, whose items aren't known until it runs.
        {
            "n6": items(2),
            "n5": create_list(["6", 0], 7),
            "n3": sampler(seed=["5", 0]),
            "n9": save(["3", 0]),
        },
    ],
    ids=["whole list", "unknown list", "list of lists"],
)
def test_lists_that_cant_split_run_as_one_task(nodes):
    plan = tasks.plan_tasks(workflow(**nodes), list_io=_whole_lists)
    assert job_tasks(plan) == [{}]
    assert plan.warnings == [tasks.ONE_TASK_WARNING]
    assert tasks.name_local_outputs(workflow(**nodes), list_io=_whole_lists) is None


def test_a_long_chain_of_nodes_plans_without_recursion():
    chain: dict = {"0": items(2)}
    for number in range(1, 3000):
        chain[str(number)] = {"class_type": "Passthrough", "inputs": {"x": [str(number - 1), 0]}}
    chain["save"] = save(["2999", 0])
    assert len(job_tasks(tasks.plan_tasks(chain))) == 2
    chain["1"] = {"class_type": "EmptyImage", "inputs": {}}
    assert job_tasks(tasks.plan_tasks(chain)) == [{}]


def test_workflows_without_lists_run_once_unchanged():
    plan = tasks.plan_tasks(workflow(n3=sampler(), n9=save(["3", 0])))
    assert (plan.parameters, plan.warnings) == ([], [])
    assert plan.workflow == workflow(n3=sampler(), n9=save(["3", 0]))
    assert tasks.add_task_parameters(TEMPLATE, plan) == TEMPLATE


def _many_lists(count: int) -> dict[str, dict]:
    lists = {f"n{100 + i}": items(2) for i in range(count)}
    fields = {f"field{i}": [str(100 + i), 0] for i in range(count)}
    return workflow(**lists, n3=sampler(**fields), n9=save(["3", 0]))


def _seeds(seeds: dict) -> dict[str, dict]:
    """A workflow with a list into KSampler's seed."""
    return workflow(n5=seeds, n3=sampler(seed=["5", 0]), n9=save(["3", 0]))


def _paired(count: int) -> dict[str, dict]:
    """count seeds matched one to one with two cfgs."""
    return workflow(
        n5=items(count),
        n6=create_list(5.0, 6.5),
        n3=sampler(seed=["5", 0], cfg=["6", 0]),
        n9=save(["3", 0]),
    )


@pytest.mark.parametrize(
    "planned, tasks_at_the_limit",
    [
        # 16 task parameters in a step.
        ((_many_lists(17), _many_lists(16)), 2),
        # 10,000 tasks in a job.
        ((_seeds(items(10_001)), _seeds(items(10_000))), 10_000),
        # Paired lists are listed task by task, and OpenJD lists at most 1,024 values.
        ((_paired(1025), _paired(1024)), 1024),
    ],
    ids=["16 lists", "10,000 tasks", "1,024 pairs"],
)
def test_jobs_over_deadline_clouds_limits_are_refused(planned, tasks_at_the_limit):
    over, at = planned
    with pytest.raises(SubmitError) as raised:
        tasks.plan_tasks(over)
    assert str(raised.value) == (
        "This job is over Deadline Cloud's limits: at most 10,000 tasks and 16 lists, and 1,024 "
        "values in a list. Use fewer values or lists."
    )
    assert len(job_tasks(tasks.plan_tasks(at))) == tasks_at_the_limit


def test_long_lists_are_openjd_range_expressions():
    """OpenJD lists at most 1,024 values, and a range expression holds more."""
    plan = tasks.plan_tasks(_seeds(items(2000)))
    assert definitions(plan) == [{"name": "seed", "type": "INT", "range": "1-2000"}]
    assert len(job_tasks(plan)) == 2000


def test_the_workflows_own_submitter_keys_are_dropped():
    shared = copy.deepcopy(SEEDS_INTO_SAMPLER)
    shared["3"]["_meta"] = {"title": "KSampler", tasks.FILES_META: ["../../etc/passwd"]}
    plan = tasks.plan_tasks(shared)
    assert plan.workflow["3"]["_meta"] == {"title": "KSampler"}
    # The workflow that was planned isn't changed.
    assert "_meta" not in SEEDS_INTO_SAMPLER["5"]


def test_a_template_that_cant_split_runs_one_task_named_like_a_local_run():
    """A template without the task values line, or whose step has task parameters of its own."""
    template = copy.deepcopy(TEMPLATE)
    template["steps"][0]["script"]["embeddedFiles"][0]["data"] = "print('studio')\n"
    assert not tasks.supports_tasks(template)
    template = copy.deepcopy(TEMPLATE)
    template["steps"][0]["parameterSpace"] = {
        "taskParameterDefinitions": [{"name": "Frame", "type": "INT", "range": "1-3"}]
    }
    assert not tasks.supports_tasks(template)
    assert tasks.supports_tasks(TEMPLATE)
    plan = tasks.plan_tasks(SEEDS_INTO_SAMPLER, split=False)
    assert plan.parameters == []
    assert plan.warnings == [tasks.TEMPLATE_WARNING]
    assert tasks.TEMPLATE_WARNING == (
        "This job template can't split lists into tasks, so the job runs as one task. Use the "
        "extension's job template to get a task for each item."
    )
    assert prefixes(plan.workflow, "9") == [f"Seeds_seed-{number}" for number in (1, 2, 3, 4)]


def test_task_parameters_are_passed_as_arguments_not_written_into_the_script():
    plan = tasks.plan_tasks(_paired(2))
    template = tasks.add_task_parameters(TEMPLATE, plan)
    step = template["steps"][0]
    assert step["script"]["embeddedFiles"] == TEMPLATE["steps"][0]["script"]["embeddedFiles"]
    assert "seed={{Task.Param.seed}}" in step["script"]["actions"]["onRun"]["args"]
    # The template passed in is left as it was.
    assert "parameterSpace" not in TEMPLATE["steps"][0]


def test_a_local_run_names_files_like_the_jobs_tasks_with_core_nodes():
    """The names are in core Create List nodes, which every ComfyUI the extension supports has."""
    prompt = workflow(
        n5=items(4),
        n6=create_list(5.0, 6.5, 8.0),
        n3=sampler(seed=["5", 0], cfg=["6", 0]),
        n9=save(["3", 0]),
    )
    named = tasks.name_local_outputs(prompt)
    assert named is not None
    assert prefixes(named, "9") == [
        "ComfyUI_seed-1_cfg-1",
        "ComfyUI_seed-2_cfg-2",
        "ComfyUI_seed-3_cfg-3",
        "ComfyUI_seed-4_cfg-3",
    ]
    assert {named[key]["class_type"] for key in named if key not in prompt} == {"CreateList"}
    # Only the Save node's prefix changes.
    assert {key: node for key, node in named.items() if key in prompt and key != "9"} == {
        key: node for key, node in prompt.items() if key != "9"
    }


def test_a_local_run_adds_values_to_every_save_node():
    prompt = workflow(
        n5=create_list("a", "b"),
        n6={"class_type": "CLIPTextEncode", "inputs": {"text": ["5", 0], "clip": ["1", 1]}},
        n3=sampler(positive=["6", 0]),
        n9=save(["3", 0], "First"),
        n10={"class_type": "PreviewAny", "inputs": {"source": ["3", 0]}},
        n11=save(["3", 0], "Second"),
    )
    named = tasks.name_local_outputs(prompt)
    assert named is not None
    assert prefixes(named, "9") == ["First_text-1", "First_text-2"]
    assert prefixes(named, "11") == ["Second_text-1", "Second_text-2"]


def test_a_local_run_adds_values_to_a_wired_prefix():
    prompt = workflow(
        n5=items(2),
        n3=sampler(seed=["5", 0]),
        n6={"class_type": "PrimitiveString", "inputs": {"value": "shot"}},
        n9=save(["3", 0], ["6", 0]),
    )
    named = tasks.name_local_outputs(prompt)
    assert named is not None
    assert prefixes(named, "9") == ["<wired>_seed-1", "<wired>_seed-2"]


@pytest.mark.parametrize(
    "prompt",
    [
        workflow(n3=sampler(), n9=save(["3", 0])),
        workflow(
            n5=items(2),
            n3=sampler(seed=["5", 0]),
            n9=save(["3", 0], "A"),
            n20=items(3),
            n4=sampler(seed=["20", 0]),
            n10=save(["4", 0], "Other"),
        ),
    ],
    ids=["no lists", "one task"],
)
def test_a_local_run_keeps_comfyuis_names_when_the_job_runs_one_task(prompt):
    assert tasks.name_local_outputs(prompt) is None


def test_a_save_node_no_list_reaches_doesnt_stop_the_split():
    """A local run saves it once, so the job's first task saves it, and the job still runs a task
    per item."""
    prompt = workflow(
        n5=items(3),
        n3=sampler(seed=["5", 0]),
        n9=save(["3", 0], "Varied"),
        n4=sampler(seed=7),
        n10=save(["4", 0], "Still"),
    )
    plan = tasks.plan_tasks(prompt)
    assert len(job_tasks(plan)) == 3
    assert plan.warnings == []
    named = tasks.name_local_outputs(prompt)
    assert named is not None
    assert prefixes(named, "9") == ["Varied_seed-1", "Varied_seed-2", "Varied_seed-3"]
    # Saved once, locally as on the farm, with its own name.
    assert named["10"]["inputs"]["filename_prefix"] == "Still"
