# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Plans how a workflow's lists run as Deadline Cloud tasks. A list is the items of a core Create
List, or the images that a core Load Image (from Folder) loads. Locally, ComfyUI runs the nodes
after a list once for each item, all in one queued run, and a node that two lists meet at pairs
them in order, repeating the shorter list's last item.

The farm renders exactly what a local run renders, split into tasks: each item is a task of the
job's RunWorkflow step, and its values are added to every Save node's file name prefix, locally
too, so the names match. A workflow whose lists can't be split that way, such as lists in branches
that never meet, runs as one task, as it would locally.

It doesn't import ComfyUI. The caller says which node types take or make whole lists.
"""

from __future__ import annotations

import collections
import copy
import itertools
import math
import os
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeGuard

from .submit import (
    MAX_FOLDER_FILES,
    SubmitError,
    input_path,
    leads_inside,
    list_input_folders,
    real_path,
    without_submitter_meta,
)

CREATE_LIST = "CreateList"
FOLDER_LOADER = "LoadImageDataSetFromFolder"
# The images Load Image (from Folder) loads, by the end of their names in lowercase.
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")
SOURCE_NODES = (CREATE_LIST, FOLDER_LOADER)

# OpenJD allows 16 task parameters in a step.
MAX_TASK_PARAMETERS = 16
# The most tasks a job can run.
MAX_TASKS = 10_000
# The most values OpenJD takes in a task parameter's list. A range expression can hold more.
MAX_RANGE_LIST = 1024
# The longest name of a task parameter, which file names show too.
MAX_NAME = 32
# The most items a local run names, as many as a job's tasks. More than this run with ComfyUI's
# own names.
MAX_LOCAL_ITEMS = MAX_TASKS
# The most a task's items add to a file name, in UTF-8 bytes. File names can be at most 255 bytes,
# so items that would add more, such as long or non-ASCII image names, add their numbers instead.
MAX_SUFFIX_BYTES = 100

# What the panel says when a job can't be submitted, or runs as one task. The docs page explains
# the cases.
OVER_THE_LIMITS = (
    f"This job is over Deadline Cloud's limits: at most {MAX_TASKS:,} tasks and "
    f"{MAX_TASK_PARAMETERS} lists, and {MAX_RANGE_LIST:,} values in a list. Use fewer values or "
    "lists."
)
ONE_TASK_WARNING = (
    "This job runs as one task, because its lists can't be split into tasks that match a local "
    "Run. To get a task for each item, connect the lists so they meet at one node."
)
TEMPLATE_WARNING = (
    "This job template can't split lists into tasks, so the job runs as one task. Use the "
    "extension's job template to get a task for each item."
)


def unattached_warning(folder: str, images: Sequence[str]) -> str:
    """For the images of a folder that a submission doesn't attach, such as ones added to the
    folder after the panel read the workflow, or ones removed under Attachments."""
    names = [_one_line(image) for image in images]
    more = f", and {len(names) - 5} more" if len(names) > 5 else ""
    return (
        f"Images in the folder {_one_line(folder)!r} aren't attached, so the job doesn't render "
        f"them: {', '.join(names[:5])}{more}. To attach images added since the panel read the "
        "workflow, click Read the workflow again in the panel, then submit."
    )


def _one_line(text: str) -> str:
    return re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", text).strip()


def _path_key(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(path))


@dataclass(frozen=True)
class Attached:
    """
    The input files that a submission attaches: the panel's list from when it read the workflow,
    with the artist's changes. A folder's images that aren't in it don't get tasks, since the
    worker wouldn't have them.
    """

    files: frozenset[str]
    # Folders whose files are all attached, each ending in a separator.
    folders: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        files: Iterable[str | os.PathLike[str]],
        folders: Iterable[str | os.PathLike[str]] = (),
    ) -> Attached:
        return cls(
            frozenset(_path_key(path) for path in files),
            tuple(os.path.join(_path_key(folder), "") for folder in folders),
        )

    def __contains__(self, path: object) -> bool:
        if not isinstance(path, (str, os.PathLike)):
            return False
        key = _path_key(path)
        return key in self.files or any(key.startswith(folder) for folder in self.folders)


# The _meta keys the submitter writes for the job template's task script, which
# test_template_script.py keeps in step with it. A workflow's own deadline_* keys are dropped.
TASK_META = "deadline_task"
VALUES_META = "deadline_values"
NAMES_META = "deadline_names"
FILES_META = "deadline_files"
# Each item's number, from 1, when the job leaves some of a list's items out.
NUMBERS_META = "deadline_numbers"
# On a Save node that no list reaches: only the first task saves it, with ComfyUI's own names.
ONCE_META = "deadline_once"
# Marks the nodes the submitter adds, so a prompt it changed isn't named again.
LOCAL_META = "deadline_added"
# The line in a job template's task script that says it reads each task's values from its
# NAME=VALUE arguments. A template without it runs the workflow as one task.
TASK_VALUES_PLACEHOLDER = "TASK_VALUES = {}"
_PLACEHOLDER_LINE = re.compile(rf"^[ \t]*{re.escape(TASK_VALUES_PLACEHOLDER)}[ \t]*$", re.MULTILINE)

# An INT task parameter holds integers written as OpenJD writes them. A worker runs them as 64-bit
# signed integers, and a service could keep them as 64-bit floats, so bigger ones are STRING.
_TASK_INT = re.compile(r"0|-?[1-9][0-9]*", re.ASCII)
_MAX_TASK_INT = 2**53
# Core Create List takes up to 10 items, so a longer list is a Create List of Create Lists.
_CREATE_LIST_ITEMS = 10
_CREATE_LIST_INPUT = re.compile(r"(inputs\.)?input([0-9]{1,9})", re.ASCII)
# OpenJD reads these in a STRING value as a template expression.
_EXPRESSION = re.compile(r"\{\{|\}\}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")

# Says whether a node type takes its inputs as whole lists, and which of its outputs are lists,
# as ComfyUI's INPUT_IS_LIST and OUTPUT_IS_LIST say.
ListIO = Callable[[str], tuple[bool, Sequence[bool]]]


def _no_lists(class_type: str) -> tuple[bool, Sequence[bool]]:
    return False, ()


# ---------------------------------------------------------------------------------------------
# What runs: each node's runs, as the lists they follow


@dataclass(frozen=True)
class Leaf:
    """A list: one run for each of its items."""

    source: str


@dataclass(frozen=True)
class Zip:
    """Lists that meet at a node, paired in order: the shorter ones repeat their last item."""

    parts: tuple[Leaf, ...]


Shape = Leaf | Zip


class _NotSplit(Exception):
    """The workflow's lists can't be split into tasks that match a local run."""


@dataclass
class Source:
    """A list whose items are tasks."""

    node_id: str
    class_type: str
    # The task parameter's value for each item, as strings.
    values: list[str]
    # What file names show for each item.
    names: list[str]
    # A folder's images, as paths in the input directory.
    files: list[str] | None = None
    # The task parameter's name.
    name: str = ""
    # The items the job can run, by index, when it can't run them all: a local run also loads a
    # folder's images that link outside the input folder, which the job doesn't attach.
    attached: list[int] | None = None

    def on_the_farm(self, items: list[Any]) -> list[Any]:
        """The items, or what's said for each, that the job's tasks run."""
        return items if self.attached is None else [items[index] for index in self.attached]

    @property
    def count(self) -> int:
        return len(self.values)

    @property
    def type(self) -> str:
        """
        The task parameter's type: INT when every value is a whole number of at most 2**53 either
        way, which every part of Deadline Cloud holds exactly, else STRING, which holds any.
        """
        fits = all(
            _TASK_INT.fullmatch(value) and abs(int(value)) <= _MAX_TASK_INT for value in self.values
        )
        return "INT" if fits else "STRING"


@dataclass
class TaskParameter:
    """A task parameter of the job's RunWorkflow step."""

    name: str
    type: str
    # A list of values, or an INT range expression such as "1-2000".
    range: list[Any] | str

    def definition(self) -> dict[str, Any]:
        return {"name": self.name, "type": self.type, "range": self.range}


