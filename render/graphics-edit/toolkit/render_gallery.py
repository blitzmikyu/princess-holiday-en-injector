"""Render the Princess Holiday CG gallery, scene replay, and night thumbnails.

All 50 files in this batch are opaque ``:c`` JPEGs in the script.  None of
them uses ONScripter's embedded-alpha ``:a`` color/mask layout, so the renderer
must not split them into alpha cells.  It preserves exact dimensions and saves
high-quality 4:4:4 JPEGs while reconstructing only the baked Japanese text.

The restoration is donor-based rather than manual pixel editing:

* CG gallery titles use the matching castle-courtyard background from arc1
  (bg_134.jpg), color-mapped to the gallery screen's cool stone treatment.
* Scene replay header/back labels use the matching hcg_101.jpg artwork from
  arc4, color-mapped to the menu's softened treatment.
* Heroine labels use the pixel-aligned clean crop already present in
  kaisou1.jpg at the sprite's script coordinates (443,212).
* Night thumbnails use their exact full-size scene backgrounds from arc1,
  resized with the measured bicubic 800x600 -> 144x108 pipeline.

Heroine label wording intentionally uses the locked UI nicknames mandated for
this batch (Lettie/Fee/Elle/Rae/Lapis), not the longer full-name proposals in
the older inventory draft.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .editops import inpaint_diffusion
from .textrender import FontBook, WINDOWS_FONTS, text_bbox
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
TRANSLATION_WORK = GRAPHICS_EDIT_ROOT.parent
DEFAULT_SOURCE_DIR = TRANSLATION_WORK / "graphics-extract"
DEFAULT_OUTPUT_DIR = GRAPHICS_EDIT_ROOT / "replacements"
DEFAULT_REPORT = GRAPHICS_EDIT_ROOT / "gallery_render_report.json"
REPO_ROOT = GRAPHICS_EDIT_ROOT  # generalized: repo derivation neutralized
TOOLS_DIR = Path(__file__).resolve().parent
GAME_DATA_DIR = Path(_os.environ["KOTOHAKO_GAME_DIR"])

CG_FILES = [
    *[f"cg_mode{i:02d}.jpg" for i in range(1, 10)],
    *[f"cg_mode{i:02d}b.jpg" for i in range(1, 10)],
]
KAISOU_BG_FILES = ["kaisou1.jpg", "kaisou2.jpg"]
KAISOU_LABEL_FILES = [f"kaisou_mes{i:02d}.jpg" for i in range(1, 18)]
NIGHT_FILES = [f"night_sum{i:02d}.jpg" for i in range(1, 14)]
ALL_FILES = CG_FILES + KAISOU_BG_FILES + KAISOU_LABEL_FILES + NIGHT_FILES

# LOCKED heroine UI names for this batch.  The inventory's older full-name
# proposals are superseded by the central style-guide nickname lock repeated in
# the batch instructions.
REPLAY_LABEL_TEXT = {
    **{f"kaisou_mes{i:02d}.jpg": f"Lettie {i}" for i in range(1, 6)},
    **{f"kaisou_mes{i:02d}.jpg": f"Fee {i - 5}" for i in range(6, 9)},
    **{f"kaisou_mes{i:02d}.jpg": f"Elle {i - 8}" for i in range(9, 12)},
    **{f"kaisou_mes{i:02d}.jpg": f"Rae {i - 11}" for i in range(12, 15)},
    **{f"kaisou_mes{i:02d}.jpg": f"Lapis {i - 14}" for i in range(15, 18)},
}

NIGHT_TEXT = {
    "night_sum01.jpg": "Church",
    "night_sum02.jpg": "Rolling Apple",
    "night_sum03.jpg": "Courtyard",
    "night_sum04.jpg": "Royal Castle",
    "night_sum05.jpg": "Back Alley",
    "night_sum06.jpg": "Forest",
    "night_sum07.jpg": "Lapis's House",
    "night_sum08.jpg": "Shop Interior",
    "night_sum09.jpg": "Park",
    "night_sum10.jpg": "Market",
    "night_sum11.jpg": "Plaza",
    "night_sum12.jpg": "Dormitory",
    "night_sum13.jpg": "My Room",
}

NIGHT_DONORS = {
    "night_sum01.jpg": "bg_073.jpg",
    "night_sum02.jpg": "bg_063.jpg",
    "night_sum03.jpg": "bg_093.jpg",
    "night_sum04.jpg": "bg_133.jpg",
    "night_sum05.jpg": "bg_143.jpg",
    "night_sum06.jpg": "bg_233.jpg",
    "night_sum07.jpg": "bg_363.jpg",
    "night_sum08.jpg": "bg_083.jpg",
    "night_sum09.jpg": "bg_043.jpg",
    "night_sum10.jpg": "bg_033.jpg",
    "night_sum11.jpg": "bg_023.jpg",
    "night_sum12.jpg": "bg_173.jpg",
    "night_sum13.jpg": "bg_183.jpg",
}

WHITE = (255, 255, 255)
SHADOW = (68, 62, 72)
CYAN_TOP = (42, 204, 255)
CYAN_BOTTOM = (0, 126, 228)
BACK_BLUE = (0, 75, 159)
BACK_HOVER_GOLD = (241, 176, 0)
CG_HOVER_CORAL = (255, 108, 80)
CG_HOVER_YELLOW = (255, 254, 157)

_ARCHIVE_CACHE: dict[tuple[Path, str], Image.Image] = {}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_opaque_jpeg(image: Image.Image, path: Path) -> None:
    """Save an opaque :c replacement with crisp 4:4:4 chroma."""

    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(path, format="JPEG", quality=95, subsampling=0, optimize=True)


def read_archive_image(archive_path: Path, entry_name: str) -> Image.Image:
    """Read one image entry from an NSA archive, caching immutable decoded RGB."""

    key = (Path(archive_path), entry_name)
    if key in _ARCHIVE_CACHE:
        return _ARCHIVE_CACHE[key].copy()
    sys.path.insert(0, str(TOOLS_DIR))
    from nsa_repack_ph import parse_nsa_archive  # type: ignore

    archive = parse_nsa_archive(archive_path, nsa_offset=1)
    entry = next(e for e in archive.entries if e.name == entry_name)
    image = Image.open(io.BytesIO(archive.read_entry_data(entry))).convert("RGB")
    _ARCHIVE_CACHE[key] = image
    return image.copy()


def _feather_mask(size: tuple[int, int], feather: int) -> np.ndarray:
    width, height = size
    if feather <= 0:
        return np.ones((height, width), dtype=np.float32)
    alpha = np.ones((height, width), dtype=np.float32)
    for y in range(height):
        for x in range(width):
            d = min(x + 1, y + 1, width - x, height - y)
            alpha[y, x] = min(1.0, d / float(feather + 1))
    return alpha


def paste_donor_patch_feathered(
    target: Image.Image,
    donor_source: Image.Image,
    donor_box: tuple[int, int, int, int],
    target_box: tuple[int, int, int, int],
    feather: int = 2,
) -> None:
    """Paste a same-size donor rectangle with a short edge feather."""

    tx0, ty0, tx1, ty1 = target_box
    width, height = tx1 - tx0, ty1 - ty0
    donor = donor_source.crop(donor_box).convert("RGB")
    if donor.size != (width, height):
        donor = donor.resize((width, height), Image.Resampling.BICUBIC)
    target_crop = target.crop(target_box).convert("RGB")
    alpha = _feather_mask((width, height), feather)[:, :, None]
    merged = (
        np.asarray(donor).astype(np.float32) * alpha
        + np.asarray(target_crop).astype(np.float32) * (1.0 - alpha)
    )
    target.paste(Image.fromarray(np.clip(np.rint(merged), 0, 255).astype(np.uint8), "RGB"), target_box)


def _channel_model(image: Image.Image, coefficients: list[tuple[float, float]], blur_radius: float = 0.0) -> Image.Image:
    arr = np.asarray(image.convert("RGB")).astype(np.float32)
    if blur_radius:
        arr = np.asarray(image.convert("RGB").filter(ImageFilter.GaussianBlur(blur_radius))).astype(np.float32)
    out = np.zeros_like(arr)
    for channel, (scale, offset) in enumerate(coefficients):
        out[:, :, channel] = arr[:, :, channel] * scale + offset
    return Image.fromarray(np.clip(np.rint(out), 0, 255).astype(np.uint8), "RGB")


def build_cg_courtyard_model() -> Image.Image:
    """Color-map the clean overcast castle courtyard into the CG screen treatment."""

    donor = read_archive_image(GAME_DATA_DIR / "arc1.nsa", "bg_134.jpg")
    if donor.height == 602:
        # bg_133/bg_134 carry two extra rows in the archive.  The measured
        # thumbnail/courtyard match uses the centered 600-row crop.
        donor = donor.crop((0, 1, 800, 601))
    coefficients = [
        (0.67184347, 0.4189028),
        (0.7132819, 4.275213),
        (0.96070427, -2.8641644),
    ]
    return _channel_model(donor, coefficients, blur_radius=0.0)


def build_kaisou_art_model() -> Image.Image:
    """Color-map the clean event CG into the scene replay menu treatment."""

    donor = read_archive_image(GAME_DATA_DIR / "arc4.nsa", "hcg_101.jpg")
    coefficients = [
        (0.66029197, 87.3973),
        (0.71266156, 76.853386),
        (0.87227446, 42.509354),
    ]
    return _channel_model(donor, coefficients, blur_radius=0.3)


def _text_position_for_visual(
    font,
    text: str,
    left: float | None = None,
    right: float | None = None,
    center_x: float | None = None,
    center_y: float | None = None,
    stroke_width: int = 0,
) -> tuple[int, int]:
    """Compute a Pillow draw position from visual-bbox constraints."""

    x0, y0, x1, y1 = text_bbox(font, text, stroke_width=stroke_width)
    if left is not None:
        x = left - x0
    elif right is not None:
        x = right - x1
    elif center_x is not None:
        x = center_x - (x0 + x1) / 2.0
    else:
        x = 0.0
    if center_y is not None:
        y = center_y - (y0 + y1) / 2.0
    else:
        y = 0.0
    return int(round(x)), int(round(y))


def _composite_shadow(
    base: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    outer_stroke: int,
    shadow_fill=SHADOW,
    shadow_offset: tuple[int, int] = (2, 2),
    shadow_alpha: int = 105,
) -> None:
    rgba = base.convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    color = (*shadow_fill, shadow_alpha)
    draw.text(
        (xy[0] + shadow_offset[0], xy[1] + shadow_offset[1]),
        text,
        font=font,
        fill=color,
        stroke_width=outer_stroke,
        stroke_fill=color,
    )
    layer = layer.filter(ImageFilter.GaussianBlur(0.55))
    rgba.alpha_composite(layer)
    base.paste(rgba.convert("RGB"), (0, 0))


def draw_menu_text(
    image: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    fill_top,
    fill_bottom=None,
    outer_stroke: int = 3,
    shadow: bool = True,
) -> dict:
    """Draw the game's white-outlined, bold menu typography on opaque art."""

    if shadow:
        _composite_shadow(image, xy, text, font, outer_stroke)
    draw = ImageDraw.Draw(image)
    draw.text(xy, text, font=font, fill=WHITE, stroke_width=outer_stroke, stroke_fill=WHITE)

    # Repaint only the unstroked glyph interiors.  The gradient is local to the
    # glyph bbox, matching the vertical blue treatment of the source labels.
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).text(xy, text, font=font, fill=255)
    bbox = mask.getbbox()
    if bbox:
        x0, y0, x1, y1 = bbox
        width, height = x1 - x0, y1 - y0
        if fill_bottom is None or fill_bottom == fill_top:
            fill_image = Image.new("RGB", (width, height), fill_top)
        else:
            arr = np.zeros((height, width, 3), dtype=np.uint8)
            for yy in range(height):
                t = yy / max(1, height - 1)
                arr[yy, :, :] = [
                    round(fill_top[c] * (1.0 - t) + fill_bottom[c] * t) for c in range(3)
                ]
            fill_image = Image.fromarray(arr, "RGB")
        base_crop = image.crop(bbox).convert("RGB")
        mask_crop = mask.crop(bbox)
        image.paste(Image.composite(fill_image, base_crop, mask_crop), (x0, y0))
    return {"text": text, "xy": list(xy), "visual_bbox": list(bbox) if bbox else None}


