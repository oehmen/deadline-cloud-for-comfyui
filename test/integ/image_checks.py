# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""Compare candidate PNGs with the checked-in, specification-derived synthetic golden, and with
the solid colors the test nodes render for each value."""

import hashlib
import json
from pathlib import Path

from PIL import Image

# What the generated mock checkpoint holds, and the size of every image the test nodes emit.
MOCK_MODEL_COLOR = (17, 34, 51)
IMAGE_SIZE = (64, 64)


def check_png_against_golden(actual_path: Path, golden_path: Path) -> None:
    """Require PNGs with matching dimensions, color modes and decoded pixel bytes."""
    with Image.open(golden_path) as golden, Image.open(actual_path) as actual:
        assert golden.format == "PNG", golden_path
        assert actual.format == "PNG", actual_path
        assert actual.size == golden.size, actual_path
        assert actual.mode == golden.mode, actual_path
        assert actual.tobytes() == golden.tobytes(), actual_path


def value_color(
    seed: int, cfg: float, text: str, model: tuple[int, int, int] = MOCK_MODEL_COLOR
) -> tuple[int, int, int]:
    """The color DeadlineTestValueSampler renders for its values, computed here on its own: the
    first three bytes of a SHA-256 of the model's color and the values, as JSON."""
    key = json.dumps([list(model), int(seed), float(cfg), str(text)], ensure_ascii=False)
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return digest[0], digest[1], digest[2]


def write_solid_png(path: Path, color: tuple[int, int, int]) -> None:
    """Write a solid 8-bit RGB PNG, such as an input image for a folder loader."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", IMAGE_SIZE, color).save(path, format="PNG")


def check_png_color(actual_path: Path, color: tuple[int, int, int]) -> None:
    """Require a 64×64 8-bit RGB PNG whose every pixel is color."""
    with Image.open(actual_path) as actual:
        assert actual.format == "PNG", actual_path
        assert actual.size == IMAGE_SIZE, actual_path
        assert actual.mode == "RGB", actual_path
        colors = actual.getcolors()
        assert colors == [(IMAGE_SIZE[0] * IMAGE_SIZE[1], color)], (actual_path, colors, color)


# The EXIF tag that says how to rotate an image for display, and the value for 90° clockwise.
EXIF_ORIENTATION = 0x0112
ROTATE_90_CLOCKWISE = 6


def write_exif_rotated_jpeg(path: Path) -> None:
    """Write a 64×32 JPEG, red on the left and blue on the right, whose EXIF orientation says to
    turn it 90° clockwise, as a phone's portrait photo does. Viewers that apply EXIF show it 32×64.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (64, 32), (200, 30, 30))
    image.paste((30, 30, 200), (32, 0, 64, 32))
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = ROTATE_90_CLOCKWISE
    image.save(path, format="JPEG", exif=exif, quality=95)
    with Image.open(path) as written:
        assert written.getexif().get(EXIF_ORIENTATION) == ROTATE_90_CLOCKWISE
