"""Font selection, measurement, shrink-to-fit, and outlined text drawing."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from PIL import Image, ImageDraw, ImageFont
import os as _os
def __windows_fonts_dir__():
    from pathlib import Path as _P
    if _os.name == 'nt':
        return _P(_os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    for cand in (_P('/mnt/c/Windows/Fonts'),):
        if cand.exists():
            return cand
    return _P('/mnt/c/Windows/Fonts')
def __font_path__(name):
    here = _os.path.dirname(_os.path.abspath(__file__))
    cands = [_os.path.join(here, 'fonts', name),
             _os.path.join(here, '..', 'fonts', name)]
    if _os.name == 'nt':
        cands.append(_os.path.join(_os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', name))
    for extra in ('/mnt/c/Windows/Fonts', '/usr/share/fonts/truetype/dejavu',
                  '/usr/share/fonts/truetype/ubuntu', '/usr/share/fonts'):
        cands.append(_os.path.join(extra, name))
    for cand in cands:
        if _os.path.exists(cand):
            return cand
    raise SystemExit('required font not found: ' + name + ' — see README font notes')



WINDOWS_FONTS = __windows_fonts_dir__()
LINUX_FONTS = Path("/usr/share/fonts/truetype")

# The production default is Trebuchet MS Bold for large outlined UI text and
# Tahoma for small tooltip text.  Both are compact, clean, period-appropriate
# UI faces.  DejaVu fonts are deterministic fallbacks for non-Windows runners.
FONT_CANDIDATES = {
    "ui_bold": [
        WINDOWS_FONTS / "trebucbd.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSans-Bold.ttf",
    ],
    "ui_regular": [
        WINDOWS_FONTS / "trebuc.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSans.ttf",
    ],
    "small_regular": [
        WINDOWS_FONTS / "tahoma.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSans.ttf",
    ],
    "small_bold": [
        WINDOWS_FONTS / "tahomabd.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSans-Bold.ttf",
    ],
    "narrow_bold": [
        WINDOWS_FONTS / "corbelb.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSans-Bold.ttf",
    ],
    "compact_bold": [
        WINDOWS_FONTS / "calibrib.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSans-Bold.ttf",
    ],
    "rounded_bold": [
        # Yu Gothic Bold is the closest widely available rounded Gothic for
        # reproducing the game's menu typography.  Ubuntu Bold is a readable
        # rounded fallback on minimal Linux systems; it is used only for
        # rasterizing replacement art and is never redistributed.
        WINDOWS_FONTS / "YuGothB.ttc",
        LINUX_FONTS / "ubuntu" / "Ubuntu-B.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSans-Bold.ttf",
    ],
    "serif_bold": [
        WINDOWS_FONTS / "georgiab.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSerif-Bold.ttf",
    ],
    "serif_bold_italic": [
        WINDOWS_FONTS / "georgiaz.ttf",
        WINDOWS_FONTS / "georgiab.ttf",
        LINUX_FONTS / "dejavu" / "DejaVuSerif-BoldItalic.ttf",
    ],
}


class FontNotFoundError(RuntimeError):
    pass


@dataclass
class FontBook:
    """Small cached font loader keyed by logical family and pixel size."""

    families: dict[str, Sequence[Path]] | None = None

    def __post_init__(self) -> None:
        if self.families is None:
            self.families = FONT_CANDIDATES
        self._paths: dict[str, Path] = {}
        self._cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def path(self, family: str = "ui_bold") -> Path:
        if family in self._paths:
            return self._paths[family]
        try:
            candidates = self.families[family]  # type: ignore[index]
        except KeyError as exc:
            raise FontNotFoundError(f"unknown font family {family!r}") from exc
        for candidate in candidates:
            if candidate.exists():
                self._paths[family] = candidate
                return candidate
        shown = ", ".join(str(candidate) for candidate in candidates)
        raise FontNotFoundError(f"no usable font for {family!r}; tried {shown}")

    def font(self, family: str, size: int) -> ImageFont.FreeTypeFont:
        key = (family, int(size))
        if key not in self._cache:
            self._cache[key] = ImageFont.truetype(str(self.path(family)), int(size))
        return self._cache[key]

    def describe(self) -> dict[str, str]:
        return {family: str(self.path(family)) for family in self.families or {}}


_MEASURE_IMAGE = Image.new("RGB", (8, 8))
_MEASURE_DRAW = ImageDraw.Draw(_MEASURE_IMAGE)


def text_bbox(
    font: ImageFont.FreeTypeFont,
    text: str,
    stroke_width: int = 0,
) -> tuple[int, int, int, int]:
    """Return Pillow's rendered bbox, including any outer stroke."""

    return _MEASURE_DRAW.textbbox((0, 0), text, font=font, stroke_width=stroke_width)