def draw_plain_text(
    image: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    fill,
) -> dict:
    """Draw plain antialiased text for the small controls/heroine labels."""

    ImageDraw.Draw(image).text(xy, text, font=font, fill=fill)
    bbox = text_bbox(font, text)
    visual = [xy[0] + bbox[0], xy[1] + bbox[1], xy[0] + bbox[2], xy[1] + bbox[3]]
    return {"text": text, "xy": list(xy), "visual_bbox": visual}


def draw_control_text(
    image: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    fill,
    stroke_fill=None,
    stroke_width: int = 0,
) -> dict:
    """Draw the small Exit control, including the hover state's keyed fill."""

    kwargs = {}
    if stroke_width:
        kwargs = {"stroke_width": stroke_width, "stroke_fill": stroke_fill}
    ImageDraw.Draw(image).text(xy, text, font=font, fill=fill, **kwargs)
    bbox = text_bbox(font, text, stroke_width=stroke_width)
    visual = [xy[0] + bbox[0], xy[1] + bbox[1], xy[0] + bbox[2], xy[1] + bbox[3]]
    return {"text": text, "xy": list(xy), "visual_bbox": visual}


def draw_outlined_small_text(
    image: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    fill=(0, 0, 0),
    outline=WHITE,
    stroke_width: int = 3,
) -> dict:
    """Draw black-with-white-keyline night-thumbnail labels."""

    ImageDraw.Draw(image).text(
        xy,
        text,
        font=font,
        fill=fill,
        stroke_width=stroke_width,
        stroke_fill=outline,
    )
    bbox = text_bbox(font, text, stroke_width=stroke_width)
    visual = [xy[0] + bbox[0], xy[1] + bbox[1], xy[0] + bbox[2], xy[1] + bbox[3]]
    return {"text": text, "xy": list(xy), "visual_bbox": visual}