@dataclass
class TaskPlan:
    """How a workflow runs as tasks."""

    # The workflow to submit, marked for the task script.
    workflow: dict[str, Any]
    parameters: list[TaskParameter] = field(default_factory=list)
    # The OpenJD combination expression, when there's more than one parameter.
    combination: str | None = None
    warnings: list[str] = field(default_factory=list)


def _is_link(value: Any) -> TypeGuard[list[Any]]:
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], (str, int))
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def _identifier(text: str) -> str:
    """text as an OpenJD identifier, which file names show too: letters, digits and _."""
    name = re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_")[:MAX_NAME].rstrip("_")
    return "_" + name[: MAX_NAME - 1] if name[:1].isdigit() else name


class _Sizes:
    """How many runs each shape makes, from its lists' item counts, remembered per workflow."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self._memo: dict[Shape, int] = {}

    def __call__(self, shape: Shape) -> int:
        if isinstance(shape, Leaf):
            return self.counts[shape.source]
        if shape not in self._memo:
            self._memo[shape] = max(self(part) for part in shape.parts)
        return self._memo[shape]


def _indices(shape: Shape, run: int, out: dict[str, int], size: _Sizes) -> None:
    """Adds the item of each list that a run uses to out."""
    if isinstance(shape, Leaf):
        out[shape.source] = run
    else:
        for part in shape.parts:
            _indices(part, min(run, size(part) - 1), out, size)


def _leaves(shape: Shape) -> list[str]:
    """The lists in a shape, in order."""
    if isinstance(shape, Leaf):
        return [shape.source]
    return [part.source for part in shape.parts]


def _zip(shapes: Iterable[Shape]) -> Shape | None:
    """Lists meeting at a node. Nested pairings flatten, and the same one counts once."""
    parts: list[Leaf] = []
    for shape in shapes:
        for part in shape.parts if isinstance(shape, Zip) else (shape,):
            if part not in parts:
                parts.append(part)
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else Zip(tuple(parts))


# ---------------------------------------------------------------------------------------------
# Reading the workflow


def _folder_images(directory: Path) -> list[str]:
    """
    The images Load Image (from Folder) loads from a folder, in the order it loads them: the
    order the file system lists them in, which ComfyUI doesn't sort.
    """
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return [name for name in names if name.lower().endswith(IMAGE_EXTENSIONS)]


def _image_names(files: list[str]) -> list[str]:
    """
    What file names and Deadline Cloud monitor show for each image: its file name without its
    extension, or with it when another image has the same name. Each is unique, and OpenJD can
    hold it.
    """
    stems = [os.path.splitext(name)[0] or name for name in files]
    counts = collections.Counter(stems)
    names = [stem if counts[stem] == 1 else name for stem, name in zip(stems, files)]
    safe = [_CONTROL.sub("_", _EXPRESSION.sub("_", name))[:200] or "_" for name in names]
    seen: set[str] = set()
    unique = []
    for number, name in enumerate(safe, start=1):
        if name in seen:
            name = f"{name}-{number}"
        seen.add(name)
        unique.append(name)
    return unique


class _Analyzer:
    """Works out how many runs each node of an API workflow makes, and from which lists."""

    def __init__(
        self,
        workflow: dict[str, Any],
        input_dir: Path | None,
        list_io: ListIO | None,
        local: bool = False,
        attached: Attached | None = None,
    ):
        self.workflow = workflow
        # Whether it's for naming a local run's outputs, rather than for submitting.
        self.local = local
        # What the submission attaches, when it's for submitting with the panel's list.
        self.attached = attached
        # The images of each folder, relative to the input folder, that the submission doesn't
        # attach.
        self.unattached: dict[str, list[str]] = {}
        self.input_dir = Path(os.path.abspath(input_dir)) if input_dir else None
        self.list_io = list_io or _no_lists
        self.sources: dict[str, Source] = {}
        self.size = _Sizes()
        self.shapes: dict[str, Shape | None] = {}
        self.visiting: set[str] = set()
        self._folders: dict[Path, Any] | None = None
        # Each node's consumers, by output: (consumer, input name), in workflow order.
        self.consumers: dict[tuple[str, int], list[tuple[str, str]]] = {}
        for node_id, node in workflow.items():
            for key, value in (node.get("inputs") or {}).items():
                if _is_link(value):
                    self.consumers.setdefault((str(value[0]), value[1]), []).append(
                        (str(node_id), key)
                    )

    # Lists

    def create_list_source(self, node_id: str, node: dict[str, Any]) -> Source:
        inputs = node.get("inputs") or {}
        keys = [key for key in inputs if _CREATE_LIST_INPUT.fullmatch(str(key))]
        if not keys:
            raise _NotSplit
        for key in keys:
            value = inputs[key]
            # A Create List of lists.
            if _is_link(value) and self.output_shape(str(value[0]), value[1]) is not None:
                raise _NotSplit
        numbers = [str(number) for number in range(1, len(keys) + 1)]
        return Source(node_id, CREATE_LIST, numbers, numbers)

    def folder_source(self, node_id: str, node: dict[str, Any]) -> Source:
        """
        The folder's images, as a local run loads them, and which of them the job attaches. Raises
        _NotSplit when it attaches none.
        """
        folder = (node.get("inputs") or {}).get("folder")
        directory = input_path(self.input_dir, folder) if self.input_dir else None
        if directory is None or self.input_dir is None or not directory.is_dir():
            raise _NotSplit
        if self.local:
            images, kept = self._local_images(directory, self.input_dir)
        else:
            if self._folders is None:
                self._folders = list_input_folders(self.workflow, self.input_dir)
            # list_input_folders leaves out a folder that leads outside the input folder.
            listing = self._folders.get(directory)
            if listing is None or listing.too_big:
                raise _NotSplit
            # Images that lead outside the input folder aren't attached, which the panel warns
            # of, so the job's tasks can't load them, although a local run does. Nor are images
            # that the submission leaves out of the panel's list: ones added to the folder after
            # the panel read the workflow, or removed under Attachments.
            listed = {path.name: path for path in listing.files if path.parent == directory}
            attached = {
                name
                for name, path in listed.items()
                if self.attached is None or path in self.attached
            }
            images = _folder_images(directory)
            kept = [index for index, image in enumerate(images) if image in attached]
            left_out = [image for image in images if image in listed and image not in attached]
            if left_out:
                self.unattached[directory.relative_to(self.input_dir).as_posix()] = left_out
        if not kept:
            raise _NotSplit
        # Relative to the input directory, which the job maps, however the workflow names it.
        relative = directory.relative_to(self.input_dir).as_posix()
        files = [f"{relative}/{name}" for name in images]
        names = _image_names(images)
        # OpenJD lists at most 1,024 strings, so a bigger folder's tasks are numbered.
        numbers = [str(number) for number in range(1, len(names) + 1)]
        values = numbers if len(names) > MAX_RANGE_LIST else names
        return Source(
            node_id,
            FOLDER_LOADER,
            values,
            names,
            files=files,
            attached=None if len(kept) == len(images) else kept,
        )

    @staticmethod
    def _local_images(directory: Path, input_dir: Path) -> tuple[list[str], list[int]]:
        """
        A local run's images, and the indices of those a job would attach, which don't link
        outside the input folder, from one listing of the folder: ComfyUI names a local run's
        outputs while it queues the run, so this skips the walk of the folder and its subfolders
        that submitting makes, which can take a while on a big or network folder. Raises
        _NotSplit for a folder a job wouldn't split.
        """
        root = real_path(input_dir)
        if not leads_inside(directory, root):
            raise _NotSplit
        images = _folder_images(directory)
        if len(images) > MAX_FOLDER_FILES:
            raise _NotSplit
        linked = set()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink() or entry.is_junction():
                            linked.add(entry.name)
                    except OSError:
                        continue
        except OSError:
            raise _NotSplit from None
        kept = [
            index
            for index, image in enumerate(images)
            if image not in linked or leads_inside(directory / image, root)
        ]
        return images, kept

    # Shapes

    def output_shape(self, node_id: str, output: int) -> Shape | None:
        """The runs that one of a node's outputs makes, or None when it isn't a list."""
        node = self.workflow.get(node_id)
        if not isinstance(node, dict):
            return None
        class_type = str(node.get("class_type"))
        if class_type not in SOURCE_NODES:
            _, outputs = self.list_io(class_type)
            # A list that Deadline Cloud doesn't know the items of.
            if output < len(outputs) and outputs[output]:
                raise _NotSplit
        return self.node_shape(node_id)

    def node_shape(self, node_id: str) -> Shape | None:
        """
        The runs a node makes. The nodes before it are worked out first, from the furthest back,
        without recursion, so a long chain of nodes doesn't reach Python's recursion limit.
        """
        stack = [(node_id, False)]
        while stack:
            current, inputs_done = stack.pop()
            if current in self.shapes:
                continue
            if inputs_done:
                self.visiting.discard(current)
                self.shapes[current] = self._node_shape(current, self.workflow[current])
                continue
            # A node whose inputs are still being worked out is one this node comes before: a
            # loop.
            if current in self.visiting:
                raise _NotSplit
            self.visiting.add(current)
            stack.append((current, True))
            for value in (self.workflow[current].get("inputs") or {}).values():
                if _is_link(value):
                    upstream = str(value[0])
                    if (
                        isinstance(self.workflow.get(upstream), dict)
                        and upstream not in self.shapes
                    ):
                        if upstream in self.visiting:
                            raise _NotSplit
                        stack.append((upstream, False))
        return self.shapes[node_id]

    def _node_shape(self, node_id: str, node: dict[str, Any]) -> Shape | None:
        class_type = str(node.get("class_type"))
        inputs = node.get("inputs") or {}
        source = None
        if class_type == CREATE_LIST:
            source = self.create_list_source(node_id, node)
        elif class_type == FOLDER_LOADER:
            source = self.folder_source(node_id, node)
        if source is not None:
            self.sources[node_id] = source
            self.size.counts[node_id] = source.count
            return Leaf(node_id)
        shapes = [
            shape
            for value in inputs.values()
            if _is_link(value) and (shape := self.output_shape(str(value[0]), value[1])) is not None
        ]
        takes_lists, _ = self.list_io(class_type)
        # A node that takes a whole list at once runs once for it, not once per task.
        if takes_lists and shapes:
            raise _NotSplit
        return _zip(shapes)

    # Names

    def field_name(self, node_id: str, output: int = 0) -> str | None:
        """The input field that a node's output connects to."""
        for _, key in self.consumers.get((node_id, output), []):
            if not str(key).startswith("filename_prefix"):
                return str(key)
        return None

    def name_sources(self, order: list[str]) -> None:
        """Names each list's task parameter after the field it changes: text, then text_2."""
        taken: set[str] = set()
        fallback = {CREATE_LIST: "item", FOLDER_LOADER: "image"}
        for node_id in order:
            source = self.sources[node_id]
            name = _identifier(self.field_name(node_id) or "") or fallback[source.class_type]
            unique, number = name, 2
            while unique in taken:
                suffix = f"_{number}"
                unique, number = name[: MAX_NAME - len(suffix)] + suffix, number + 1
            taken.add(unique)
            source.name = unique


