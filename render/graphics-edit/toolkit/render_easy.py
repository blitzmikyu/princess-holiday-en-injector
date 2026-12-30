"""Render the 13 EASY-classified Princess Holiday UI graphics.

The coordinates in this file were measured from the extracted reference JPEGs.
They are production edits, not generic OCR: each recipe knows which region is
artwork, which region is flat panel, and whether the asset mask is shape-only
(and therefore reusable) or text-dependent (and therefore regenerated).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw

from .editops import (
    dilate_l_mask,
    dominant_color,
    erase_alpha_region,
    fill_alpha_rect,
    fill_rect,
    inpaint_diffusion,
)
from .phalpha import AlphaCell, AlphaJpeg, blank_alpha_cell, load_alpha_jpeg
from .textrender import (
    FontBook,
    draw_centered_outlined_text,
    draw_mask_text,
    draw_outlined_text,
    fit_font,
    text_bbox,
    text_position_for_center,
)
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


GRAPHICS_EDIT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_DIR = GRAPHICS_EDIT_ROOT.parent / "graphics-extract"
DEFAULT_OUTPUT_DIR = GRAPHICS_EDIT_ROOT / "replacements"
DEFAULT_REPORT = GRAPHICS_EDIT_ROOT / "easy_render_report.json"

# Palette measured from the source JPEGs.  JPEG noise varies by a few units;
# these are the dominant/intentional colors.
PANEL_BURGUNDY = (127, 2, 20)
PANEL_BASE_ALPHA = 173
PEACH_OUTLINE = (243, 158, 119)
RED_OUTLINE = (216, 78, 75)
HOVER_YELLOW = (241, 165, 0)
WHITE = (255, 255, 255)
TOOLTIP_TEXT = (66, 61, 42)
TOOLTIP_FILL = (255, 243, 169)
MINT_OUTLINE = (57, 162, 131)
DARK_GREEN_FILL = (0, 120, 74)
BLUE_TEXT_TOP = (106, 134, 190)
BLUE_TEXT_BOTTOM = (43, 78, 140)

EASY_FILES = [
    "check_title.jpg",
    "check_end.jpg",
    "check_save.jpg",
    "check_load.jpg",
    "check_yes.jpg",
    "check_no.jpg",
    "win_alt_maki.jpg",
    "win_alt_sys.jpg",
    "win_alt_skip.jpg",
    "win_alt_auto.jpg",
    "text_return.jpg",
    "move_text00.jpg",
    "move_text01.jpg",
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _vertical_gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    width, height = size
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    if height <= 1:
        arr[:, :, :] = top
    else:
        for y in range(height):
            t = y / (height - 1)
            arr[y, :, :] = [round(top[channel] * (1 - t) + bottom[channel] * t) for channel in range(3)]
    return Image.fromarray(arr, "RGB")


def render_confirmation(source: Path, output: Path, book: FontBook, lines: tuple[str, str]) -> dict:
    """Erase/re-render the two-line message in a confirmation dialog.

    The lower yes/no rectangles are transparent holes in the original mask so
    the independent button sprites do not double-darken the panel.  The recipe
    preserves those holes in the alpha while also scrubbing the dormant
    Japanese pixels from the color half.
    """

    asset = load_alpha_jpeg(source, cells=1)
    cell = asset.cells[0]
    color = cell.color
    alpha = cell.alpha

    # Flat message well, carefully inside the ornate border and above the
    # button holes.  Original text occupies roughly x289-513/y205-253.
    message_box = (268, 190, 533, 256)
    fill_rect(color, message_box, PANEL_BURGUNDY)
    fill_alpha_rect(alpha, message_box, PANEL_BASE_ALPHA)

    # Scrub dormant source pixels inside the invisible button holes.  These
    # rectangles remain alpha=0 exactly as in the source mask.
    fill_rect(color, (310, 270, 370, 310), PANEL_BURGUNDY)
    fill_rect(color, (410, 270, 490, 310), PANEL_BURGUNDY)

    # Fit the longer line so both lines share one consistent size.  The box
    # leaves about seven pixels of margin for the longest locked string.
    probe = max(lines, key=len)
    font, size = fit_font(
        book,
        "ui_bold",
        probe,
        max_width=260,
        max_height=24,
        start_size=20,
        min_size=14,
        stroke_width=2,
    )

    draw = ImageDraw.Draw(color)
    positions = []
    for text, center_y in zip(lines, (214, 242)):
        xy = draw_centered_outlined_text(
            draw,
            (400, center_y),
            text,
            font,
            fill=WHITE,
            outer_fill=PEACH_OUTLINE,
            outer_stroke=2,
            inner_fill=RED_OUTLINE,
            inner_stroke=1,
        )
        draw_mask_text(alpha, xy, text, font, outer_stroke=2, value=255)
        positions.append({"text": text, "xy": xy, "center_y": center_y})

    asset.save(output)
    return {
        "recipe": "confirmation-dialog",
        "lines": positions,
        "font_family": "ui_bold",
        "font_size": size,
        "message_box": message_box,
        "mask": "panel alpha preserved; message text regenerated; button holes preserved",
    }


def render_yes_no(source: Path, output: Path, book: FontBook, text: str) -> dict:
    """Render one two-state yes/no button strip and regenerate text masks."""

    asset = load_alpha_jpeg(source, cells=2)
    cell_reports = []
    for index, cell in enumerate(asset.cells):
        width, height = cell.size
        # The entire cell is a flat translucent burgundy rectangle.  Use the
        # dominant source color per state so normal/hover tonal differences are retained.
        base_color = dominant_color(cell.color)
        fill_rect(cell.color, (0, 0, width, height), base_color)
        cell.alpha = Image.new("L", (width, height), PANEL_BASE_ALPHA)

        font, size = fit_font(
            book,
            "ui_bold",
            text,
            max_width=width - 8,
            max_height=height - 8,
            start_size=26,
            min_size=16,
            stroke_width=3,
        )
        fill = WHITE if index == 0 else HOVER_YELLOW
        draw = ImageDraw.Draw(cell.color)
        xy = draw_centered_outlined_text(
            draw,
            (width / 2, height / 2 + 0.5),
            text,
            font,
            fill=fill,
            outer_fill=PEACH_OUTLINE,
            outer_stroke=3,
            inner_fill=RED_OUTLINE,
            inner_stroke=1,
        )
        draw_mask_text(cell.alpha, xy, text, font, outer_stroke=3, value=255)
        cell_reports.append({
            "cell": index,
            "state": "normal" if index == 0 else "hover",
            "base_color": base_color,
            "fill": fill,
            "font_size": size,
            "xy": xy,
        })

    asset.save(output)
    return {
        "recipe": "two-state-yes-no-button",
        "text": text,
        "cells": cell_reports,
        "mask": "uniform translucent base regenerated plus opaque English text coverage",
    }


def _tooltip_body_span(alpha: Image.Image) -> tuple[int, int]:
    """Horizontal inclusive span of the rounded bubble at its widest row."""

    width, height = alpha.size
    best = (width, -1)
    for y in range(0, min(20, height)):
        xs = [x for x in range(width) if alpha.getpixel((x, y)) > 128]
        if xs and max(xs) - min(xs) > best[1] - best[0]:
            best = (min(xs), max(xs))
    return best


def render_tooltip(source: Path, output: Path, book: FontBook, text: str) -> dict:
    """Replace text inside a yellow tooltip bubble.

    The bubble shape itself is opaque, so its source mask remains correct.
    Only the flat interior color is reconstructed before drawing the English.
    """

    asset = load_alpha_jpeg(source, cells=1)
    cell = asset.cells[0]
    color = cell.color
    alpha = cell.alpha
    width, height = color.size
    body_x0, body_x1 = _tooltip_body_span(alpha)

    # Reconstruct flat interior row by row.  The rounded border is preserved by
    # using that row's actual opaque span and then shrinking four pixels inward.
    for y in range(3, 18):
        xs = [x for x in range(width) if alpha.getpixel((x, y)) > 128]
        if not xs:
            continue
        x0 = min(xs) + 4
        x1 = max(xs) - 3  # exclusive after rectangle conversion below
        if x1 <= x0:
            continue
        clean = []
        for x in range(x0, x1):
            r, g, b = color.getpixel((x, y))
            if r > 220 and g > 200 and 120 < b < 230:
                clean.append((r, g, b))
        if clean:
            row_color = tuple(int(statistics.median(p[channel] for p in clean)) for channel in range(3))
        else:
            row_color = TOOLTIP_FILL
        fill_rect(color, (x0, y, x1, y + 1), row_color)

    body_width = body_x1 - body_x0 + 1
    font, size = fit_font(
        book,
        "small_regular",
        text,
        max_width=max(1, body_width - 10),
        max_height=13,
        start_size=13,
        min_size=8,
        stroke_width=0,
    )
    center_x = (body_x0 + body_x1 + 1) / 2
    xy = text_position_for_center(font, text, center_x, 9.5, 0)
    ImageDraw.Draw(color).text(xy, text, font=font, fill=TOOLTIP_TEXT)

    asset.save(output)
    return {
        "recipe": "tooltip-bubble",
        "text": text,
        "font_family": "small_regular",
        "font_size": size,
        "xy": xy,
        "body_span": [body_x0, body_x1],
        "mask": "unchanged: bubble silhouette already opaque and independent of text",
    }


def _brick_text_unknown_mask(color: Image.Image) -> Image.Image:
    """Detect non-brick glyph pixels inside text_return's brick rectangle."""

    arr = np.asarray(color.convert("RGB")).astype(np.int16)
    height, width, _ = arr.shape
    region = np.zeros((height, width), dtype=bool)
    # Solid brick area measured from the source.  Anti-aliased edges extend a
    # little farther, but glyph coverage is inside this conservative rectangle.
    region[20:40, 8:153] = True
    r = arr[:, :, 0]
    g = arr[:, :, 1]
    b = arr[:, :, 2]
    red_brick = (r > g + 18) & (r > b + 5) & (r > 70)
    dark_mortar = (r < 95) & (g < 75) & (b < 75) & (r >= g)
    brickish = red_brick | dark_mortar
    unknown = region & ~brickish
    mask = Image.fromarray((unknown * 255).astype(np.uint8), "L")
    mask = dilate_l_mask(mask, radius=1)
    # Restrict dilation to the brick rectangle; transparent black above the
    # wall is cleared separately rather than inpainted.
    restricted = np.asarray(mask) > 0
    restricted &= region
    return Image.fromarray((restricted * 255).astype(np.uint8), "L")