def restore_cg_exit(image: Image.Image, hover: bool) -> dict:
    """Remove the thin Japanese Exit glyphs from the translucent blue control."""

    box = (692, 538, 768, 576)
    crop = image.crop(box).convert("RGB")
    arr = np.asarray(crop).astype(np.int16)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    mx = arr.max(axis=2)
    mn = arr.min(axis=2)
    if hover:
        # The hover-state source is not solid coral: it is pale-yellow fill
        # (about 255,254,157) inside a coral outer stroke (255,108,80).  Both
        # parts must be seeded, otherwise the yellow interiors survive as
        # glyph-shaped ghosts after diffusion.
        coral = (r > 170) & (g > 45) & (g < 175) & (b < 160) & ((r - g) > 50)
        yellow = (r > 220) & (g > 175) & (b < 205) & ((g - b) > 35) & ((r - g) < 45)
        core = coral | yellow
    else:
        core = (r > 150) & (g > 165) & (b > 175) & ((mx - mn) < 95)
    # Restrict to the measured Japanese glyph area so panel glare and hair are
    # never treated as text.  The core is dilated once to catch antialiasing.
    restrict = np.zeros(core.shape, dtype=bool)
    restrict[4:36, 5:70] = True
    core &= restrict
    # Two pixels of dilation include the antialiased fringe; the glyph holes
    # remain narrow, so constrained diffusion can follow the dress fold and the
    # curved panel/art boundary without visible patching.
    mask_img = Image.fromarray((core.astype(np.uint8) * 255), "L").filter(ImageFilter.MaxFilter(5))
    repaired = inpaint_diffusion(crop, mask_img, max_iterations=300, smooth_passes=2)
    image.paste(repaired, box)
    return {
        "method": "color-seeded Japanese glyph mask + constrained diffusion inpainting",
        "box": list(box),
        "seed_pixels": int(core.sum()),
        "hover": hover,
    }