@dataclass
class _Analysis:
    analyzer: _Analyzer
    # All the runs the Save nodes make, when they can be split into tasks.
    shape: Shape | None = None
    # Whether the workflow has lists that can't be split.
    whole: bool = False
    # The lists, in task parameter order.
    order: list[str] = field(default_factory=list)
    count: int = 1
    # The Save nodes that no list reaches, which a local run saves once, and the job's first task.
    once: list[str] = field(default_factory=list)


def _saves(workflow: Mapping[str, Any]) -> list[str]:
    """The nodes that save files with a file name prefix, such as Save Image."""
    return [
        str(node_id)
        for node_id, node in workflow.items()
        if isinstance(node, dict) and "filename_prefix" in (node.get("inputs") or {})
    ]


def _analyze(
    workflow: dict[str, Any],
    input_dir: Path | None,
    list_io: ListIO | None,
    *,
    local: bool = False,
    attached: Attached | None = None,
) -> _Analysis:
    """
    Works out whether the lists that reach the Save nodes split into tasks that match a local
    run. With local, it's for naming a local run's outputs. attached is what a submission
    attaches.
    """
    analyzer = _Analyzer(workflow, input_dir, list_io, local, attached)
    analysis = _Analysis(analyzer)
    saves = _saves(workflow)
    try:
        shapes = {save: analyzer.node_shape(save) for save in saves}
        listed = [shape for shape in shapes.values() if shape is not None]
        shape = _zip(listed)
        if shape is None:
            return analysis
        count = analyzer.size(shape)
        # Every Save node a list reaches saves once in each task, unlike lists in branches that
        # never meet.
        if any(analyzer.size(save_shape) != count for save_shape in listed):
            raise _NotSplit
        order = _leaves(shape)
        # The job leaves out the runs of the images it can't attach. That keeps every other run as
        # a local run makes it only for a list on its own: lists matched one to one would pair
        # differently after a missing image.
        if isinstance(shape, Zip) and any(
            analyzer.sources[source].attached is not None for source in order
        ):
            raise _NotSplit
    except _NotSplit:
        analysis.whole = True
        return analysis
    analyzer.name_sources(order)
    analysis.shape, analysis.order, analysis.count = shape, order, count
    analysis.once = [save for save, save_shape in shapes.items() if save_shape is None]
    return analysis