def render_text_return(source: Path, output: Path, book: FontBook) -> dict:
    """Render both states of the brick-backed backlog return button."""

    asset = load_alpha_jpeg(source, cells=2)
    text = "Back to Game"
    cell_reports = []
    for index, cell in enumerate(asset.cells):
        width, height = cell.size
        # Remove glyph-colored pixels from the brick courses using diffusion
        # inpainting, then clear the transparent area above the wall completely.
        unknown = _brick_text_unknown_mask(cell.color)
        cell.color = inpaint_diffusion(cell.color, unknown, smooth_passes=1)
        fill_rect(cell.color, (0, 0, width, 20), (0, 0, 0))
        fill_alpha_rect(cell.alpha, (0, 0, width, 20), 0)

        font, size = fit_font(
            book,
            "narrow_bold",
            text,
            max_width=width - 5,
            max_height=30,
            start_size=23,
            min_size=18,
            stroke_width=3,
        )
        fill = WHITE if index == 0 else DARK_GREEN_FILL
        draw = ImageDraw.Draw(cell.color)
        xy = draw_centered_outlined_text(
            draw,
            (width / 2, 22.5),
            text,
            font,
            fill=fill,
            outer_fill=WHITE,
            outer_stroke=3,
            inner_fill=MINT_OUTLINE,
            inner_stroke=2,
        )
        draw_mask_text(cell.alpha, xy, text, font, outer_stroke=3, value=255)
        cell_reports.append({
            "cell": index,
            "state": "normal" if index == 0 else "hover",
            "font_family": "narrow_bold",
            "font_size": size,
            "xy": xy,
            "inpaint_unknown_pixels": int((np.asarray(unknown) > 0).sum()),
        })

    asset.save(output)
    return {
        "recipe": "brick-backed-return-button",
        "text": text,
        "cells": cell_reports,
        "mask": "source brick/shadow coverage retained; transparent text silhouette above wall regenerated",
    }