def render_cg_screen(source: Path, output: Path, book: FontBook, courtyard: Image.Image) -> dict:
    original = Image.open(source).convert("RGB")
    image = original.copy()
    hover = source.name.endswith("b.jpg")

    # Erase the large bottom-left Japanese screen title.  This rectangle stays
    # above the frame rule at y=579 and contains only courtyard stone plus text.
    title_patch = (24, 532, 278, 579)
    paste_donor_patch_feathered(image, courtyard, title_patch, title_patch, feather=3)
    exit_restore = restore_cg_exit(image, hover)

    title_font = book.font("rounded_bold", 34)
    xy = _text_position_for_visual(title_font, "CG Gallery", left=34, center_y=557.5)
    title_report = draw_menu_text(
        image,
        xy,
        "CG Gallery",
        title_font,
        CYAN_TOP,
        CYAN_BOTTOM,
        outer_stroke=3,
        shadow=True,
    )

    exit_font = book.font("rounded_bold", 28)
    exit_fill = CG_HOVER_YELLOW if hover else WHITE
    exit_stroke = 2 if hover else 0
    exy = _text_position_for_visual(
        exit_font,
        "Exit",
        center_x=729.5,
        center_y=557.2,
        stroke_width=exit_stroke,
    )
    exit_report = draw_control_text(
        image,
        exy,
        "Exit",
        exit_font,
        exit_fill,
        stroke_fill=CG_HOVER_CORAL if hover else None,
        stroke_width=exit_stroke,
    )

    save_opaque_jpeg(image, output)
    return {
        "file": source.name,
        "family": "CG gallery screen",
        "script_tag": ":c opaque JPEG (normal background)" if not hover else ":c opaque JPEG (btndef hover source)",
        "source_size": list(original.size),
        "output_size": list(image.size),
        "output_sha256": sha256(output),
        "restoration": {
            "title": {
                "method": "center-cropped arc1 bg_134 castle courtyard donor, channel-mapped to cool gallery stone, feathered rectangular patch",
                "box": list(title_patch),
                "feather": 3,
            },
            "exit": exit_restore,
        },
        "text": {
            "title": {**title_report, "font_family": "rounded_bold", "font_size": 34},
            "exit": {
                **exit_report,
                "font_family": "rounded_bold",
                "font_size": 28,
                "hover": hover,
                "fill": list(exit_fill),
                "stroke_fill": list(CG_HOVER_CORAL) if hover else None,
                "stroke_width": exit_stroke,
            },
        },
    }


