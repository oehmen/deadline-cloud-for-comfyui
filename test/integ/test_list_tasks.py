# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Runs the items of core Create List and the images of core Load Image (from Folder) as tasks, a
task for each item a local Run runs, with the same output file names. See task_checks for how.

The folder case writes its own images into ComfyUI's input folder: solid-color PNGs, and a JPEG
with an EXIF rotation, whose worker output must have the local Run's pixels.

The folder case and the Create List case each load an image with core Load Image too, saved once,
since no list reaches it. ComfyUI's Load Image refuses a file that resolves outside its input
folder, so it checks that the worker's ComfyUI reads the job's input files from where it finds
them: the attached files when the job doesn't split a folder, and the session's folder, which each
task of a split folder adds a folder to, when it does.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from conftest import ComfyUI
from graphs import Link, Node
from image_checks import value_color, write_exif_rotated_jpeg, write_solid_png
from playwright.sync_api import Page
from task_checks import CFG, TEXT, Case, Color, check_tasks_on_the_farm, png, sampler_graph

SEEDS = [7, 42, 1234]
PROMPTS = [
    "a red sports car, studio lighting, 35mm photo",
    "a red sports car, rainy street at night, neon reflections",
]


def create_list(key: str, items: list[Node]) -> tuple[dict[str, Node], list[Link]]:
    """A Create List, keyed key, of a node for each item, wired into its inputs in order. Create
    List adds an input each time one is connected, as it does for an artist."""
    nodes = {f"{key}_{number}": item for number, item in enumerate(items)}
    links: list[Link] = [
        (f"{key}_{number}", 0, key, f"inputs.input{number}") for number in range(len(items))
    ]
    return {**nodes, key: Node("CreateList")}, links


def seeds() -> tuple[dict[str, Node], list[Link]]:
    return create_list("seeds", [Node("PrimitiveInt", {"value": seed}) for seed in SEEDS])


def prompts() -> tuple[dict[str, Node], list[Link]]:
    return create_list("prompts", [Node("PrimitiveString", {"value": text}) for text in PROMPTS])


BACKGROUND = "background.png"
BACKGROUND_COLOR = (30, 60, 160)


def background(case: Case) -> Case:
    """The case with core Load Image's image of BACKGROUND saved by a Save Image that no list
    reaches, which saves once, with ComfyUI's own name, after the case's other images. Its
    prefix is the case's, since the cases share ComfyUI's output folder."""
    prefix = f"Background-{case.id}"
    case.nodes = {
        **case.nodes,
        "background": Node("LoadImage", {"image": BACKGROUND}),
        "save_background": Node("SaveImage", {"filename_prefix": prefix}),
    }
    case.links = [*case.links, ("background", 0, "save_background", "images")]
    case.images = [*case.images, (png(prefix), BACKGROUND_COLOR)]
    case.inputs = sorted([*case.inputs, BACKGROUND])
    return case


def one_list() -> Case:
    """A Create List of seeds: a task for each item, named after the field the list connects to
    and numbered in the list's order. Core Load Image loads its image from the attached input
    files, since the job doesn't split a folder."""
    nodes, links = seeds()
    return background(
        Case(
            "create-list",
            *sampler_graph("Seeds", nodes, [*links, ("seeds", 0, "sampler", "seed")]),
            tasks=[{"seed": str(item)} for item in range(1, len(SEEDS) + 1)],
            images=[
                (png("Seeds", f"seed-{item}"), value_color(seed, CFG, TEXT))
                for item, seed in enumerate(SEEDS, start=1)
            ],
        )
    )


# Each run's seed and prompt, by item number: the 2 prompts repeat the last for the 3rd seed.
MATCHED = [(1, 1), (2, 2), (3, 2)]


def matched_lists() -> Case:
    """Lists that meet indirectly: the prompts reach the sampler through a text encoder, as CLIP
    Text Encode's conditioning reaches KSampler's positive, and meet the seeds there. ComfyUI
    matches them one to one, the shorter list repeating its last item, and so does the job. The
    panel warns that they're matched one to one."""
    seed_nodes, seed_links = seeds()
    prompt_nodes, prompt_links = prompts()
    return Case(
        "matched-lists",
        *sampler_graph(
            "Matched",
            {**seed_nodes, **prompt_nodes, "encode": Node("DeadlineTestTextEncode")},
            [
                *seed_links,
                *prompt_links,
                ("seeds", 0, "sampler", "seed"),
                ("prompts", 0, "encode", "text"),
                ("encode", 0, "sampler", "positive"),
            ],
        ),
        paired=True,
        tasks=[{"seed": str(seed), "text": str(text)} for seed, text in MATCHED],
        images=[
            (
                png("Matched", f"seed-{seed}", f"text-{text}"),
                value_color(SEEDS[seed - 1], CFG, PROMPTS[text - 1]),
            )
            for seed, text in MATCHED
        ],
    )


@pytest.mark.parametrize("case", [one_list(), matched_lists()], ids=lambda case: case.id)
def test_create_list_items_run_as_tasks_named_like_a_local_run(
    page: Page, comfy: ComfyUI, tmp_path: Path, case: Case
) -> None:
    if BACKGROUND in case.inputs:
        write_solid_png(comfy.base_directory / "input" / BACKGROUND, BACKGROUND_COLOR)
    check_tasks_on_the_farm(page, comfy, tmp_path / "worker", case)


# Solid-color product images, as in the approved mock, by file name.
PRODUCTS = {
    "bag.png": (180, 40, 40),
    "hat.png": (40, 180, 40),
    "shoe.png": (200, 200, 30),
}


def test_folder_images_run_one_task_per_image_as_a_local_run_loads_them(
    page: Page, comfy: ComfyUI, tmp_path: Path
) -> None:
    """Load Image (from Folder) runs one task per image, in the order ComfyUI loads them, each
    file named after its image. A JPEG whose EXIF orientation says to turn it, as a phone's
    portrait photo does, comes out as the local Run loaded it: Load Image (from Folder) doesn't
    apply the rotation, where core Load Image would. Core Load Image loads its image from the
    session's folder, which has a hard link to it, or a copy."""
    write_solid_png(comfy.base_directory / "input" / BACKGROUND, BACKGROUND_COLOR)
    folder = comfy.base_directory / "input" / "products"
    for name, color in PRODUCTS.items():
        write_solid_png(folder / name, color)
    write_exif_rotated_jpeg(folder / "portrait.jpg")
    colors: dict[str, Color | None] = {**PRODUCTS, "portrait.jpg": None}
    # ComfyUI loads a folder's images in the order the file system lists them, which needn't
    # be by name.
    order = [name for name in os.listdir(folder) if name in colors]
    case = background(
        Case(
            "folder",
            # As in the approved mock: Upscale Image By's image field, which names the list, here at
            # the same size, so each image's pixels are saved as they are.
            {
                "folder": Node("LoadImageDataSetFromFolder", {"folder": "products"}),
                "scale": Node("ImageScaleBy", {"upscale_method": "nearest-exact", "scale_by": 1.0}),
                "save": Node("SaveImage", {"filename_prefix": "Folder"}),
            },
            [("folder", 0, "scale", "image"), ("scale", 0, "save", "images")],
            tasks=[{"image": Path(name).stem} for name in order],
            images=[(png("Folder", f"image-{Path(name).stem}"), colors[name]) for name in order],
            inputs=[f"products/{name}" for name in sorted(colors)],
        )
    )
    check_tasks_on_the_farm(page, comfy, tmp_path / "worker", case)
