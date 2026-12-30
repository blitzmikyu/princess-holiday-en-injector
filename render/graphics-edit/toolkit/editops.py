"""Small image-editing primitives used by the Princess Holiday renderers."""

from __future__ import annotations

from collections import Counter
from typing import Iterable, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

Box = tuple[int, int, int, int]


def clamp_box(box: Box, size: tuple[int, int]) -> Box:
    """Clamp an inclusive-exclusive box to image bounds."""

    x0, y0, x1, y1 = box
    width, height = size
    return (
        max(0, min(width, int(x0))),
        max(0, min(height, int(y0))),
        max(0, min(width, int(x1))),
        max(0, min(height, int(y1))),
    )


def fill_rect(image: Image.Image, box: Box, color) -> None:
    """Fill an inclusive-exclusive rectangle in an RGB image."""

    x0, y0, x1, y1 = clamp_box(box, image.size)
    if x1 > x0 and y1 > y0:
        ImageDraw.Draw(image).rectangle((x0, y0, x1 - 1, y1 - 1), fill=color)


def fill_alpha_rect(alpha: Image.Image, box: Box, value: int) -> None:
    """Fill an inclusive-exclusive rectangle in a conventional alpha mask."""

    x0, y0, x1, y1 = clamp_box(box, alpha.size)
    if x1 > x0 and y1 > y0:
        ImageDraw.Draw(alpha).rectangle((x0, y0, x1 - 1, y1 - 1), fill=int(value))


def erase_alpha_region(color: Image.Image, alpha: Image.Image, box: Box) -> None:
    """Make a rectangular region transparent black."""

    fill_rect(color, box, (0, 0, 0))
    fill_alpha_rect(alpha, box, 0)


def dominant_color(image: Image.Image, box: Box | None = None) -> tuple[int, int, int]:
    """Most common exact RGB color in ``box`` (useful for flat UI panels)."""

    crop = image.crop(clamp_box(box, image.size)) if box is not None else image
    color, _count = Counter(crop.convert("RGB").getdata()).most_common(1)[0]
    return tuple(int(v) for v in color)


def dilate_l_mask(mask: Image.Image, radius: int = 1) -> Image.Image:
    """Binary dilation of a nonzero L-mask using Pillow's maximum filter."""

    if radius < 1:
        return mask.copy()
    size = radius * 2 + 1
    return mask.filter(ImageFilter.MaxFilter(size))


def mask_from_box(size: tuple[int, int], box: Box, value: int = 255) -> Image.Image:
    mask = Image.new("L", size, 0)
    fill_alpha_rect(mask, box, value)
    return mask


def _neighbor_stats(values: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Eight-neighbor sum/count of valid pixels without wraparound."""

    height, width = valid.shape
    padded_values = np.pad(values, ((1, 1), (1, 1), (0, 0)), mode="constant")
    padded_valid = np.pad(valid.astype(np.float32), ((1, 1), (1, 1)), mode="constant")
    sums = np.zeros_like(values, dtype=np.float32)
    counts = np.zeros((height, width), dtype=np.float32)
    for dy in range(3):
        for dx in range(3):
            if dy == 1 and dx == 1:
                continue
            weight = padded_valid[dy:dy + height, dx:dx + width]
            counts += weight
            sums += padded_values[dy:dy + height, dx:dx + width, :] * weight[:, :, None]
    return sums, counts


def inpaint_diffusion(
    image: Image.Image,
    unknown_mask: Image.Image,
    max_iterations: int = 1000,
    smooth_passes: int = 1,
) -> Image.Image:
    """Inpaint small RGB holes by edge-propagating diffusion.

    This is deliberately conservative and dependency-free.  It is appropriate
    for thin glyph-shaped holes in flat or low-frequency texture regions, not
    for large artwork reconstruction.  Known pixels are never overwritten while
    propagating color; optional smoothing affects only originally unknown pixels.
    """

    rgb = image.convert("RGB")
    values = np.asarray(rgb).astype(np.float32).copy()
    unknown = np.asarray(unknown_mask.convert("L")) > 0
    if not unknown.any():
        return rgb.copy()

    known = ~unknown
    # Initialize completely enclosed holes to the global mean of known pixels;
    # the propagation loop replaces them from the edges inward.
    if known.any():
        mean = values[known].mean(axis=0)
    else:
        mean = np.array([0.0, 0.0, 0.0], dtype=np.float32)
    values[unknown] = mean

    remaining = int(unknown.sum())
    iterations = 0
    while remaining and iterations < max_iterations:
        sums, counts = _neighbor_stats(values, known)
        fillable = unknown & (counts > 0)
        if not fillable.any():
            break
        values[fillable] = sums[fillable] / counts[fillable][:, None]
        known |= fillable
        unknown &= ~fillable
        remaining = int(unknown.sum())
        iterations += 1

    original_unknown = np.asarray(unknown_mask.convert("L")) > 0
    valid = np.ones(original_unknown.shape, dtype=bool)
    for _ in range(max(0, smooth_passes)):
        sums, counts = _neighbor_stats(values, valid)
        target = original_unknown & (counts > 0)
        values[target] = sums[target] / counts[target][:, None]

    result = Image.fromarray(np.clip(np.rint(values), 0, 255).astype(np.uint8), "RGB")
    # Preserve all originally known pixels exactly; diffusion output is used
    # only inside the requested hole.
    result.paste(rgb, (0, 0), unknown_mask.convert("L").point(lambda v: 255 - v))
    return result


def max_alpha_in_place(base_alpha: Image.Image, overlay_alpha: Image.Image) -> None:
    """Composite two coverage masks by maximum opacity."""

    base = np.asarray(base_alpha.convert("L"))
    overlay = np.asarray(overlay_alpha.convert("L"))
    merged = np.maximum(base, overlay).astype(np.uint8)
    base_alpha.paste(Image.fromarray(merged, "L"), (0, 0))