def render_move_text00(source: Path, output: Path, book: FontBook) -> dict:
    """Replace the large movement-instruction line while preserving the logo."""

    asset = load_alpha_jpeg(source, cells=1)
    cell = asset.cells[0]
    color = cell.color
    alpha = cell.alpha
    text = "Select a destination."

    erase_alpha_region(color, alpha, (0, 535, 350, 600))

    # The small logo subtitle is part of the same overlay.  Central terminology
    # locks the localized subtitle, so replace that band as well.  The Japanese
    # band sits below the title lettering; most of the right-hand leaf behind it
    # is re-covered by the new continuous subtitle text.
    erase_alpha_region(color, alpha, (54, 73, 364, 99))
    subtitle = "One Thousand and One Nights at the Rolling Apple"
    subtitle_font = book.font("compact_bold", 14)
    subtitle_stroke = 1
    subtitle_xy = text_position_for_center(
        subtitle_font, subtitle, 200.0, 85.5, subtitle_stroke
    )
    subtitle_draw = ImageDraw.Draw(color)
    subtitle_draw.text(
        subtitle_xy,
        subtitle,
        font=subtitle_font,
        fill=(127, 202, 146),
        stroke_width=subtitle_stroke,
        stroke_fill=WHITE,
    )
    draw_mask_text(alpha, subtitle_xy, subtitle, subtitle_font, outer_stroke=subtitle_stroke, value=255)

    font = book.font("ui_bold", 30)
    stroke = 3
    bbox = text_bbox(font, text, stroke)
    # Source visual bbox is approximately x19-310/y553-585.  Keep the same
    # left edge and vertical center, correcting for Pillow's negative stroke x0.
    xy = (19 - bbox[0], text_position_for_center(font, text, 0, 568.5, stroke)[1])

    # White halo first, then a blue vertical gradient confined to the fill.
    draw = ImageDraw.Draw(color)
    draw.text(
        xy,
        text,
        font=font,
        fill=BLUE_TEXT_BOTTOM,
        stroke_width=stroke,
        stroke_fill=WHITE,
    )
    fill_mask = Image.new("L", color.size, 0)
    ImageDraw.Draw(fill_mask).text(xy, text, font=font, fill=255)
    gradient = _vertical_gradient(color.size, BLUE_TEXT_TOP, BLUE_TEXT_BOTTOM)
    color.paste(gradient, (0, 0), fill_mask)
    draw_mask_text(alpha, xy, text, font, outer_stroke=stroke, value=255)

    asset.save(output)
    return {
        "recipe": "movement-instruction-overlay",
        "text": text,
        "font_family": "ui_bold",
        "font_size": 30,
        "xy": xy,
        "erased_box": [0, 535, 350, 600],
        "logo_subtitle": {
            "text": subtitle,
            "font_family": "compact_bold",
            "font_size": 14,
            "xy": subtitle_xy,
            "erased_box": [54, 73, 364, 99],
            "compromise": "long locked subtitle is necessarily small in the original logo band",
        },
        "mask": "old bottom text and logo subtitle erased; remaining logo mask preserved; English silhouettes regenerated",
    }


