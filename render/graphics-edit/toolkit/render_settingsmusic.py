"""Render the Princess Holiday SETTINGS and core MUSIC-MODE graphics family.

All 16 files in this batch are opaque ``:c`` JPEGs.  The settings option
strips are static ``:c/2,0,3`` horizontal two-cell strips (each displayed cell
is 262 pixels wide); they are not embedded-alpha ``:a`` files and must not be
split into color/mask halves.  The music speech bubbles and full-screen music
backgrounds are plain opaque ``:c`` images.

The original settings parchment and sound-mode track list carry dense outlined
Japanese text directly over painted artwork.  Rather than leaving smeared
inpainting ghosts, this renderer deliberately rebuilds the two text-bearing
panels as clean parchment UI surfaces, then recreates the original chrome and
typographic hierarchy.  This follows the inventory's "rebuild parchment text
layer" / "rebuild tracklist panel" methods while preserving every pixel
dimension, cell count, cell order, filename, and script coordinate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .editops import inpaint_diffusion
from .textrender import FontBook, text_bbox, text_position_for_center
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
DEFAULT_REPORT = GRAPHICS_EDIT_ROOT / "settingsmusic_render_report.json"

SETTINGS_BACKGROUND_FILES = ["sys_back.jpg", "sys_back_red.jpg"]
SETTINGS_STRIP_FILES = [f"sys_sp{i:02d}.jpg" for i in range(7, 14)]
SOUND_TRACK_FILES = ["sound1_1.jpg", "sound1_2.jpg", "sound2.jpg"]
SOUND_BUBBLE_FILES = [f"sound_rap{i:02d}.jpg" for i in range(2, 6)]
SETTINGSMUSIC_FILES = [
    *SETTINGS_BACKGROUND_FILES,
    *SETTINGS_STRIP_FILES,
    *SOUND_TRACK_FILES,
    *SOUND_BUBBLE_FILES,
]

WHITE = (255, 255, 255)
SETTINGS_BLUE_OUTER = (0, 100, 144)
SETTINGS_BLUE_GRADIENT = ((112, 190, 222), (18, 128, 184), (0, 96, 144))
SETTINGS_SHADOW = (58, 54, 62)
SETTINGS_GRAY_GRADIENT = ((252, 252, 252), (222, 222, 222), (164, 164, 164))
SETTINGS_RED_GRADIENT = ((252, 88, 24), (245, 55, 0), (210, 38, 0))
SETTINGS_YELLOW_GRADIENT = ((252, 211, 28), (246, 198, 0), (232, 158, 0))
TRACK_BLUE_GRADIENT = ((88, 126, 190), (38, 72, 145), (18, 45, 112))
TRACK_PINK_GRADIENT = ((248, 104, 132), (240, 65, 96), (222, 34, 70))
BUBBLE_BLUE = (49, 113, 244)
LOGO_GREEN = (22, 143, 78)
LOGO_TILE_GREEN = (119, 205, 143)

# Script row geometry, measured against script-decoded.txt lines 1625-1973.
SETTINGS_STRIP_SPECS = {
    "sys_sp07.jpg": {"y": 235, "height": 26, "texts": ("Fullscreen", "Windowed")},
    "sys_sp08.jpg": {"y": 261, "height": 25, "texts": ("Read Only", "All Text")},
    "sys_sp09.jpg": {"y": 286, "height": 25, "texts": ("On", "Off")},
    "sys_sp10.jpg": {"y": 311, "height": 25, "texts": ("On", "Off")},
    "sys_sp11.jpg": {"y": 336, "height": 25, "texts": ("Continue", "Cancel")},
    "sys_sp12.jpg": {"y": 387, "height": 24, "texts": ("Left Click", "Right Click")},
    "sys_sp13.jpg": {"y": 411, "height": 25, "texts": ("Enabled", "Disabled")},
}

SETTINGS_VALUE_ROWS = [
    # row key, y center, left text, right text
    ("auto_mode", 199.5, "ON", "OFF"),
    ("screen_mode", 248.0, "Fullscreen", "Windowed"),
    ("skip_mode", 273.5, "Read Only", "All Text"),
    ("voice_cut", 298.5, "On", "Off"),
    ("transition", 323.5, "On", "Off"),
    ("auto_after_choices", 348.5, "Continue", "Cancel"),
    ("spacebar", 399.0, "Left Click", "Right Click"),
    ("minimize", 423.5, "Enabled", "Disabled"),
]

TRACKS = [
    "Beyond the Rainbow (short ver.)",
    "New Days",
    "Banquet",
    "Townscape",
    "Bountiful Land",
    "Bonds of the Battlefield",
    "Sepia Tears",
    "Budding",
    "The Great Tree",
    "Beyond the Starry Sky",
    "Lost in the Moment",
    "Side by Side",
    "Footsteps in the Dark Night",
    "Light of Silence",
    "Projection Toward the Truth",
    "The Long Journey",
    "Grand Destiny",
    "Beyond the Rainbow",
]

TRACK_ROW_CENTERS = [
    50.0, 80.0, 110.0, 140.0, 170.0, 198.0,
    228.0, 258.0, 288.0, 318.0, 348.0, 376.0,
    406.0, 436.0, 466.0, 496.0, 526.0, 554.0,
]

BUBBLE_TEXTS = {
    "sound_rap02.jpg": "Restart the song from the beginning.",
    "sound_rap03.jpg": "Stop playback.",
    "sound_rap04.jpg": "Return to the title screen.",
    "sound_rap05.jpg": "Bye-bye!",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_opaque_jpeg(image: Image.Image, path: Path) -> None:
    """Save an opaque :c replacement with edge-safe 4:4:4 JPEG settings."""

    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(path, format="JPEG", quality=95, subsampling=0, optimize=True)


def binary_dilate(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius <= 0:
        return mask.astype(bool)
    im = Image.fromarray((mask.astype(np.uint8) * 255), "L")
    im = im.filter(ImageFilter.MaxFilter(radius * 2 + 1))
    return np.asarray(im) > 0


def selective_expand(core: np.ndarray, allowed: np.ndarray, steps: int) -> np.ndarray:
    """Expand a colored text core only into likely outline/shadow pixels."""

    mask = core.astype(bool).copy()
    for _ in range(max(0, steps)):
        mask |= binary_dilate(mask, 1) & allowed & ~mask
    return mask


def inpaint_masked_box(
    image: Image.Image,
    mask: np.ndarray,
    box: tuple[int, int, int, int],
    smooth_passes: int = 20,
) -> int:
    """Inpaint ``mask`` inside one crop box and paste the crop back."""

    x0, y0, x1, y1 = box
    submask = mask[y0:y1, x0:x1]
    count = int(submask.sum())
    if not count:
        return 0
    crop = image.crop(box)
    mask_img = Image.fromarray((submask.astype(np.uint8) * 255), "L")
    repaired = inpaint_diffusion(crop, mask_img, max_iterations=240, smooth_passes=smooth_passes)
    image.paste(repaired, box)
    return count


def text_position_for_left_center(
    font,
    text: str,
    left_x: float,
    center_y: float,
    stroke_width: int = 0,
) -> tuple[int, int]:
    """Draw position placing the visual bbox left/center at the target."""

    x0, y0, x1, y1 = text_bbox(font, text, stroke_width)
    return int(round(left_x - x0)), int(round(center_y - (y0 + y1) / 2.0))


def text_position_for_right_center(
    font,
    text: str,
    right_x: float,
    center_y: float,
    stroke_width: int = 0,
) -> tuple[int, int]:
    """Draw position placing the visual bbox right/center at the target."""

    x0, y0, x1, y1 = text_bbox(font, text, stroke_width)
    return int(round(right_x - x1)), int(round(center_y - (y0 + y1) / 2.0))


def _draw_shadowed_shape(
    base: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    outer_fill: tuple[int, int, int],
    outer_stroke: int,
    shadow_fill: tuple[int, int, int],
    shadow_offset: tuple[int, int] = (2, 2),
    shadow_alpha: int = 112,
) -> None:
    """Composite a soft offset silhouette shadow into an opaque RGB image."""

    rgba = base.convert("RGBA")
    shadow = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(shadow)
    sx, sy = xy[0] + shadow_offset[0], xy[1] + shadow_offset[1]
    rgba_fill = (*shadow_fill, shadow_alpha)
    draw.text((sx, sy), text, font=font, fill=rgba_fill, stroke_width=outer_stroke, stroke_fill=rgba_fill)
    shadow = shadow.filter(ImageFilter.GaussianBlur(0.55))
    rgba.alpha_composite(shadow)
    base.paste(rgba.convert("RGB"), (0, 0))


def _composite_text_fill(
    base: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    fill: tuple[int, int, int] | None = None,
    gradient: tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]] | None = None,
) -> None:
    """Draw antialiased solid or vertical-gradient glyph interiors."""

    mask = Image.new("L", base.size, 0)
    ImageDraw.Draw(mask).text(xy, text, font=font, fill=255)
    bbox = mask.getbbox()
    if not bbox:
        return
    x0, y0, x1, y1 = bbox
    width, height = x1 - x0, y1 - y0
    if gradient is not None:
        top, mid, bottom = gradient
        grad = np.zeros((height, width, 3), dtype=np.uint8)
        for yy in range(height):
            t = yy / max(1, height - 1)
            if t < 0.52:
                local = t / 0.52
                color = [round(top[c] * (1 - local) + mid[c] * local) for c in range(3)]
            else:
                local = (t - 0.52) / 0.48
                color = [round(mid[c] * (1 - local) + bottom[c] * local) for c in range(3)]
            grad[yy, :, :] = color
        fill_img = Image.fromarray(grad, "RGB")
    else:
        fill_img = Image.new("RGB", (width, height), fill or WHITE)
    base_crop = base.crop((x0, y0, x1, y1)).convert("RGB")
    mask_crop = mask.crop((x0, y0, x1, y1))
    merged = Image.composite(fill_img, base_crop, mask_crop)
    base.paste(merged, (x0, y0))


def draw_styled_text_at(
    base: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    outer_fill: tuple[int, int, int],
    outer_stroke: int = 2,
    shadow_fill: tuple[int, int, int] = SETTINGS_SHADOW,
    inner_white_stroke: int = 1,
    fill: tuple[int, int, int] | None = None,
    gradient: tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]] | None = None,
    shadow_alpha: int = 112,
) -> dict:
    """Draw the period-style shadow/outline/gradient text used in this batch."""

    _draw_shadowed_shape(
        base, xy, text, font, outer_fill, outer_stroke, shadow_fill,
        shadow_alpha=shadow_alpha,
    )
    draw = ImageDraw.Draw(base)
    draw.text(xy, text, font=font, fill=outer_fill, stroke_width=outer_stroke, stroke_fill=outer_fill)
    if inner_white_stroke:
        draw.text(xy, text, font=font, fill=WHITE, stroke_width=inner_white_stroke, stroke_fill=WHITE)
    _composite_text_fill(base, xy, text, font, fill=fill, gradient=gradient)
    return {"text": text, "xy": list(xy), "outer_stroke": outer_stroke, "inner_white_stroke": inner_white_stroke}


def draw_centered_styled_text(
    base: Image.Image,
    center: tuple[float, float],
    text: str,
    font,
    **style,
) -> dict:
    outer_stroke = style.get("outer_stroke", 2)
    xy = text_position_for_center(font, text, center[0], center[1], outer_stroke)
    result = draw_styled_text_at(base, xy, text, font, **style)
    result["center"] = list(center)
    return result


def parchment_texture(
    size: tuple[int, int],
    seed: int,
    top: tuple[int, int, int] = (230, 207, 190),
    bottom: tuple[int, int, int] = (214, 188, 172),
    noise_scale: float = 1.0,
) -> Image.Image:
    """Create a deterministic fine-grained warm parchment surface."""

    width, height = size
    rng = np.random.default_rng(seed)
    arr = np.zeros((height, width, 3), dtype=np.float32)
    yy = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    for c in range(3):
        arr[:, :, c] = top[c] * (1.0 - yy) + bottom[c] * yy
    # Broad paper unevenness, diagonal fiber, fine JPEG-like grain, and sparse
    # mineral flecks.  The amplitudes are deliberately small so text remains clear.
    arr += (2.8 * np.sin((xx * 2.1 + yy * 0.8) * math.pi))[:, :, None]
    arr += (1.8 * np.sin((xx * 9.0 - yy * 4.0) * math.pi))[:, :, None]
    arr += rng.normal(0.0, 2.5 * noise_scale, (height, width, 3)).astype(np.float32)
    dark = rng.random((height, width, 1)) < 0.018
    light = rng.random((height, width, 1)) < 0.014
    arr += dark * np.array([-12.0, -9.0, -8.0], dtype=np.float32)
    arr += light * np.array([8.0, 7.0, 6.0], dtype=np.float32)
    return Image.fromarray(np.clip(np.rint(arr), 0, 255).astype(np.uint8), "RGB")


def feathered_rectangle_mask(size: tuple[int, int], feather: int = 3, radius: int = 0) -> Image.Image:
    width, height = size
    scale = 4
    mask = Image.new("L", (width * scale, height * scale), 0)
    draw = ImageDraw.Draw(mask)
    box = (0, 0, width * scale - 1, height * scale - 1)
    if radius:
        draw.rounded_rectangle(box, radius=radius * scale, fill=255)
    else:
        draw.rectangle(box, fill=255)
    mask = mask.resize((width, height), Image.Resampling.LANCZOS)
    if feather:
        mask = mask.filter(ImageFilter.GaussianBlur(feather / 2.0))
    return mask


def paste_texture_panel(
    image: Image.Image,
    box: tuple[int, int, int, int],
    seed: int,
    top=(230, 207, 190),
    bottom=(214, 188, 172),
    feather: int = 2,
    radius: int = 0,
    border: bool = False,
) -> dict:
    """Paste a rebuilt parchment panel into an opaque image."""

    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    panel = parchment_texture((width, height), seed, top, bottom)
    if border:
        draw = ImageDraw.Draw(panel)
        draw.rounded_rectangle((1, 1, width - 2, height - 2), radius=max(3, radius), fill=None, outline=(100, 70, 48), width=2)
        draw.rounded_rectangle((3, 3, width - 4, height - 4), radius=max(2, radius - 1), fill=None, outline=(245, 224, 204), width=1)
    mask = feathered_rectangle_mask((width, height), feather, radius)
    image.paste(panel, (x0, y0), mask)
    return {"box": list(box), "seed": seed, "top": top, "bottom": bottom, "feather": feather, "radius": radius, "border": border}


def copy_rect_with_feather(
    target: Image.Image,
    source: Image.Image,
    box: tuple[int, int, int, int],
    feather: int = 1,
) -> None:
    """Copy a small runtime-chrome rectangle back over a rebuilt panel."""

    x0, y0, x1, y1 = box
    crop = source.crop(box).convert("RGB")
    mask = feathered_rectangle_mask((x1 - x0, y1 - y0), feather, 0)
    target.paste(crop, (x0, y0), mask)


def brick_texture(size: tuple[int, int], seed: int) -> Image.Image:
    """Procedurally reproduce the small pink brick wall used by system menus."""

    width, height = size
    rng = np.random.default_rng(seed)
    arr = np.zeros((height, width, 3), dtype=np.float32)
    arr[:, :] = np.array((216, 154, 144), dtype=np.float32)
    arr += rng.normal(0.0, 4.0, (height, width, 3)).astype(np.float32)
    speckle = rng.random((height, width, 1))
    arr += (speckle < 0.030) * np.array([-18.0, -13.0, -11.0], dtype=np.float32)
    arr += (speckle > 0.982) * np.array([9.0, 7.0, 6.0], dtype=np.float32)

    # Two courses repeat every 20 vertical pixels.  Mortar is intentionally
    # slightly irregular rather than a flat black grid.
    for y in range(height):
        phase = y % 20
        if phase in (9, 19):
            arr[y, :, :] = np.array((82, 59, 55), dtype=np.float32) + rng.normal(0, 2, (width, 3))
        elif phase in (0, 10):
            arr[y, :, :] = arr[y, :, :] * 0.18 + np.array((228, 194, 188), dtype=np.float32) * 0.82
        course = 0 if phase < 10 else 1
        offset = 0 if course == 0 else 16
        for x in range((offset + 14) % 32, width, 32):
            arr[y, x, :] = arr[y, x, :] * 0.15 + np.array((82, 59, 55), dtype=np.float32) * 0.85
    return Image.fromarray(np.clip(np.rint(arr), 0, 255).astype(np.uint8), "RGB")


def paste_brick_patch(image: Image.Image, box: tuple[int, int, int, int], seed: int, feather: int = 2) -> dict:
    x0, y0, x1, y1 = box
    patch = brick_texture((x1 - x0, y1 - y0), seed)
    mask = feathered_rectangle_mask((x1 - x0, y1 - y0), feather, 0)
    image.paste(patch, (x0, y0), mask)
    # Soft contact shading gives the rectangles the same raised-button weight
    # as the source wall without altering runtime hitboxes.
    arr = np.asarray(image).copy()
    for yy in (y0, y0 + 1):
        if 0 <= yy < arr.shape[0]:
            arr[yy, x0:x1] = np.rint(arr[yy, x0:x1] * 0.76 + np.array((70, 45, 42)) * 0.24).astype(np.uint8)
    if 0 <= y1 - 1 < arr.shape[0]:
        arr[y1 - 1, x0:x1] = np.rint(arr[y1 - 1, x0:x1] * 0.70 + np.array((70, 45, 42)) * 0.30).astype(np.uint8)
    image.paste(Image.fromarray(arr, "RGB"), (0, 0))
    return {"box": list(box), "seed": seed, "recipe": "procedural two-course pink brick with feathered edges"}


def draw_logo_subtitle_ribbon(
    image: Image.Image,
    box: tuple[int, int, int, int],
    font,
    text: str = "One Thousand and One Nights at the Rolling Apple",
    seam_pitch: int = 18,
) -> dict:
    """Replace the Japanese character-tile subtitle with a segmented green ribbon.

    The source subtitle is made of opaque green character tiles, so there is no
    usable background beneath it.  A segmented ribbon preserves the logo's green
    tile identity while providing enough continuous room for the locked English
    subtitle.  This deliberate adaptation is recorded in the render report.
    """

    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0
    ribbon = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ribbon)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=max(3, height // 5), fill=(*LOGO_TILE_GREEN, 255), outline=(245, 255, 245, 255), width=2)
    # Subtle vertical seams evoke the original individual character tiles.
    for x in range(seam_pitch, width, seam_pitch):
        draw.line((x, 3, x, height - 4), fill=(73, 166, 99, 140), width=1)
    image_rgba = image.convert("RGBA")
    image_rgba.alpha_composite(ribbon, (x0, y0))
    image.paste(image_rgba.convert("RGB"), (0, 0))

    draw_image = ImageDraw.Draw(image)
    xy = text_position_for_center(font, text, (x0 + x1) / 2.0, (y0 + y1) / 2.0 + 0.2, 1)
    draw_image.text(xy, text, font=font, fill=LOGO_GREEN, stroke_width=1, stroke_fill=(245, 255, 245))
    return {
        "text": text,
        "box": list(box),
        "xy": list(xy),
        "font_size": getattr(font, "size", None),
        "recipe": "opaque segmented green ribbon replacing per-character Japanese tiles",
    }


def draw_settings_bullet_rings(image: Image.Image) -> list[dict]:
    """Redraw the small blue/white bullet rings without copying glyph fragments.

    The original bullets end at x48 while the Japanese labels begin around x54.
    Copying a wider "clean" bullet strip therefore carried blue fragments of the
    old text into the rebuilt panel.  These rings are simple interface chrome:
    a white outer keyline, saturated blue ring, and a parchment-colored center
    that remains transparent so the new panel grain shows through.
    """

    centers = [49, 74, 99, 124, 149, 199, 249, 274, 299, 324, 349, 399, 424]
    reports = []
    scale = 4
    for cy in centers:
        tile = Image.new("RGBA", (20 * scale, 20 * scale), (0, 0, 0, 0))
        draw = ImageDraw.Draw(tile)
        draw.ellipse((2 * scale, 2 * scale, 18 * scale, 18 * scale), fill=(252, 255, 252, 255))
        draw.ellipse((4 * scale, 4 * scale, 16 * scale, 16 * scale), fill=(0, 112, 160, 255))
        alpha = Image.new("L", tile.size, 0)
        alpha_draw = ImageDraw.Draw(alpha)
        alpha_draw.ellipse((2 * scale, 2 * scale, 18 * scale, 18 * scale), fill=255)
        alpha_draw.ellipse((7 * scale, 7 * scale, 13 * scale, 13 * scale), fill=0)
        tile.putalpha(alpha)
        tile = tile.resize((20, 20), Image.Resampling.LANCZOS)
        image.paste(tile, (33, cy - 10), tile)
        reports.append({"center": [43, cy], "recipe": "antialiased white/blue ring with transparent center"})
    return reports


def build_settings_clean_base(original: Image.Image, variant_seed: int) -> tuple[Image.Image, dict]:
    """Rebuild the large settings parchment control panel without any text."""

    image = original.copy()
    panel_report = paste_texture_panel(
        image,
        (29, 30, 553, 443),
        seed=7200,
        top=(231, 208, 191),
        bottom=(214, 188, 172),
        feather=2,
        radius=0,
    )

    # Restore functional chrome that is part of the background rather than the
    # dynamic strips.  These rectangles contain no Japanese lettering: slider
    # tick wells, slash separators, and the horizontal section rules.  The
    # bullet rings are redrawn instead of copied because the original labels
    # begin only a few pixels to their right.
    chrome_rects = [
        ("slider_ticks", (345, 30, 480, 165)),
        ("slash_separators", (402, 180, 434, 443)),
        ("rule_top", (29, 174, 553, 181)),
        ("rule_middle", (29, 226, 553, 233)),
        ("rule_lower", (29, 372, 553, 379)),
    ]
    for _name, rect in chrome_rects:
        copy_rect_with_feather(image, original, rect, feather=1)
    bullet_report = draw_settings_bullet_rings(image)

    # Rebuild brick areas behind the right-side heading and three baked menu
    # buttons.  These are deliberately opaque interface chrome patches, not
    # inpainting guesses over the old Japanese glyphs.
    brick_reports = [
        paste_brick_patch(image, (584, 31, 762, 88), seed=8100, feather=2),
        paste_brick_patch(image, (595, 124, 746, 157), seed=8110, feather=2),
        paste_brick_patch(image, (595, 164, 746, 197), seed=8120, feather=2),
        paste_brick_patch(image, (595, 204, 746, 237), seed=8130, feather=2),
    ]

    # Clean the black Japanese help text inside the white speech bubble.  The
    # measured interior is pure white, so a small feathered white interior
    # patch is cleaner and more reliable than diffusion here.  The border and
    # tail remain completely untouched.
    help_box = (604, 306, 714, 350)
    hx0, hy0, hx1, hy1 = help_box
    white_patch = Image.new("RGB", (hx1 - hx0, hy1 - hy0), (255, 255, 255))
    white_mask = feathered_rectangle_mask((hx1 - hx0, hy1 - hy0), feather=1, radius=10)
    image.paste(white_patch, (hx0, hy0), white_mask)
    repaired_pixels = (hx1 - hx0) * (hy1 - hy0)

    return image, {
        "panel": panel_report,
        "chrome_copies": [{"name": name, "box": list(rect)} for name, rect in chrome_rects],
        "bullet_rings": bullet_report,
        "brick": brick_reports,
        "help_bubble": {
            "box": list(help_box),
            "inpainted_pixels": repaired_pixels,
            "recipe": "feathered pure-white rounded interior patch; border and tail preserved",
        },
    }


def draw_settings_labels(image: Image.Image, book: FontBook, hover: bool) -> dict:
    """Draw all baked settings-screen text over the rebuilt clean base."""

    report = {"row_labels": [], "slider_endpoints": [], "option_values": [], "right_menu": [], "heading": None, "help": [], "logo_subtitle": None}
    label_font = book.font("ui_bold", 18)
    endpoint_font = book.font("ui_bold", 18)
    value_font = book.font("ui_bold", 19)
    heading_font = book.font("ui_bold", 30)
    menu_font = book.font("ui_bold", 19)

    row_labels = [
        ("Text Speed", 49.0),
        ("Auto Mode Speed", 74.0),
        ("BGM Volume", 99.0),
        ("Voice Volume", 124.0),
        ("Sound Effects Volume", 149.0),
        ("Auto Mode", 199.5),
        ("Screen Mode", 249.0),
        ("Skip Mode", 274.0),
        ("Cut Voice on Click", 299.0),
        ("Transition Effects", 324.0),
        ("Auto Mode After Choices", 349.0),
        ("Spacebar Action", 399.0),
        ("Minimize Key (Esc)", 424.0),
    ]
    for text, cy in row_labels:
        xy = text_position_for_left_center(label_font, text, 68.0, cy, 2)
        item = draw_styled_text_at(
            image, xy, text, label_font,
            outer_fill=SETTINGS_BLUE_OUTER,
            outer_stroke=2,
            shadow_fill=SETTINGS_SHADOW,
            inner_white_stroke=1,
            gradient=SETTINGS_BLUE_GRADIENT,
            shadow_alpha=92,
        )
        item.update({"left": 68.0, "center_y": cy, "font_family": "ui_bold", "font_size": 18})
        report["row_labels"].append(item)

    endpoint_rows = [49.0, 74.0, 99.0, 124.0, 149.0]
    for row, cy in enumerate(endpoint_rows):
        left_text = "Slow" if row < 2 else "Mute"
        right_text = "Fast" if row < 2 else "Max"
        for text, cx in [(left_text, 315.0), (right_text, 517.0)]:
            item = draw_centered_styled_text(
                image, (cx, cy), text, endpoint_font,
                outer_fill=SETTINGS_BLUE_OUTER,
                outer_stroke=2,
                shadow_fill=SETTINGS_SHADOW,
                inner_white_stroke=1,
                gradient=SETTINGS_BLUE_GRADIENT,
                shadow_alpha=92,
            )
            item.update({"font_family": "ui_bold", "font_size": 18})
            report["slider_endpoints"].append(item)

    value_gradient = SETTINGS_RED_GRADIENT if hover else SETTINGS_GRAY_GRADIENT
    value_outer = (130, 45, 30) if hover else (90, 90, 90)
    for _key, cy, left_text, right_text in SETTINGS_VALUE_ROWS:
        for text, left_x, side in [(left_text, 294.0, "left"), (right_text, 439.0, "right")]:
            xy = text_position_for_left_center(value_font, text, left_x, cy, 2)
            item = draw_styled_text_at(
                image, xy, text, value_font,
                outer_fill=value_outer,
                outer_stroke=2,
                shadow_fill=(70, 55, 50) if not hover else (85, 30, 20),
                inner_white_stroke=1,
                gradient=value_gradient,
                shadow_alpha=100,
            )
            item.update({"side": side, "row": _key, "font_family": "ui_bold", "font_size": 19})
            report["option_values"].append(item)

    report["heading"] = draw_centered_styled_text(
        image, (673.0, 59.0), "System", heading_font,
        outer_fill=SETTINGS_BLUE_OUTER,
        outer_stroke=3,
        shadow_fill=(55, 45, 48),
        inner_white_stroke=1,
        gradient=SETTINGS_BLUE_GRADIENT,
        shadow_alpha=118,
    )
    report["heading"].update({"font_family": "ui_bold", "font_size": 30})

    menu_fill = SETTINGS_YELLOW_GRADIENT if hover else SETTINGS_BLUE_GRADIENT
    for text, cy in [("Back to Game", 140.5), ("Back to Title", 180.5), ("Exit Game", 220.5)]:
        item = draw_centered_styled_text(
            image, (670.5, cy), text, menu_font,
            outer_fill=SETTINGS_BLUE_OUTER,
            outer_stroke=2,
            shadow_fill=(55, 45, 48),
            inner_white_stroke=1,
            gradient=menu_fill,
            shadow_alpha=112,
        )
        item.update({"font_family": "ui_bold", "font_size": 19})
        report["right_menu"].append(item)

    help_font = book.font("small_regular", 10)
    help_lines = ["Press F12 to see", "a list of handy", "shortcuts."]
    draw = ImageDraw.Draw(image)
    for line, cy in zip(help_lines, (318.0, 330.0, 342.0)):
        x0, y0, x1, y1 = text_bbox(help_font, line, 0)
        x = int(round(658.0 - (x0 + x1) / 2.0))
        y = int(round(cy - (y0 + y1) / 2.0))
        draw.text((x, y), line, font=help_font, fill=(38, 38, 38))
        report["help"].append({"text": line, "xy": [x, y], "font_family": "small_regular", "font_size": 10})

    subtitle_font = book.font("compact_bold", 16)
    report["logo_subtitle"] = draw_logo_subtitle_ribbon(
        image, (98, 528, 598, 560), subtitle_font, seam_pitch=18,
    )
    report["logo_subtitle"]["font_family"] = "compact_bold"
    return report


def render_settings_background(source: Path, output: Path, book: FontBook) -> dict:
    filename = source.name
    hover = filename == "sys_back_red.jpg"
    original = Image.open(source).convert("RGB")
    clean, restoration = build_settings_clean_base(original, variant_seed=7200)
    image = clean.copy()
    text_report = draw_settings_labels(image, book, hover)
    save_opaque_jpeg(image, output)
    return {
        "file": filename,
        "script_tag": ":c opaque full-screen settings background",
        "button_definition_hover_source": hover,
        "source_size": list(original.size),
        "output_size": list(image.size),
        "output_sha256": sha256(output),
        "restoration": restoration,
        "text": text_report,
    }


def render_settings_strips(
    source_dir: Path,
    output_dir: Path,
    clean_background: Image.Image,
    book: FontBook,
) -> dict:
    """Render all seven two-cell option strips from the seamless clean panel crop."""

    font = book.font("ui_bold", 19)
    files = {}
    x0 = 289
    cell_w = 262
    for filename in SETTINGS_STRIP_FILES:
        spec = SETTINGS_STRIP_SPECS[filename]
        y0 = spec["y"]
        height = spec["height"]
        crop = clean_background.crop((x0, y0, x0 + cell_w, y0 + height)).convert("RGB")
        strip = Image.new("RGB", (cell_w * 2, height))
        strip.paste(crop, (0, 0))
        strip.paste(crop, (cell_w, 0))

        left_text, right_text = spec["texts"]
        center_y = height / 2.0
        text_report = []
        for cell in range(2):
            for side, text, left in [("left", left_text, 5.0), ("right", right_text, 150.0)]:
                active = (cell == 0 and side == "left") or (cell == 1 and side == "right")
                gradient = SETTINGS_YELLOW_GRADIENT if active else SETTINGS_GRAY_GRADIENT
                outer = (115, 83, 0) if active else (90, 90, 90)
                xy = text_position_for_left_center(font, text, left, center_y, 2)
                # Offset into the destination cell.
                xy = (xy[0] + cell * cell_w, xy[1])
                item = draw_styled_text_at(
                    strip, xy, text, font,
                    outer_fill=outer,
                    outer_stroke=2,
                    shadow_fill=(67, 55, 45),
                    inner_white_stroke=1,
                    gradient=gradient,
                    shadow_alpha=105,
                )
                item.update({"cell": cell, "side": side, "active": active, "font_family": "ui_bold", "font_size": 19})
                text_report.append(item)

        source_path = source_dir / filename
        output_path = output_dir / filename
        save_opaque_jpeg(strip, output_path)
        files[filename] = {
            "file": filename,
            "script_tag": ":c/2,0,3 opaque static horizontal two-cell strip",
            "cell_width": cell_w,
            "cell_order": "cell 0 left-active/right-inactive; cell 1 left-inactive/right-active",
            "source_size": list(Image.open(source_path).size),
            "output_size": list(strip.size),
            "output_sha256": sha256(output_path),
            "base_crop": [x0, y0, x0 + cell_w, y0 + height],
            "texts": text_report,
        }
    return files


def draw_tracklist_panel(image: Image.Image, book: FontBook, unlocked: bool, hover: bool) -> dict:
    """Rebuild and populate the left sound-mode tracklist panel."""

    panel = paste_texture_panel(
        image,
        (25, 24, 274, 579),
        seed=9300,
        top=(235, 213, 192),
        bottom=(219, 190, 166),
        feather=1,
        radius=7,
        border=True,
    )
    number_font = book.font("narrow_bold", 16)
    # English word spaces need room to survive the heavy white keyline.  The
    # baked bitmap text therefore uses visually doubled spaces; this is purely
    # a typesetting adjustment, not a wording change.  Corbel Bold 14 keeps the
    # long titles inside the 220-pixel scripted column while remaining close
    # to the original row height.
    title_font = book.font("narrow_bold", 14)
    title_font_first = book.font("narrow_bold", 12)
    count = 18 if unlocked else 16
    gradient = TRACK_PINK_GRADIENT if hover else TRACK_BLUE_GRADIENT
    outer = (145, 35, 72) if hover else (24, 58, 129)
    shadow = (55, 45, 75) if not hover else (90, 35, 55)
    rows = []
    for index in range(count):
        cy = TRACK_ROW_CENTERS[index]
        number = f"{index + 1}."
        xy = text_position_for_right_center(number_font, number, 68.0, cy, 2)
        number_report = draw_styled_text_at(
            image, xy, number, number_font,
            outer_fill=outer,
            outer_stroke=2,
            shadow_fill=shadow,
            inner_white_stroke=1,
            gradient=gradient,
            shadow_alpha=100,
        )
        title = TRACKS[index]
        # Only the parenthesized first title needs a smaller size when its
        # spaces are widened.  All other rows share one consistent size.
        use_font = title_font_first if index == 0 else title_font
        display_title = title.replace(" ", "  ")
        xy = text_position_for_left_center(use_font, display_title, 80.0, cy, 2)
        title_report = draw_styled_text_at(
            image, xy, display_title, use_font,
            outer_fill=outer,
            outer_stroke=2,
            shadow_fill=shadow,
            inner_white_stroke=1,
            gradient=gradient,
            shadow_alpha=100,
        )
        rows.append({
            "index": index + 1,
            "center_y": cy,
            "number": number_report,
            "title": title_report,
            "font_family": "narrow_bold",
            "font_size": getattr(use_font, "size", None),
            "logical_title": title,
            "typesetting": "visually doubled inter-word spaces for keyline legibility",
        })
    return {"panel": panel, "rows": rows, "track_count": count, "hover_colors": hover}


def restore_music_heading(image: Image.Image) -> dict:
    """Remove the baked Japanese heading in preparation for English text."""

    arr = np.asarray(image.convert("RGB")).astype(np.int16)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    core = (b > 180) & (g > 100) & (r < 130) & ((b - r) > 75)
    allowed = ((r > 165) & (g > 165) & (b > 165)) | ((b > 100) & (b > r + 20) & (r < 165)) | ((r < 120) & (g < 140) & (b < 170))
    region = np.zeros(core.shape, dtype=bool)
    region[108:152, 625:778] = True
    mask = selective_expand(core & region, allowed, 3) & region
    count = inpaint_masked_box(image, mask, (620, 105, 782, 155), smooth_passes=18)
    return {"box": [620, 105, 782, 155], "inpainted_pixels": count, "recipe": "selective cyan-glyph expansion plus diffusion; mostly covered by English heading"}


def restore_music_instruction_bubble(image: Image.Image) -> dict:
    """Remove the baked blue Japanese instruction inside the speech bubble."""

    arr = np.asarray(image.convert("RGB")).astype(np.int16)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    core = (b > 150) & (r < 145) & (g < 175) & ((b - r) > 65)
    allowed = ((r > 165) & (g > 165) & (b > 165)) | ((b > 110) & (b > r + 25) & (r < 180))
    region = np.zeros(core.shape, dtype=bool)
    region[176:210, 305:538] = True
    mask = selective_expand(core & region, allowed, 2) & region
    count = inpaint_masked_box(image, mask, (300, 170, 545, 214), smooth_passes=12)
    return {"box": [300, 170, 545, 214], "inpainted_pixels": count, "recipe": "selective blue-glyph diffusion inside flat bubble interior"}


def draw_bubble_text_centered(
    image: Image.Image,
    center: tuple[float, float],
    text: str,
    font,
) -> dict:
    xy = text_position_for_center(font, text, center[0], center[1], 0)
    ImageDraw.Draw(image).text(xy, text, font=font, fill=BUBBLE_BLUE)
    return {"text": text, "xy": list(xy), "center": list(center), "font_size": getattr(font, "size", None)}


def render_sound_track_screen(source: Path, output: Path, book: FontBook) -> dict:
    filename = source.name
    unlocked = filename in ("sound1_2.jpg", "sound2.jpg")
    hover = filename == "sound2.jpg"
    original = Image.open(source).convert("RGB")
    image = original.copy()

    tracklist = draw_tracklist_panel(image, book, unlocked=unlocked, hover=hover)
    heading_restore = restore_music_heading(image)
    heading_font = book.font("ui_bold", 24)
    heading = draw_centered_styled_text(
        image, (704.0, 129.5), "Music Mode", heading_font,
        outer_fill=(0, 112, 190),
        outer_stroke=2,
        shadow_fill=(40, 55, 92),
        inner_white_stroke=1,
        gradient=((105, 215, 250), (20, 165, 238), (0, 118, 220)),
        shadow_alpha=105,
    )
    heading.update({"font_family": "ui_bold", "font_size": 24})

    instruction = None
    instruction_restore = None
    if not hover:
        instruction_restore = restore_music_instruction_bubble(image)
        instruction_font = book.font("compact_bold", 18)
        instruction = draw_bubble_text_centered(image, (421.0, 194.5), "Click a track title.", instruction_font)
        instruction["font_family"] = "compact_bold"

    subtitle_font = book.font("compact_bold", 11)
    subtitle = draw_logo_subtitle_ribbon(
        image, (350, 78, 655, 106), subtitle_font, seam_pitch=12,
    )
    subtitle["font_family"] = "compact_bold"

    save_opaque_jpeg(image, output)
    return {
        "file": filename,
        "script_tag": ":c opaque full-screen music-mode background" if not hover else "btndef hover source image (opaque JPEG)",
        "unlocked_tracklist": unlocked,
        "button_definition_hover_source": hover,
        "source_size": list(original.size),
        "output_size": list(image.size),
        "output_sha256": sha256(output),
        "tracklist": tracklist,
        "heading_restore": heading_restore,
        "heading": heading,
        "instruction_restore": instruction_restore,
        "instruction": instruction,
        "logo_subtitle": subtitle,
        "unchanged_english": "Composer's comment was already English and is intentionally preserved.",
    }


def restore_bubble_file_text(image: Image.Image) -> dict:
    """Remove blue Japanese text from one 265x95 speech-bubble sprite crop."""

    arr = np.asarray(image.convert("RGB")).astype(np.int16)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    core = (b > 150) & (r < 145) & (g < 175) & ((b - r) > 65)
    allowed = ((r > 165) & (g > 165) & (b > 165)) | ((b > 110) & (b > r + 25) & (r < 180))
    region = np.zeros(core.shape, dtype=bool)
    region[17:55, 10:255] = True
    mask = selective_expand(core & region, allowed, 2) & region
    count = inpaint_masked_box(image, mask, (8, 15, 257, 58), smooth_passes=12)
    return {"box": [8, 15, 257, 58], "inpainted_pixels": count, "recipe": "selective blue-glyph diffusion inside flat bubble interior"}


def render_sound_bubble(source: Path, output: Path, book: FontBook) -> dict:
    filename = source.name
    original = Image.open(source).convert("RGB")
    image = original.copy()
    restoration = restore_bubble_file_text(image)
    font = book.font("compact_bold", 17)
    # The long restart instruction is the only one needing a one-step reduction.
    if filename == "sound_rap02.jpg":
        font = book.font("compact_bold", 14)
    elif filename == "sound_rap04.jpg":
        font = book.font("compact_bold", 15)
    text_report = draw_bubble_text_centered(image, (132.5, 35.5), BUBBLE_TEXTS[filename], font)
    text_report["font_family"] = "compact_bold"
    save_opaque_jpeg(image, output)
    return {
        "file": filename,
        "script_tag": ":c opaque speech-bubble sprite crop",
        "source_size": list(original.size),
        "output_size": list(image.size),
        "output_sha256": sha256(output),
        "restoration": restoration,
        "text": text_report,
    }


def render_all(source_dir: Path, output_dir: Path, report_path: Path) -> dict:
    source_dir = Path(source_dir)
    output_dir = Path(output_dir)
    book = FontBook()
    files = {}
    errors = []

    # Build settings backgrounds first.  The normal clean panel crop is then
    # reused for the dynamic strips, guaranteeing that strips sit seamlessly on
    # the settings screen in either cell state.
    settings_results = {}
    clean_normal = None
    for filename in SETTINGS_BACKGROUND_FILES:
        try:
            result = render_settings_background(source_dir / filename, output_dir / filename, book)
            settings_results[filename] = result
            files[filename] = result
            if filename == "sys_back.jpg":
                # Re-run the clean-base construction so the strip base contains
                # parchment and chrome but none of the baked background text.
                original = Image.open(source_dir / filename).convert("RGB")
                clean_normal, _clean_report = build_settings_clean_base(original, variant_seed=7200)
        except Exception as exc:
            files[filename] = {"passed": False, "error": str(exc)}
            errors.append(f"{filename}: {exc}")

    if clean_normal is not None:
        try:
            files.update(render_settings_strips(source_dir, output_dir, clean_normal, book))
        except Exception as exc:
            errors.append(f"settings strips: {exc}")
            for filename in SETTINGS_STRIP_FILES:
                files.setdefault(filename, {"passed": False, "error": str(exc)})

    for filename in SOUND_TRACK_FILES:
        try:
            files[filename] = render_sound_track_screen(source_dir / filename, output_dir / filename, book)
        except Exception as exc:
            files[filename] = {"passed": False, "error": str(exc)}
            errors.append(f"{filename}: {exc}")

    for filename in SOUND_BUBBLE_FILES:
        try:
            files[filename] = render_sound_bubble(source_dir / filename, output_dir / filename, book)
        except Exception as exc:
            files[filename] = {"passed": False, "error": str(exc)}
            errors.append(f"{filename}: {exc}")

    report = {
        "format": "princess-holiday-settingsmusic-render-report-v1",
        "source_dir": str(source_dir),
        "output_dir": str(output_dir),
        "file_count": len(SETTINGSMUSIC_FILES),
        "passed": not errors and len(files) == len(SETTINGSMUSIC_FILES),
        "errors": errors,
        "font_paths": book.describe(),
        "files": files,
        "batch_notes": [
            "All files are opaque :c JPEGs; there are no embedded-alpha mask halves in this batch.",
            "sys_sp07-13 are static horizontal two-cell strips. Each displayed cell is 262 px wide; cell 0 is left-active and cell 1 is right-active.",
            "sys_sp01-05 tick strips, already-English sys_sp06, blank sound_rap01, and icon-only sound_btn01-03 are inventory SKIP files and are not mapped.",
            "The Japanese logo subtitle is replaced with a segmented green ribbon because the original opaque character tiles leave no recoverable background.",
        ],
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--only", help="render just one named file where practical (for iterative QA)")
    args = parser.parse_args()
    if args.only:
        # Iterative single-file path used by QA.  Strip files need the clean base.
        book = FontBook()
        filename = args.only
        if filename in SETTINGS_BACKGROUND_FILES:
            result = render_settings_background(Path(args.source_dir) / filename, Path(args.output_dir) / filename, book)
        elif filename in SETTINGS_STRIP_FILES:
            original = Image.open(Path(args.source_dir) / "sys_back.jpg").convert("RGB")
            clean, _ = build_settings_clean_base(original, variant_seed=7200)
            result = render_settings_strips(Path(args.source_dir), Path(args.output_dir), clean, book)[filename]
        elif filename in SOUND_TRACK_FILES:
            result = render_sound_track_screen(Path(args.source_dir) / filename, Path(args.output_dir) / filename, book)
        elif filename in SOUND_BUBBLE_FILES:
            result = render_sound_bubble(Path(args.source_dir) / filename, Path(args.output_dir) / filename, book)
        else:
            raise SystemExit(f"unknown batch file: {filename}")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    report = render_all(args.source_dir, args.output_dir, args.report)
    print(f"rendered {len(report['files'])} settings/music files; passed={report['passed']}")
    print(f"report: {args.report}")
    if not report["passed"]:
        for error in report["errors"]:
            print("error:", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())