def render_kaisou_background(source: Path, output: Path, book: FontBook, art_model: Image.Image) -> dict:
    original = Image.open(source).convert("RGB")
    image = original.copy()
    hover = source.name == "kaisou2.jpg"

    # The patches cover the Japanese white keyline and shadow but stop before
    # the horizontal frame rules.  The donor is the same underlying event CG,
    # color-mapped to the menu's pale treatment.
    header_patch = (24, 106, 202, 155)
    back_patch = (24, 537, 224, 579)
    paste_donor_patch_feathered(image, art_model, header_patch, header_patch, feather=3)
    paste_donor_patch_feathered(image, art_model, back_patch, back_patch, feather=3)

    header_font = book.font("rounded_bold", 32)
    hxy = _text_position_for_visual(header_font, "Scene Replay", left=35, center_y=130.0)
    header_report = draw_menu_text(
        image,
        hxy,
        "Scene Replay",
        header_font,
        # Unlike the CG-gallery title, the replay header's measured fill runs
        # from deep blue at the cap line to pale cyan at the baseline.
        CYAN_BOTTOM,
        CYAN_TOP,
        outer_stroke=3,
        shadow=True,
    )

    back_font = book.font("rounded_bold", 30)
    bxy = _text_position_for_visual(back_font, "Back to Title", left=34, center_y=559.2)
    back_fill = BACK_HOVER_GOLD if hover else BACK_BLUE
    back_report = draw_menu_text(
        image,
        bxy,
        "Back to Title",
        back_font,
        back_fill,
        None,
        outer_stroke=3,
        shadow=True,
    )

    save_opaque_jpeg(image, output)
    return {
        "file": source.name,
        "family": "scene replay background",
        "script_tag": ":c opaque JPEG (normal background)" if not hover else ":c opaque JPEG (btndef hover source)",
        "source_size": list(original.size),
        "output_size": list(image.size),
        "output_sha256": sha256(output),
        "restoration": {
            "method": "arc4 hcg_101 donor artwork, color-mapped to menu treatment, feathered rectangular patches",
            "header_box": list(header_patch),
            "back_box": list(back_patch),
            "feather": 3,
        },
        "text": {
            "header": {**header_report, "font_family": "rounded_bold", "font_size": 32},
            "back": {**back_report, "font_family": "rounded_bold", "font_size": 30, "hover": hover},
        },
    }


