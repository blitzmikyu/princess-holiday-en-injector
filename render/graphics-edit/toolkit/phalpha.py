"""Cell-aware reader/writer for ONScripter-Yuri ``:a`` JPEG images.

ONScripter's embedded-alpha JPEG layout is not a normal RGBA image.  Every
horizontal animation cell is split into two equal-width halves:

* left half: visible RGB color data;
* right half: a grayscale mask, where **black is opaque** and **white is
  transparent** in the stored JPEG.

This module converts the stored mask to a conventional alpha channel while
editing (255=opaque, 0=transparent), then converts it back when packing.  It
never changes pixel dimensions or cell ordering.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Sequence

from PIL import Image, ImageDraw


class AlphaFormatError(ValueError):
    """Raised when an image cannot be split into the declared alpha cells."""


def alpha_from_stored_mask(stored_mask: Image.Image) -> Image.Image:
    """Convert stored mask grayscale (black opaque) to alpha (white opaque)."""

    return stored_mask.convert("L").point(lambda value: 255 - value)


def stored_mask_from_alpha(alpha: Image.Image) -> Image.Image:
    """Convert editing alpha (white opaque) to stored mask (black opaque)."""

    return alpha.convert("L").point(lambda value: 255 - value)


@dataclass
class AlphaCell:
    """One editable cell: RGB color half plus conventional alpha half."""

    color: Image.Image
    alpha: Image.Image

    def __post_init__(self) -> None:
        self.color = self.color.convert("RGB")
        self.alpha = self.alpha.convert("L")
        if self.color.size != self.alpha.size:
            raise AlphaFormatError(
                f"color/mask half sizes differ: {self.color.size} vs {self.alpha.size}"
            )

    @property
    def size(self) -> tuple[int, int]:
        return self.color.size

    def copy(self) -> "AlphaCell":
        return AlphaCell(self.color.copy(), self.alpha.copy())

    def composite(self, background: Image.Image | tuple[int, int, int] = (48, 48, 64)) -> Image.Image:
        """Return a preview composited over ``background`` using normal alpha."""

        if isinstance(background, tuple):
            bg = Image.new("RGB", self.size, background)
        else:
            bg = background.convert("RGB").resize(self.size)
        out = bg.copy()
        out.paste(self.color, (0, 0), self.alpha)
        return out


@dataclass
class AlphaJpeg:
    """Editable representation of an embedded-alpha JPEG."""

    cells: List[AlphaCell]
    source_size: tuple[int, int]
    source_path: Path | None = None

    @property
    def cell_count(self) -> int:
        return len(self.cells)

    @property
    def cell_width(self) -> int:
        return self.cells[0].color.width * 2

    @property
    def visible_width(self) -> int:
        return self.cells[0].color.width

    @property
    def height(self) -> int:
        return self.cells[0].color.height

    def copy(self) -> "AlphaJpeg":
        return AlphaJpeg([cell.copy() for cell in self.cells], self.source_size, self.source_path)

    def packed(self) -> Image.Image:
        """Reassemble color+stored-mask halves into the engine JPEG layout."""

        half_width = self.cells[0].color.width
        height = self.cells[0].color.height
        cell_width = half_width * 2
        packed = Image.new("RGB", (cell_width * len(self.cells), height))
        for index, cell in enumerate(self.cells):
            if cell.color.size != (half_width, height):
                raise AlphaFormatError(
                    f"cell {index} size changed: {cell.color.size}, expected {(half_width, height)}"
                )
            x0 = index * cell_width
            packed.paste(cell.color, (x0, 0))
            stored = stored_mask_from_alpha(cell.alpha).convert("RGB")
            packed.paste(stored, (x0 + half_width, 0))
        if packed.size != self.source_size:
            raise AlphaFormatError(
                f"packed size changed: {packed.size}, expected {self.source_size}"
            )
        return packed

    def save(self, path: str | Path, quality: int = 95) -> Path:
        """Write the replacement JPEG using 4:4:4 chroma and exact dimensions.

        ``subsampling=0`` is deliberate: the right half of every cell is data,
        not imagery, and 4:2:0 chroma resampling would smear sharp mask edges.
        """

        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        self.packed().save(
            output,
            format="JPEG",
            quality=quality,
            subsampling=0,
            optimize=True,
        )
        return output


def load_alpha_jpeg(path: str | Path, cells: int = 1) -> AlphaJpeg:
    """Load an embedded-alpha JPEG and split it according to ``cells``.

    ``cells`` is the ``/N`` value from the script image tag (``1`` when the
    tag has no slash cell suffix).  The total width must divide into ``N``
    cells, and each cell width must divide exactly into color/mask halves.
    """

    source = Path(path)
    image = Image.open(source).convert("RGB")
    width, height = image.size
    if cells < 1:
        raise AlphaFormatError(f"cell count must be positive, got {cells}")
    if width % cells:
        raise AlphaFormatError(
            f"{source.name}: width {width} is not divisible into {cells} cells"
        )
    cell_width = width // cells
    if cell_width % 2:
        raise AlphaFormatError(
            f"{source.name}: cell width {cell_width} is odd, cannot split color/mask"
        )
    half_width = cell_width // 2
    result: List[AlphaCell] = []
    for index in range(cells):
        x0 = index * cell_width
        color = image.crop((x0, 0, x0 + half_width, height))
        stored = image.crop((x0 + half_width, 0, x0 + cell_width, height)).convert("L")
        result.append(AlphaCell(color, alpha_from_stored_mask(stored)))
    return AlphaJpeg(result, image.size, source)


def blank_alpha_cell(width: int, height: int, color=(0, 0, 0), alpha: int = 0) -> AlphaCell:
    """Create a blank editing cell, normally transparent black."""

    return AlphaCell(
        Image.new("RGB", (width, height), color),
        Image.new("L", (width, height), alpha),
    )


def checker_background(size: tuple[int, int], square: int = 16) -> Image.Image:
    """Dark checkerboard used only for QA previews, never for game assets."""

    width, height = size
    bg = Image.new("RGB", size, (48, 48, 64))
    draw = ImageDraw.Draw(bg)
    for y in range(0, height, square):
        for x in range(0, width, square):
            if (x // square + y // square) & 1:
                draw.rectangle(
                    (x, y, min(x + square - 1, width - 1), min(y + square - 1, height - 1)),
                    fill=(70, 70, 88),
                )
    return bg
