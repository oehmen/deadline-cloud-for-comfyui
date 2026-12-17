# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""Synthetic CPU-only nodes for exercising model attachments and ComfyUI execution.

The checkpoint is a generated JSON sentinel, not trained weights. Only this test
loader understands it; the sampler emits its RGB color without neural inference.
The value sampler has the fields that workflows vary, named like KSampler's seed and
cfg and CLIP Text Encode's text, and emits a color derived from them and the model,
so every image shows which values made it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import folder_paths

# The width and height of every image the test nodes emit.
SIZE = 64


def value_color(
    model: tuple[int, int, int], seed: int, cfg: float, text: str
) -> tuple[int, int, int]:
    """The RGB color of the value sampler's image: the first bytes of a SHA-256 of its inputs.

    The integration tests compute the same color on their own to check each image. Numbers are
    normalized, so a cfg of 5 and of 5.0 render alike, as they do in KSampler.
    """
    key = json.dumps([list(model), int(seed), float(cfg), str(text)], ensure_ascii=False)
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return digest[0], digest[1], digest[2]


def _solid_image(color: tuple[int, int, int]) -> Any:
    # Imported only when ComfyUI executes a node; unit tests can check the
    # sentinel loader without installing PyTorch in the submitter environment.
    import torch

    rgb = torch.tensor(color, dtype=torch.float32, device="cpu") / 255.0
    return rgb.reshape(1, 1, 1, 3).expand(1, SIZE, SIZE, 3).clone()


class DeadlineTestModelLoader:
    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {"required": {"ckpt_name": (folder_paths.get_filename_list("checkpoints"),)}}

    RETURN_TYPES = ("DEADLINE_TEST_MODEL",)
    FUNCTION = "load"
    CATEGORY = "Deadline Cloud tests"

    def load(self, ckpt_name: str) -> tuple[tuple[int, int, int]]:
        path = folder_paths.get_full_path_or_raise("checkpoints", ckpt_name)
        with open(path, encoding="utf-8") as model_file:
            color = json.load(model_file)
        if (
            not isinstance(color, list)
            or len(color) != 3
            or any(type(channel) is not int or not 0 <= channel <= 255 for channel in color)
        ):
            raise ValueError("The mock checkpoint must contain three RGB byte values.")
        return ((color[0], color[1], color[2]),)


class DeadlineTestSampler:
    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {"required": {"model": ("DEADLINE_TEST_MODEL",)}}

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "sample"
    CATEGORY = "Deadline Cloud tests"

    def sample(self, model: tuple[int, int, int]) -> tuple[Any]:
        return (_solid_image(model),)


class DeadlineTestValueSampler:
    """A sampler with KSampler's seed and cfg fields, and a text field like CLIP Text Encode's."""

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {
            "required": {
                "model": ("DEADLINE_TEST_MODEL",),
                # As KSampler's seed: 64 bits, with the control that changes it after each run.
                "seed": (
                    "INT",
                    {
                        "default": 0,
                        "min": 0,
                        "max": 0xFFFFFFFFFFFFFFFF,
                        "control_after_generate": True,
                    },
                ),
                "cfg": (
                    "FLOAT",
                    {"default": 8.0, "min": 0.0, "max": 100.0, "step": 0.1, "round": 0.01},
                ),
                "text": ("STRING", {"multiline": True, "default": ""}),
            },
            # Like KSampler's positive: a prompt encoded by another node, which replaces text.
            "optional": {"positive": ("DEADLINE_TEST_CONDITIONING",)},
        }

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "sample"
    CATEGORY = "Deadline Cloud tests"

    def sample(
        self,
        model: tuple[int, int, int],
        seed: int,
        cfg: float,
        text: str,
        positive: str | None = None,
    ) -> tuple[Any]:
        prompt = text if positive is None else positive
        return (_solid_image(value_color(model, seed, cfg, prompt)),)


class DeadlineTestTextEncode:
    """Like CLIP Text Encode: a text field whose prompt reaches the sampler through a link, so a
    list of prompts meets a list of seeds at the sampler, not at the node it's wired into."""

    @classmethod
    def INPUT_TYPES(cls) -> dict[str, Any]:
        return {"required": {"text": ("STRING", {"multiline": True, "default": ""})}}

    RETURN_TYPES = ("DEADLINE_TEST_CONDITIONING",)
    FUNCTION = "encode"
    CATEGORY = "Deadline Cloud tests"

    def encode(self, text: str) -> tuple[str]:
        return (text,)


NODE_CLASS_MAPPINGS = {
    "DeadlineTestModelLoader": DeadlineTestModelLoader,
    "DeadlineTestSampler": DeadlineTestSampler,
    "DeadlineTestValueSampler": DeadlineTestValueSampler,
    "DeadlineTestTextEncode": DeadlineTestTextEncode,
}