MOVE_LABELS = [
    # (center x, center y measured from source component bbox, English text)
    (228.0, 251.5, "Lakeside Park"),
    (343.0, 224.5, "Lapis's House"),
    (448.0, 203.5, "Slums"),
    (558.0, 236.5, "Royal Castle"),
    (738.0, 251.5, "Forest Spring"),
    (406.5, 317.5, "Central Plaza"),
    (177.0, 368.5, "St. Glaskovitz Church"),
    (277.5, 398.5, "Rolling Apple Dormitory"),
    (501.0, 398.5, "Market"),
    (325.5, 439.5, "the Rolling Apple"),
]


def render_move_text01(source: Path, output: Path, book: FontBook) -> dict:
    """Regenerate the transparent day-map destination-label layer."""

    source_asset = load_alpha_jpeg(source, cells=1)
    width, height = source_asset.cells[0].size
    cell = blank_alpha_cell(width, height)
    asset = AlphaJpeg([cell], source_asset.source_size, source)

    color_draw = ImageDraw.Draw(cell.color)
    label_reports = []
    for center_x, center_y, text in MOVE_LABELS:
        font, size = fit_font(
            book,
            "ui_bold",
            text,
            max_width=170,
            max_height=20,
            start_size=15,
            min_size=10,
            stroke_width=2,
        )
        xy = text_position_for_center(font, text, center_x, center_y, 2)
        color_draw.text(
            xy,
            text,
            font=font,
            fill=WHITE,
            stroke_width=2,
            stroke_fill=(0, 0, 0),
        )
        draw_mask_text(cell.alpha, xy, text, font, outer_stroke=2, value=255)
        label_reports.append({
            "text": text,
            "center": [center_x, center_y],
            "xy": xy,
            "font_size": size,
        })

    asset.save(output)
    return {
        "recipe": "movement-destination-labels",
        "font_family": "ui_bold",
        "labels": label_reports,
        "mask": "fully regenerated transparent-text alpha layer",
    }