def _runs(analysis: _Analysis) -> Iterator[dict[str, int]]:
    """The item of each list that each run uses, in the order a local run runs them."""
    assert analysis.shape is not None
    for run in range(analysis.count):
        items: dict[str, int] = {}
        _indices(analysis.shape, run, items, analysis.analyzer.size)
        yield items


# ---------------------------------------------------------------------------------------------
# Task parameters


def _range(values: list[str], kind: str) -> list[Any] | str:
    """
    A list's task parameter range: a list, or for more than OpenJD lists, a range expression.
    Raises SubmitError when it can't be either.
    """
    if len(values) <= MAX_RANGE_LIST:
        return [int(value) for value in values] if kind == "INT" else list(values)
    numbers = [int(value) for value in values] if kind == "INT" else []
    step = numbers[1] - numbers[0] if numbers else 0
    if step and all(b - a == step for a, b in itertools.pairwise(numbers)):
        return f"{numbers[0]}-{numbers[-1]}" + (f":{step}" if step != 1 else "")
    raise SubmitError(OVER_THE_LIMITS)


def _parameters(analysis: _Analysis) -> tuple[list[TaskParameter], str | None]:
    """
    The task parameters and their combination: a list on its own, or every task's values listed,
    which OpenJD pairs in order. Raises SubmitError over OpenJD's limits.
    """
    assert analysis.shape is not None
    sources = [analysis.analyzer.sources[node_id] for node_id in analysis.order]
    if isinstance(analysis.shape, Leaf):
        ranges = [source.on_the_farm(source.values) for source in sources]
    else:
        ranges = [[] for _ in sources]
        for items in _runs(analysis):
            for listed, source in zip(ranges, sources):
                listed.append(source.values[items[source.node_id]])
    parameters = []
    for listed, source in zip(ranges, sources):
        kind = source.type
        parameters.append(TaskParameter(source.name, kind, _range(listed, kind)))
    names = [parameter.name for parameter in parameters]
    if len(names) < 2:
        return parameters, None
    return parameters, "(" + ", ".join(names) + ")"