def heroine_label_font(size: int) -> ImageFont.FreeTypeFont:
    """Load Yu Gothic UI Semibold, the middle weight embedded in YuGothB.ttc.

    The plain Bold face is heavier than the baked source labels once Latin
    lowercase letters are substituted for Japanese kana/kanji.  Semibold at the
    same nominal size reproduces both the measured 4 px stems and the compact
    rounded proportions much more closely.  The TTC remains a rasterization
    dependency only; no font file is redistributed.
    """

    path = WINDOWS_FONTS / "YuGothB.ttc"
    if path.exists():
        return ImageFont.truetype(str(path), size, index=2)
    return ImageFont.truetype(str(FontBook().path("rounded_bold")), size)


def render_kaisou_label(source: Path, output: Path, book: FontBook, clean_crop: Image.Image) -> dict:
    original = Image.open(source).convert("RGB")
    image = original.copy()
    # The source sprite is a baked crop of the menu screen at (443,212).  This
    # rectangle removes all Japanese glyphs while staying left of the chibi.
    patch = (45, 143, 210, 181)
    paste_donor_patch_feathered(image, clean_crop, patch, patch, feather=2)

    text = REPLAY_LABEL_TEXT[source.name]
    font = heroine_label_font(27)
    xy = _text_position_for_visual(font, text, left=56, center_y=162.0)
    text_report = draw_plain_text(image, xy, text, font, WHITE)

    save_opaque_jpeg(image, output)
    return {
        "file": source.name,
        "family": "scene replay heroine label",
        "script_tag": ":c opaque JPEG sprite (no alpha half)",
        "source_size": list(original.size),
        "output_size": list(image.size),
        "output_sha256": sha256(output),
        "restoration": {
            "method": "pixel-aligned clean menu-art crop from kaisou1.jpg at script sprite origin (443,212), feathered rectangular patch",
            "box": list(patch),
            "feather": 2,
        },
        "text": {**text_report, "font_family": "Yu Gothic UI Semibold (YuGothB.ttc index 2)", "font_size": 27, "locked_ui_name": text},
    }