def render_all(source_dir: Path, output_dir: Path, report_path: Path) -> dict:
    source_dir = Path(source_dir)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    book = FontBook()
    report: dict[str, object] = {
        "format": "princess-holiday-easy-render-report-v1",
        "source_dir": str(source_dir),
        "output_dir": str(output_dir),
        "fonts": book.describe(),
        "files": {},
    }

    def invoke(filename: str, func: Callable[..., dict], *args) -> None:
        source = source_dir / filename
        output = output_dir / filename
        detail = func(source, output, book, *args)
        detail["source_sha256"] = _sha256(source)
        detail["output_sha256"] = _sha256(output)
        detail["output_size"] = output.stat().st_size
        report["files"][filename] = detail  # type: ignore[index]

    invoke("check_title.jpg", render_confirmation, ("Return to the title screen.", "Are you sure?"))
    invoke("check_end.jpg", render_confirmation, ("Exit the game.", "Are you sure?"))
    invoke("check_save.jpg", render_confirmation, ("Save this slot.", "Are you sure?"))
    invoke("check_load.jpg", render_confirmation, ("Load this slot.", "Are you sure?"))
    invoke("check_yes.jpg", render_yes_no, "Yes")
    invoke("check_no.jpg", render_yes_no, "No")
    invoke("win_alt_maki.jpg", render_tooltip, "Text Backlog")
    invoke("win_alt_sys.jpg", render_tooltip, "System Screen")
    invoke("win_alt_skip.jpg", render_tooltip, "Skip")
    invoke("win_alt_auto.jpg", render_tooltip, "Click to cancel auto mode")
    invoke("text_return.jpg", render_text_return)
    invoke("move_text00.jpg", render_move_text00)
    invoke("move_text01.jpg", render_move_text01)

    missing = sorted(set(EASY_FILES) - set(report["files"]))  # type: ignore[arg-type]
    report["file_count"] = len(report["files"])  # type: ignore[arg-type]
    report["missing"] = missing
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    report = render_all(args.source_dir, args.output_dir, args.report)
    print(f"rendered {report['file_count']} EASY files -> {args.output_dir}")
    print(f"report: {args.report}")
    if report["missing"]:
        print("missing: " + ", ".join(report["missing"]))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())