def name_suffix(names: Sequence[tuple[str, str, int]]) -> str:
    """
    What a task's values add to each Save node's file name prefix, such as _text-1_image-cat, from
    each list's name, what file names show for its item, and the item's number. Over
    MAX_SUFFIX_BYTES, it's the items' numbers, such as _items-1-12. The job template's task script
    makes the same.
    """
    suffix = "".join(f"_{name}-{value}" for name, value, _ in names)
    if len(suffix.encode("utf-8")) <= MAX_SUFFIX_BYTES:
        return suffix
    return "_items-" + "-".join(str(number) for _, _, number in names)


def run_names(analysis: _Analysis, *, job: bool = False) -> list[list[tuple[str, str, int]]]:
    """
    Each run's list names, what file names show for their items, and the items' numbers, from 1,
    in task parameter order: a local run's, or with job, the job's, without the runs of the
    images it can't attach.
    """
    sources = [analysis.analyzer.sources[node_id] for node_id in analysis.order]
    attached = {
        source.node_id: set(source.attached)
        for source in sources
        if job and source.attached is not None
    }
    return [
        [
            (source.name, source.names[items[source.node_id]], items[source.node_id] + 1)
            for source in sources
        ]
        for items in _runs(analysis)
        if all(items[node_id] in kept for node_id, kept in attached.items())
    ]