def text_size(
    font: ImageFont.FreeTypeFont,
    text: str,
    stroke_width: int = 0,
) -> tuple[int, int]:
    x0, y0, x1, y1 = text_bbox(font, text, stroke_width)
    return x1 - x0, y1 - y0


def fit_font(
    book: FontBook,
    family: str,
    text: str,
    max_width: int,
    max_height: int,
    start_size: int,
    min_size: int = 6,
    stroke_width: int = 0,
) -> tuple[ImageFont.FreeTypeFont, int]:
    """Return the largest integer-pixel font fitting the given box.

    Measurement uses the rendered bbox (not merely advance width), so descenders,
    accents, and stroke width are included.  If even ``min_size`` does not fit,
    the minimum font is returned and callers should treat that as a layout
    failure visible in their validation report.
    """

    chosen_size = int(min_size)
    for size in range(int(start_size), int(min_size) - 1, -1):
        font = book.font(family, size)
        width, height = text_size(font, text, stroke_width)
        if width <= max_width and height <= max_height:
            return font, size
    return book.font(family, chosen_size), chosen_size


def text_position_for_center(
    font: ImageFont.FreeTypeFont,
    text: str,
    center_x: float,
    center_y: float,
    stroke_width: int = 0,
) -> tuple[int, int]:
    """Integer draw position placing the visual bbox center at the target."""

    x0, y0, x1, y1 = text_bbox(font, text, stroke_width)
    x = center_x - (x0 + x1) / 2.0
    y = center_y - (y0 + y1) / 2.0
    return int(round(x)), int(round(y))


def draw_outlined_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    outer_fill: tuple[int, int, int],
    outer_stroke: int,
    inner_fill: tuple[int, int, int] | None = None,
    inner_stroke: int = 0,
) -> None:
    """Draw layered outline text.

    The outer pass establishes the halo.  An optional second pass draws the
    colored inner outline and fill.  When ``inner_stroke`` is zero the second
    pass simply paints the fill over the outer stroke.
    """

    x, y = xy
    draw.text(
        (x, y),
        text,
        font=font,
        fill=fill,
        stroke_width=max(0, outer_stroke),
        stroke_fill=outer_fill,
    )
    if inner_stroke > 0 or inner_fill is not None:
        draw.text(
            (x, y),
            text,
            font=font,
            fill=fill,
            stroke_width=max(0, inner_stroke),
            stroke_fill=inner_fill if inner_fill is not None else outer_fill,
        )


def draw_centered_outlined_text(
    draw: ImageDraw.ImageDraw,
    center: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    outer_fill: tuple[int, int, int],
    outer_stroke: int,
    inner_fill: tuple[int, int, int] | None = None,
    inner_stroke: int = 0,
) -> tuple[int, int]:
    """Center then draw outlined text; returns the integer draw position."""

    xy = text_position_for_center(font, text, center[0], center[1], outer_stroke)
    draw_outlined_text(
        draw,
        xy,
        text,
        font,
        fill,
        outer_fill,
        outer_stroke,
        inner_fill,
        inner_stroke,
    )
    return xy


def draw_mask_text(
    mask: Image.Image,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    outer_stroke: int,
    value: int = 255,
) -> None:
    """Draw text coverage into a conventional alpha mask (255=opaque)."""

    draw = ImageDraw.Draw(mask)
    draw.text(
        xy,
        text,
        font=font,
        fill=value,
        stroke_width=max(0, outer_stroke),
        stroke_fill=value,
    )


def draw_centered_mask_text(
    mask: Image.Image,
    center: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    outer_stroke: int,
    value: int = 255,
) -> tuple[int, int]:
    xy = text_position_for_center(font, text, center[0], center[1], outer_stroke)
    draw_mask_text(mask, xy, text, font, outer_stroke, value)
    return xy