def render_night_thumbnail(source: Path, output: Path, book: FontBook, donor: Image.Image) -> dict:
    original = Image.open(source).convert("RGB")
    image = original.copy()
    # The old label is always bottom-right.  A conservative common rectangle
    # covers even the long ラピスの家 source, while the donor resize reproduces
    # the underlying scenic thumbnail almost exactly.
    patch = (58, 72, 142, 106)
    paste_donor_patch_feathered(image, donor, patch, patch, feather=2)

    text = NIGHT_TEXT[source.name]
    # Calibri Bold is intentionally used only for these width-constrained
    # thumbnails, following the established toolkit precedent for severe-width
    # labels.  At 15 px its longest locked destination ("Lapis's House") is
    # about 89 px including the white keyline, versus 108 px in Yu Gothic Bold;
    # that preserves materially more of the 144x108 scene while retaining the
    # original label height.
    font = book.font("compact_bold", 15)
    xy = _text_position_for_visual(font, text, right=140, center_y=93.0, stroke_width=3)
    text_report = draw_outlined_small_text(image, xy, text, font, fill=(0, 0, 0), outline=WHITE, stroke_width=3)

    save_opaque_jpeg(image, output)
    return {
        "file": source.name,
        "family": "night destination thumbnail",
        "script_tag": ":c opaque JPEG thumbnail (no alpha half)",
        "source_size": list(original.size),
        "output_size": list(image.size),
        "output_sha256": sha256(output),
        "restoration": {
            "method": "matching full-size arc1 background resized 800x600 -> 144x108 with bicubic resampling, feathered rectangular donor patch",
            "donor_entry": NIGHT_DONORS[source.name],
            "box": list(patch),
            "feather": 2,
        },
        "text": {**text_report, "font_family": "compact_bold", "font_size": 15},
    }


def render_all(source_dir: Path, output_dir: Path, report_path: Path) -> dict:
    source_dir = Path(source_dir)
    output_dir = Path(output_dir)
    book = FontBook()
    courtyard = build_cg_courtyard_model()
    art_model = build_kaisou_art_model()
    # kaisou1 crop at the exact script lsph origin (443,212), size 357x196.
    kaisou_bg = Image.open(source_dir / "kaisou1.jpg").convert("RGB")
    clean_label_crop = kaisou_bg.crop((443, 212, 800, 408))

    night_donors: dict[str, Image.Image] = {}
    for filename, entry in NIGHT_DONORS.items():
        donor = read_archive_image(GAME_DATA_DIR / "arc1.nsa", entry)
        if donor.height == 602:
            donor = donor.crop((0, 1, 800, 601))
        night_donors[filename] = donor.resize((144, 108), Image.Resampling.BICUBIC)

    files: dict[str, dict] = {}
    errors: list[str] = []
    for filename in ALL_FILES:
        source = source_dir / filename
        output = output_dir / filename
        try:
            if filename in CG_FILES:
                entry = render_cg_screen(source, output, book, courtyard)
            elif filename in KAISOU_BG_FILES:
                entry = render_kaisou_background(source, output, book, art_model)
            elif filename in KAISOU_LABEL_FILES:
                entry = render_kaisou_label(source, output, book, clean_label_crop)
            elif filename in NIGHT_FILES:
                entry = render_night_thumbnail(source, output, book, night_donors[filename])
            else:
                raise ValueError(f"unclassified target {filename}")
            entry["passed"] = True
            files[filename] = entry
        except Exception as exc:  # keep rendering independent files for review
            files[filename] = {"file": filename, "passed": False, "error": str(exc)}
            errors.append(f"{filename}: {exc}")

    report = {
        "format": "princess-holiday-gallery-render-report-v1",
        "source_dir": str(source_dir),
        "output_dir": str(output_dir),
        "file_count": len(files),
        "passed": not errors,
        "errors": errors,
        "fonts": {
            "rounded_bold": str(book.path("rounded_bold")),
            "compact_bold": str(book.path("compact_bold")),
            "heroine_labels": "Yu Gothic UI Semibold, YuGothB.ttc face index 2",
        },
        "terminology": {
            "replay_labels": "locked UI nicknames Lettie/Fee/Elle/Rae/Lapis; supersedes older full-name inventory proposal",
            "night_labels": NIGHT_TEXT,
        },
        "alpha_policy": "all batch inputs are :c opaque JPEGs; no :a color/mask splitting was applied or required",
        "files": files,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    report = render_all(args.source_dir, args.output_dir, args.report)
    print(f"rendered {report['file_count']} gallery/replay/night files; passed={report['passed']}")
    print(f"report: {args.report}")
    if not report["passed"]:
        for error in report["errors"]:
            print("error:", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())