# ---------------------------------------------------------------------------------------------
# The workflow that's submitted


def _create_lists(items: Sequence[Any], root: str, title: str, workflow: dict[str, Any]) -> None:
    """
    Adds core Create List nodes to workflow that output items as a list, with the last one as
    root. Create List takes up to 10 items, so a longer list is a Create List of Create Lists.
    """
    number = 0

    def add(chunk: Sequence[Any], node_id: str) -> None:
        nonlocal number
        if len(chunk) <= _CREATE_LIST_ITEMS:
            parts: list[Any] = list(chunk)
        else:
            size = math.ceil(len(chunk) / _CREATE_LIST_ITEMS)
            parts = []
            for start in range(0, len(chunk), size):
                number += 1
                child = f"{root}_list{number}"
                add(chunk[start : start + size], child)
                parts.append([child, 0])
        workflow[node_id] = {
            "class_type": CREATE_LIST,
            "inputs": {f"inputs.input{i}": part for i, part in enumerate(parts)},
            # Marked so the extension doesn't name a run of it again, on a worker that has it.
            "_meta": {"title": title, LOCAL_META: True},
        }

    add(list(items), root)


def _mark(analysis: _Analysis) -> None:
    """Marks the lists that the task script splits, with each task's values."""
    workflow = analysis.analyzer.workflow
    sources = analysis.analyzer.sources
    for node_id in analysis.order:
        source = sources[node_id]
        meta = workflow[node_id].setdefault("_meta", {})
        meta.update(
            {
                TASK_META: source.name,
                VALUES_META: source.on_the_farm(source.values),
                NAMES_META: source.on_the_farm(source.names),
            }
        )
        if source.files is not None:
            meta[FILES_META] = source.on_the_farm(source.files)
        if source.attached is not None:
            meta[NUMBERS_META] = [index + 1 for index in source.attached]
    for node_id in analysis.once:
        workflow[node_id].setdefault("_meta", {})[ONCE_META] = True


def plan_tasks(
    api_workflow: dict[str, Any],
    input_dir: Path | str | None = None,
    list_io: ListIO | None = None,
    *,
    split: bool = True,
    attached: Attached | None = None,
) -> TaskPlan:
    """
    Plans the tasks of a workflow: a task for each item of its lists, as the job template's task
    script runs them, or one task when they can't be split to match a local run, or split is False
    because the job template can't. A folder's images that aren't in attached, the input files a
    submission attaches, don't get tasks. Raises SubmitError over the limits.
    """
    # The task script follows the submitter's _meta keys, so a shared workflow's own could make it
    # split a list, or load files, that the panel never showed.
    workflow = without_submitter_meta(api_workflow)
    analysis = _analyze(
        workflow, Path(input_dir) if input_dir else None, list_io, attached=attached
    )
    analyzer = analysis.analyzer
    plan = TaskPlan(workflow)
    plan.warnings.extend(
        unattached_warning(folder, images) for folder, images in analyzer.unattached.items()
    )
    if analysis.shape is None or not split:
        if analysis.whole:
            plan.warnings.append(ONE_TASK_WARNING)
        elif analysis.order:
            plan.warnings.append(TEMPLATE_WARNING)
        # The job template runs it as one task, so the workflow names each run's outputs as a
        # local run names them, unless a list is a folder's images: the worker's Load Image (from
        # Folder) loads them in the order its own file system lists them, which needn't be this
        # machine's, so its runs can't be named in advance.
        folders = any(analyzer.sources[node_id].files is not None for node_id in analysis.order)
        if analysis.order and not folders and analysis.count <= MAX_LOCAL_ITEMS:
            plan.workflow = _name_saves(analyzer.workflow, analysis, job=True) or plan.workflow
        return plan
    if len(analysis.order) > MAX_TASK_PARAMETERS or analysis.count > MAX_TASKS:
        raise SubmitError(OVER_THE_LIMITS)
    plan.parameters, plan.combination = _parameters(analysis)
    _mark(analysis)
    return plan


def _name_saves(
    workflow: dict[str, Any], analysis: _Analysis, *, job: bool
) -> dict[str, Any] | None:
    """
    workflow with each Save node's file name prefix made a list of a prefix for each run, with
    that run's values added as the job's tasks add them, in core Create List nodes: a local run's
    runs, or with job, the runs of a job that runs as one task. None when a prefix can't be a list.
    """
    if not analysis.order:
        return None
    suffixes = [name_suffix(names) for names in run_names(analysis, job=job)]
    named = copy.deepcopy(workflow)
    title = "Deadline Cloud file names"

    def add_list(values: list[str], node_id: str) -> None:
        _create_lists(values, node_id, title, named)

    saves = [save for save in _saves(analysis.analyzer.workflow) if save not in analysis.once]
    for number, save in enumerate(saves):
        inputs = named[save]["inputs"]
        prefix = inputs["filename_prefix"]
        node_id = f"deadline_names_{number}"
        if isinstance(prefix, str):
            prefixes = [prefix + suffix for suffix in suffixes]
            if not job and any(
                re.search(r"[\r\n]", text) or not text.strip(" \t") for text in prefixes
            ):
                return None
            add_list(prefixes, node_id)
            inputs["filename_prefix"] = [node_id, 0]
        elif _is_link(prefix):
            add_list(suffixes, node_id)
            joined = f"deadline_prefix_{number}"
            named[joined] = {
                "class_type": "StringConcatenate",
                "inputs": {"string_a": prefix, "string_b": [node_id, 0], "delimiter": ""},
                "_meta": {"title": title, LOCAL_META: True},
            }
            inputs["filename_prefix"] = [joined, 0]
        else:
            continue
        # So the extension, on a worker that has it, doesn't name them again.
        named[save].setdefault("_meta", {})["deadline_named"] = True
    return named


def name_local_outputs(
    prompt: dict[str, Any], input_dir: Path | str | None = None, list_io: ListIO | None = None
) -> dict[str, Any] | None:
    """
    The prompt with each Save node's file name prefix made a list of a prefix for each run, with
    that run's values added as the job's tasks add them, so a local run's outputs are named like
    the farm's. None when the prompt's lists don't split into tasks, which leaves its names as
    ComfyUI makes them. Raises SubmitError for invalid values.
    """
    analysis = _analyze(prompt, Path(input_dir) if input_dir else None, list_io, local=True)
    if analysis.shape is None or analysis.count > MAX_LOCAL_ITEMS:
        return None
    return _name_saves(prompt, analysis, job=False)


# ---------------------------------------------------------------------------------------------
# The job template


def task_values_step(job_template: Mapping[str, Any]) -> dict[str, Any] | None:
    """The step whose task script has the line that reads each task's values, if any."""
    for step in job_template.get("steps") or []:
        if not isinstance(step, dict):
            continue
        files = (step.get("script") or {}).get("embeddedFiles") or []
        if any(
            isinstance(file, dict) and _PLACEHOLDER_LINE.search(str(file.get("data", "")))
            for file in files
        ):
            return step
    return None


def _has_task_parameters(step: Mapping[str, Any]) -> bool:
    space = step.get("parameterSpace")
    return isinstance(space, dict) and bool(space.get("taskParameterDefinitions"))


def supports_tasks(job_template: Mapping[str, Any]) -> bool:
    """
    Whether the submitter can add a workflow's lists to a job template as task parameters: its
    task script has the line that reads each task's values, and that step has no task parameters
    of its own, which the lists would have to fit around.
    """
    step = task_values_step(job_template)
    return step is not None and not _has_task_parameters(step)


def add_task_parameters(job_template: dict[str, Any], plan: TaskPlan) -> dict[str, Any]:
    """
    A copy of a job template with the plan's task parameters in the step whose task script reads
    them. The task script gets each task's values as NAME=VALUE arguments, so no value is written
    into its code. A studio template's other steps are left as they are.
    """
    template = copy.deepcopy(job_template)
    step = task_values_step(template)
    if step is None or not plan.parameters:
        return template
    on_run = step.setdefault("script", {}).setdefault("actions", {}).setdefault("onRun", {})
    on_run.setdefault("args", []).extend(
        f"{parameter.name}={{{{Task.Param.{parameter.name}}}}}" for parameter in plan.parameters
    )
    space: dict[str, Any] = {
        "taskParameterDefinitions": [parameter.definition() for parameter in plan.parameters]
    }
    if plan.combination:
        space["combination"] = plan.combination
    step["parameterSpace"] = space
    return template
