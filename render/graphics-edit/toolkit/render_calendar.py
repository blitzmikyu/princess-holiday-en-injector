"""Render the Princess Holiday CALENDAR graphics family.

Covers the 27 script-used full-screen day transition cards (110-130 plus the
used 200-series variants) and the matching 27 embedded-alpha in-window date
strips.  The renderer is deliberately data-driven: invariant digits, brickwork,
logo lettering, ropes, pillars, and weekday pills are retained from each source;
only Japanese calendar text is reconstructed and re-rendered.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .editops import dilate_l_mask
from .phalpha import AlphaCell, load_alpha_jpeg
from .textrender import (
    FontBook,
    draw_mask_text,
    fit_font,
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
TRANSLATION_WORK = GRAPHICS_EDIT_ROOT.parent
DEFAULT_SOURCE_DIR = TRANSLATION_WORK / "graphics-extract"
DEFAULT_OUTPUT_DIR = GRAPHICS_EDIT_ROOT / "replacements"
DEFAULT_REPORT = GRAPHICS_EDIT_ROOT / "calendar_render_report.json"
REPO_ROOT = GRAPHICS_EDIT_ROOT  # generalized: repo derivation neutralized
TOOLS_DIR = Path(__file__).resolve().parent
GAME_DATA_DIR = Path(_os.environ["KOTOHAKO_GAME_DIR"])

REQUIRED_IDS = [
    "110", "111", "112", "113", "114", "115", "116", "117", "118", "119",
    "120", "121", "122", "123", "124", "125", "126", "127", "128", "129",
    "130", "201", "202", "203", "204", "206", "213",
]

WEEKDAY_SEQUENCE = ["flame", "sea", "forest", "iron", "earth", "heaven", "wind"]
WEEKDAY_FULL = {
    "flame": "Flame Day",
    "sea": "Sea Day",
    "forest": "Forest Day",
    "iron": "Iron Day",
    "earth": "Earth Day",
    "heaven": "Heaven's Day",
    "wind": "Wind Day",
}
WEEKDAY_COLORS = {
    "flame": (224, 0, 62),
    "sea": (0, 130, 242),
    "forest": (0, 176, 44),
    "iron": (96, 96, 96),
    "earth": (149, 90, 12),
    "heaven": (224, 0, 56),
    "wind": (124, 46, 164),
}
WEEKDAY_ABBR = {
    "flame": "Fra",
    "sea": "Sea",
    "forest": "For",
    "iron": "Stl",
    "earth": "Eth",
    "heaven": "Hvn",
    "wind": "Win",
}

MONTH_GRADIENTS = {
    "grape": ((128, 126, 205), (22, 30, 135)),
    "harvest": ((240, 190, 70), (160, 90, 0)),
}
NUMBER_GRADIENTS = {
    "blue": ((124, 144, 198), (28, 42, 140)),
    "red": ((242, 48, 74), (166, 0, 34)),
    "gold": ((232, 184, 72), (160, 96, 0)),
}
STRIP_MONTH_GRADIENTS = {
    "grape": ((190, 140, 205), (105, 25, 135)),
    "harvest": ((245, 190, 65), (180, 72, 0)),
}

WHITE = (255, 255, 255)
SHADOW = (78, 62, 76)
SIGN_BROWN = (128, 38, 3)
SUBTITLE_GREEN = (72, 166, 105)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ordinal_suffix(day: int) -> str:
    if 10 <= day % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def date_info(day_id: str) -> dict:
    month_number = int(day_id[0])
    day = int(day_id[1:])
    month = "grape" if month_number == 1 else "harvest"
    # Day 110 is Flame Day.  Month 1 has 30 days, so month 2 day 1 is
    # exactly three weeks later and is also Flame Day.  The cyclic order is
    # Wind -> Flame -> Sea -> Forest -> Iron -> Earth -> Heaven; since the
    # sequence here starts at Flame, indexing forward uses this display order.
    index = (day - 10) % 7 if month_number == 1 else (day - 1) % 7
    weekday = WEEKDAY_SEQUENCE[index]
    return {
        "id": day_id,
        "month_number": month_number,
        "month": month,
        "month_name": "Grape Month" if month == "grape" else "Harvest Month",
        "day": day,
        "ordinal": ordinal_suffix(day),
        "weekday": weekday,
        "weekday_name": WEEKDAY_FULL[weekday],
        "weekday_abbr": WEEKDAY_ABBR[weekday],
        "weekday_color": WEEKDAY_COLORS[weekday],
        "number_gradient": "red" if weekday == "heaven" else "blue",
        "card_number_gradient": "red" if weekday == "heaven" else ("gold" if month_number == 2 else "blue"),
    }


def _vertical_gradient(size: tuple[int, int], top, bottom) -> Image.Image:
    width, height = size
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    if height <= 1:
        arr[:, :, :] = top
    else:
        for y in range(height):
            t = y / (height - 1)
            arr[y, :, :] = [round(top[c] * (1 - t) + bottom[c] * t) for c in range(3)]
    return Image.fromarray(arr, "RGB")


def draw_gradient_text(
    image: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    top,
    bottom,
    outer_stroke: int = 3,
    shadow_offset: tuple[int, int] = (2, 2),
    shadow_fill=SHADOW,
    outline_fill=WHITE,
) -> None:
    """Draw period-style white-outlined text with a vertical gradient fill."""

    draw = ImageDraw.Draw(image)
    sx, sy = xy[0] + shadow_offset[0], xy[1] + shadow_offset[1]
    if shadow_offset != (0, 0):
        draw.text((sx, sy), text, font=font, fill=shadow_fill,
                  stroke_width=outer_stroke, stroke_fill=shadow_fill)
    # Opaque white silhouette establishes the thick outline.
    draw.text(xy, text, font=font, fill=outline_fill,
              stroke_width=outer_stroke, stroke_fill=outline_fill)
    # Fill only the unstroked glyph interiors with a vertical gradient.
    fill_mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(fill_mask).text(xy, text, font=font, fill=255)
    gradient = _vertical_gradient(image.size, top, bottom)
    image.paste(gradient, (0, 0), fill_mask)


def draw_gradient_text_mask(
    alpha: Image.Image,
    xy: tuple[int, int],
    text: str,
    font,
    outer_stroke: int,
    value: int = 255,
) -> None:
    draw_mask_text(alpha, xy, text, font, outer_stroke=outer_stroke, value=value)


# ---------- full-screen card clean-background reconstruction ----------


def _box_blur(arr: np.ndarray, radius: int) -> np.ndarray:
    arr = arr.astype(np.float32)

    def axis_blur(a: np.ndarray, axis: int) -> np.ndarray:
        pads = [(radius, radius) if i == axis else (0, 0) for i in range(2)]
        ap = np.pad(a, pads, mode="edge")
        c = np.cumsum(ap.astype(np.float64), axis=axis)
        c = np.concatenate([np.zeros_like(np.take(c, [0], axis=axis)), c], axis=axis)
        n = 2 * radius + 1
        hi = [slice(None), slice(None)]
        lo = [slice(None), slice(None)]
        if axis == 0:
            hi[0] = slice(n, n + a.shape[0]); lo[0] = slice(0, a.shape[0])
        else:
            hi[1] = slice(n, n + a.shape[1]); lo[1] = slice(0, a.shape[1])
        return ((c[tuple(hi)] - c[tuple(lo)]) / n).astype(np.float32)

    return axis_blur(axis_blur(arr, 1), 0)


def _smooth_large(arr: np.ndarray, radius: int) -> np.ndarray:
    r = max(1, int(round(radius / 1.75)))
    out = arr.astype(np.float32)
    for _ in range(3):
        out = _box_blur(out, r)
    return out


def _read_bg021() -> Image.Image:
    """Read the clean plaza donor background directly from arc1.nsa."""

    sys.path.insert(0, str(TOOLS_DIR))
    from nsa_repack_ph import parse_nsa_archive  # type: ignore

    archive = parse_nsa_archive(GAME_DATA_DIR / "arc1.nsa", nsa_offset=1)
    entry = next(e for e in archive.entries if e.name == "bg_021.jpg")
    return Image.open(io.BytesIO(archive.read_entry_data(entry))).convert("RGB")


@dataclass
class CardBackgroundModel:
    image: Image.Image
    affine: tuple[float, float, float, float]
    coefficients: list[np.ndarray]


def build_card_background_model(source_dir: Path) -> CardBackgroundModel:
    """Warp and color-map bg_021 into the pale transition-card treatment.

    The transition cards use a slightly rescaled, heavily whited-out version of
    the normal plaza background.  Feature registration gives the affine warp;
    per-channel detail-retention coefficients are estimated only from pixels
    outside all calendar text and the logo, then smoothly interpolated.
    """

    reference = Image.open(source_dir / "110.jpg").convert("RGB")
    donor = _read_bg021()
    # x_bg=a*x_card+b, y_bg=c*y_card+d, measured by normalized edge correlation.
    a, b, c, d = 1.0063763136620858, 3.5743879200831516, 1.0071499983225416, -2.4378032005904644
    warped = donor.transform((800, 600), Image.Transform.AFFINE, (a, 0, b, 0, c, d), Image.Resampling.BICUBIC)
    card = np.asarray(reference).astype(np.float32)
    bg = np.asarray(warped).astype(np.float32)
    h, w = card.shape[:2]
    bad = np.zeros((h, w), dtype=bool)
    bad[190:270, 220:580] = True
    bad[270:345, 300:490] = True
    bad[345:405, 280:520] = True
    bad[535:590, 290:785] = True

    recon = np.zeros_like(card)
    coeffs: list[np.ndarray] = []
    for ch in range(3):
        den = 255 - bg[:, :, ch]
        valid = (den > 45) & (~bad)
        ratio = np.clip((255 - card[:, :, ch]) / np.maximum(den, 1), 0, 1.2)
        weight = (np.clip(den, 0, 200) / 200) * valid.astype(np.float32)
        num = _smooth_large(ratio * weight, 35)
        denw = _smooth_large(weight, 35)
        est = num / np.maximum(denw, 1e-5)
        # Fill the broad logo/text holes with a wider spatial interpolation.
        num2 = _smooth_large(ratio * weight, 80)
        denw2 = _smooth_large(weight, 80)
        est2 = num2 / np.maximum(denw2, 1e-5)
        est = np.where(denw > 0.02, est, est2)
        est = np.clip(est, 0, 1)
        coeffs.append(est)
        recon[:, :, ch] = 255 - est * (255 - bg[:, :, ch])
    image = Image.fromarray(np.clip(np.rint(recon), 0, 255).astype(np.uint8), "RGB")
    return CardBackgroundModel(image=image, affine=(a, b, c, d), coefficients=coeffs)


def _feathered_mask(mask: np.ndarray, dilate: int, blur: float) -> np.ndarray:
    m = Image.fromarray((mask * 255).astype(np.uint8), "L")
    if dilate:
        m = dilate_l_mask(m, dilate)
    if blur:
        m = m.filter(ImageFilter.GaussianBlur(blur))
    return np.asarray(m).astype(np.float32) / 255.0


def composite_mask(base: Image.Image, donor: Image.Image, mask: np.ndarray, dilate: int, blur: float) -> Image.Image:
    alpha = _feathered_mask(mask, dilate, blur)
    src = np.asarray(base).astype(np.float32)
    rep = np.asarray(donor).astype(np.float32)
    out = src * (1 - alpha[:, :, None]) + rep * alpha[:, :, None]
    return Image.fromarray(np.clip(np.rint(out), 0, 255).astype(np.uint8), "RGB")


def find_card_suffix_box(arr: np.ndarray, gradient: str) -> tuple[int, int, int, int]:
    """Locate the rightmost Japanese day-suffix component in a card."""

    a = arr[270:345, 300:500].astype(int)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    if gradient == "red":
        mask = (r > 120) & (r > g + 35) & (r > b + 20) & (g < 165)
    elif gradient == "gold":
        mask = (r > 130) & (g > 65) & (b < 130) & (r > g + 25) & (g > b + 10)
    else:
        mask = (b > r + 20) & (b > g + 5) & (r < 180) & (g < 190)
    colsum = mask.sum(axis=0)
    xs = np.where(colsum >= 2)[0] + 300
    runs: list[tuple[int, int]] = []
    if len(xs):
        st = pr = int(xs[0])
        for x in xs[1:]:
            x = int(x)
            if x > pr + 1:
                runs.append((st, pr)); st = x
            pr = x
        runs.append((st, pr))
    if len(runs) >= 2:
        x0, x1 = runs[-1]
    else:
        x0, x1 = 415, 465
    return max(300, x0 - 2), 272, min(500, x1 + 3), 342


def card_text_mask(arr: np.ndarray, info: dict, suffix_box: tuple[int, int, int, int]) -> np.ndarray:
    r = arr[:, :, 0].astype(int); g = arr[:, :, 1].astype(int); b = arr[:, :, 2].astype(int)
    mask = np.zeros(arr.shape[:2], dtype=bool)

    # Month line: hue-specific colored cores.  Dilation afterwards covers the
    # thick white outline and gray drop shadow.
    region = np.zeros_like(mask); region[190:270, 220:580] = True
    if info["month"] == "grape":
        hue = (b > 105) & (b > r + 20) & (b > g + 5) & (r < 180) & (g < 185)
    else:
        hue = (r > 135) & (g > 65) & (b < 125) & (r > g + 25) & (g > b + 8)
    mask |= region & hue

    # Weekday line: file-specific color family.
    region = np.zeros_like(mask); region[345:402, 280:520] = True
    key = info["weekday"]
    if key == "flame" or key == "heaven":
        hue = (r > 135) & (r > g + 40) & (r > b + 20) & (g < 155)
    elif key == "sea":
        hue = (b > 150) & (g > 70) & (r < 100) & (b > r + 80)
    elif key == "forest":
        hue = (g > 110) & (g > r + 35) & (g > b + 35) & (r < 130)
    elif key == "iron":
        mx = np.maximum.reduce([r, g, b]); mn = np.minimum.reduce([r, g, b])
        hue = ((mx - mn) < 20) & (mx > 55) & (mx < 165)
    elif key == "earth":
        hue = (r > 85) & (r < 190) & (g > 40) & (g < 135) & (b < 80) & (r > g + 30)
    else:  # wind
        hue = (r > 70) & (b > 100) & (b > g + 35) & (r > g + 25) & (g < 110)
    mask |= region & hue

    # Japanese day suffix only; the digits themselves are invariant and preserved.
    x0, y0, x1, y1 = suffix_box
    region = np.zeros_like(mask); region[y0:y1, x0:x1] = True
    if info["card_number_gradient"] == "red":
        hue = (r > 120) & (r > g + 30) & (r > b + 15) & (g < 175)
    elif info["card_number_gradient"] == "gold":
        hue = (r > 125) & (g > 55) & (b < 135) & (r > g + 20) & (g > b + 5)
    else:
        hue = (b > r + 15) & (b > g + 3) & (r < 190) & (g < 200)
    mask |= region & hue
    return mask


def restore_apple(base: Image.Image, original: Image.Image) -> Image.Image:
    """Restore the opaque red apple after erasing the freestanding subtitle band."""

    src = np.asarray(original).astype(np.float32)
    dst = np.asarray(base).astype(np.float32)
    reg = src[520:582, 665:748].astype(int)
    r, g, b = reg[:, :, 0], reg[:, :, 1], reg[:, :, 2]
    red = (r > 110) & (r > g + 25) & (r > b + 15) & (g < 180)
    brown = (r > 45) & (r < 150) & (g < 105) & (b < 95) & (r >= g) & (g >= b - 10)
    m = Image.fromarray(((red | brown) * 255).astype(np.uint8), "L")
    m = dilate_l_mask(m, 1).filter(ImageFilter.GaussianBlur(0.6))
    full = Image.new("L", base.size, 0); full.paste(m, (665, 520))
    alpha = np.asarray(full).astype(np.float32) / 255.0
    out = dst * (1 - alpha[:, :, None]) + src * alpha[:, :, None]
    return Image.fromarray(np.clip(np.rint(out), 0, 255).astype(np.uint8), "RGB")


def render_card(source: Path, output: Path, book: FontBook, model: CardBackgroundModel, info: dict) -> dict:
    original = Image.open(source).convert("RGB")
    arr = np.asarray(original)
    suffix_box = find_card_suffix_box(arr, info["card_number_gradient"])
    mask = card_text_mask(arr, info, suffix_box)
    work = composite_mask(original, model.image, mask, dilate=7, blur=1.0)

    # The logo subtitle is freestanding text over the pale plaza.  Erase its
    # complete band with the donor; extra whitening matches the bottom-of-card
    # treatment where the logo otherwise obscures nearly every clean sample.
    x0, y0, x1, y1 = 348, 547, 724, 580
    rect = np.zeros(mask.shape, dtype=bool); rect[y0:y1 + 1, x0:x1 + 1] = True
    donor_arr = np.asarray(model.image).astype(np.float32)
    whitened = donor_arr * 0.22 + np.array([252, 249, 245], dtype=np.float32) * 0.78
    white_donor = Image.fromarray(np.clip(np.rint(whitened), 0, 255).astype(np.uint8), "RGB")
    work = composite_mask(work, white_donor, rect, dilate=0, blur=1.0)
    work = restore_apple(work, original)

    # Locked localized logo subtitle, sized to use the width of the original band.
    subtitle = "One Thousand and One Nights at the Rolling Apple"
    subtitle_font = book.font("compact_bold", 15)
    xy = text_position_for_center(subtitle_font, subtitle, 520, 562, 1)
    ImageDraw.Draw(work).text(xy, subtitle, font=subtitle_font, fill=SUBTITLE_GREEN,
                              stroke_width=1, stroke_fill=WHITE)

    # Month title.
    month_font, month_size = fit_font(
        book, "ui_bold", info["month_name"], max_width=352, max_height=52,
        start_size=52, min_size=42, stroke_width=4,
    )
    month_xy = text_position_for_center(month_font, info["month_name"], 400, 230, 4)
    top, bottom = MONTH_GRADIENTS[info["month"]]
    draw_gradient_text(work, month_xy, info["month_name"], month_font, top, bottom,
                       outer_stroke=4, shadow_offset=(2, 2))

    # Day-number ordinal suffix.  The invariant numeral artwork is retained;
    # the suffix occupies the same visual slot formerly used by 日.
    ordinal_font, ordinal_size = fit_font(
        book, "serif_bold_italic", info["ordinal"], max_width=max(24, suffix_box[2] - suffix_box[0] - 2),
        max_height=40, start_size=34, min_size=24, stroke_width=2,
    )
    ord_center = ((suffix_box[0] + suffix_box[2]) / 2, 307)
    ord_xy = text_position_for_center(ordinal_font, info["ordinal"], ord_center[0], ord_center[1], 2)
    ntop, nbottom = NUMBER_GRADIENTS[info["card_number_gradient"]]
    draw_gradient_text(work, ord_xy, info["ordinal"], ordinal_font, ntop, nbottom,
                       outer_stroke=2, shadow_offset=(1, 1))

    # Full weekday name, solid element color as in the source.
    weekday_text = f"({info['weekday_name']})"
    weekday_font, weekday_size = fit_font(
        book, "ui_bold", weekday_text, max_width=240, max_height=34,
        start_size=30, min_size=22, stroke_width=0,
    )
    weekday_xy = text_position_for_center(weekday_font, weekday_text, 400, 371, 0)
    ImageDraw.Draw(work).text(weekday_xy, weekday_text, font=weekday_font,
                              fill=info["weekday_color"])

    output.parent.mkdir(parents=True, exist_ok=True)
    work.save(output, format="JPEG", quality=95, subsampling=0, optimize=True)
    return {
        "recipe": "full-screen-day-transition-card",
        "month_text": info["month_name"],
        "month_font_size": month_size,
        "month_xy": month_xy,
        "ordinal_text": info["ordinal"],
        "ordinal_font_size": ordinal_size,
        "ordinal_xy": ord_xy,
        "suffix_source_box": list(suffix_box),
        "weekday_text": weekday_text,
        "weekday_font_size": weekday_size,
        "weekday_xy": weekday_xy,
        "logo_subtitle_xy": xy,
        "background_donor": "arc1.nsa:bg_021.jpg affine-warped and whited-out",
        "mask": "opaque :c JPEG; no embedded alpha",
    }


# ---------- embedded-alpha calendar strips ----------


def sign_alpha_profile(y: int) -> int:
    if y <= 24:
        return 100
    if y <= 28:
        return 148
    if y <= 61:
        return 165
    if y <= 63:
        return 148
    if y <= 65:
        return 90
    return 51


def sign_color_profile(y: int) -> tuple[int, int, int]:
    if y <= 24:
        return (45, 12, 1)
    if y == 25:
        return (60, 17, 2)
    if y == 26:
        return (78, 23, 2)
    if y == 27:
        return (105, 31, 3)
    if y <= 61:
        return SIGN_BROWN
    if y == 62:
        return (115, 34, 4)
    if y == 63:
        return (95, 28, 3)
    if y == 64:
        return (78, 23, 3)
    if y == 65:
        return (50, 15, 2)
    return (30, 8, 1)


def restore_month_decorations(color: Image.Image, alpha: Image.Image, src_color: Image.Image, src_alpha: Image.Image, month: str) -> int:
    """Copy back visible non-text decorative pixels inside the signboard.

    The new English month covers the board center.  Only saturated decoration
    cores are copied; Japanese white/colored glyph pixels are deliberately not
    copied, so this preserves leaf/apple/wheat tips without reintroducing text.
    """

    src = np.asarray(src_color).astype(int)
    r, g, b = src[:, :, 0], src[:, :, 1], src[:, :, 2]
    region = np.zeros(src.shape[:2], dtype=bool); region[39:71, 30:142] = True
    if month == "grape":
        deco = (g > r + 12) & (g > b + 8) & (g > 75) & (r < 190)
    else:
        # Harvest wheat/apple ornaments sit in nearly the same orange range as
        # the Japanese glyph fill.  Copying them by hue reintroduces glyph
        # fragments, so the production compromise is a clean brown board; the
        # large localized month text occupies the same visual area.
        deco = np.zeros(src.shape[:2], dtype=bool)
    deco &= region
    count = int(deco.sum())
    if count:
        mask = Image.fromarray((deco * 255).astype(np.uint8), "L")
        color.paste(src_color, (0, 0), mask)
        # Decoration cores were opaque in the source sprite.  Copying the
        # source alpha at exactly these colored pixels retains antialiasing
        # without copying Japanese glyph-only alpha shapes.
        src_a = np.asarray(src_alpha)
        dst_a = np.asarray(alpha).copy()
        dst_a[deco] = src_a[deco]
        alpha.paste(Image.fromarray(dst_a, "L"), (0, 0))
    return count


def synthesize_suffix_bricks(color: Image.Image, alpha: Image.Image) -> dict:
    """Rebuild the small brick area formerly occupied by 日.

    The wall is opaque and noisy.  A deterministic texture synthesized from
    clean brick pixels in the same image is visually closer than diffusion,
    which produced large diamond smears in this repetitive texture.
    """

    arr = np.asarray(color).copy()
    hole_x0, hole_y0, hole_x1, hole_y1 = 218, 44, 247, 75
    pool_pixels = []
    regions = [
        (150, 75, 265, 89),
        (205, 44, 218, 75),
        (247, 75, 265, 89),
    ]
    for x0, y0, x1, y1 in regions:
        reg = arr[y0:y1, x0:x1].reshape(-1, 3).astype(int)
        r, g, b = reg[:, 0], reg[:, 1], reg[:, 2]
        brick = (r >= 135) & (r <= 235) & (g >= 55) & (g <= 180) & (b >= 45) & (b <= 165) & (r > g + 18) & (g > b - 25)
        pool_pixels.extend(tuple(int(v) for v in px) for px in reg[brick])
    if len(pool_pixels) < 32:
        pool_pixels = [(205, 128, 114), (186, 110, 97), (214, 139, 124), (168, 98, 84)]
    pool = np.asarray(pool_pixels, dtype=np.uint8)
    for y in range(hole_y0, hole_y1):
        for x in range(hole_x0, hole_x1):
            idx = (x * 37 + y * 61 + (x * y) * 7) % len(pool)
            arr[y, x] = pool[idx]
    # Re-establish the two most visible mortar courses.  The exact wall is
    # mostly covered by the ordinal suffix, but these lines prevent a flat noise patch.
    mortar = np.array((105, 58, 50), dtype=np.uint8)
    for y in (44, 45, 64, 65):
        if hole_y0 <= y < hole_y1:
            arr[y, hole_x0:hole_x1] = (arr[y, hole_x0:hole_x1] * 0.45 + mortar * 0.55).astype(np.uint8)
    for y in range(65, hole_y1):
        for x in (229, 230):
            if hole_x0 <= x < hole_x1:
                arr[y, x] = (arr[y, x] * 0.35 + mortar * 0.65).astype(np.uint8)
    # Paste as a slightly smoothed, edge-feathered patch so the replacement
    # texture does not form a hard rectangular insert in the brick wall.
    patch = Image.fromarray(arr, "RGB").crop((hole_x0, hole_y0, hole_x1, hole_y1))
    patch = patch.filter(ImageFilter.GaussianBlur(0.45))
    paste_mask = Image.new("L", patch.size, 0)
    ImageDraw.Draw(paste_mask).rectangle((1, 1, patch.width - 2, patch.height - 2), fill=255)
    paste_mask = paste_mask.filter(ImageFilter.GaussianBlur(0.9))
    color.paste(patch, (hole_x0, hole_y0), paste_mask)
    # Brickwork is opaque throughout this rectangle.
    ad = ImageDraw.Draw(alpha)
    ad.rectangle((hole_x0, hole_y0, hole_x1 - 1, hole_y1 - 1), fill=255)
    return {"box": [hole_x0, hole_y0, hole_x1, hole_y1], "pool_pixels": len(pool)}


def render_strip(source: Path, output: Path, book: FontBook, info: dict) -> dict:
    asset = load_alpha_jpeg(source, cells=1)
    cell = asset.cells[0]
    original_color = cell.color.copy()
    original_alpha = cell.alpha.copy()
    color = cell.color
    alpha = cell.alpha

    # Reconstruct the flat translucent wooden sign interior.  The outside
    # ropes, bevels, bricks, pillars, weekday pill, and invariant numerals are
    # preserved pixel-for-pixel.
    pix = color.load()
    apix = alpha.load()
    for y in range(21, 67):
        fill = sign_color_profile(y)
        aval = sign_alpha_profile(y)
        for x in range(38, 137):
            pix[x, y] = fill
            apix[x, y] = aval
    decoration_count = restore_month_decorations(color, alpha, original_color, original_alpha, info["month"])
    brick_info = synthesize_suffix_bricks(color, alpha)

    # Top line: full Kingdom-year label in a narrow period UI face.
    year_text = "Kingdom Year 215"
    year_font, year_size = fit_font(
        book, "narrow_bold", year_text, max_width=98, max_height=14,
        start_size=12, min_size=9, stroke_width=1,
    )
    year_xy = text_position_for_center(year_font, year_text, 86, 30, 1)
    draw = ImageDraw.Draw(color)
    draw.text(year_xy, year_text, font=year_font, fill=WHITE,
              stroke_width=1, stroke_fill=(82, 24, 4))
    draw_mask_text(alpha, year_xy, year_text, year_font, outer_stroke=1, value=255)

    # Month line: white-outlined vertical-gradient text matching the original plaque.
    month_font, month_size = fit_font(
        book, "ui_bold", info["month_name"], max_width=105, max_height=21,
        start_size=15, min_size=11, stroke_width=2,
    )
    month_xy = text_position_for_center(month_font, info["month_name"], 86, 53, 2)
    top, bottom = STRIP_MONTH_GRADIENTS[info["month"]]
    draw_gradient_text(color, month_xy, info["month_name"], month_font, top, bottom,
                       outer_stroke=2, shadow_offset=(1, 1), shadow_fill=(70, 20, 4))
    draw_gradient_text_mask(alpha, month_xy, info["month_name"], month_font, outer_stroke=2)

    # Ordinal suffix in the old 日 slot.  Bricks behind it are opaque.
    ordinal_font, ordinal_size = fit_font(
        book, "serif_bold_italic", info["ordinal"], max_width=25, max_height=23,
        start_size=17, min_size=11, stroke_width=1,
    )
    ordinal_xy = text_position_for_center(ordinal_font, info["ordinal"], 232, 58, 1)
    ntop, nbottom = NUMBER_GRADIENTS[info["number_gradient"]]
    draw_gradient_text(color, ordinal_xy, info["ordinal"], ordinal_font, ntop, nbottom,
                       outer_stroke=1, shadow_offset=(1, 1), shadow_fill=(65, 30, 30))
    draw_gradient_text_mask(alpha, ordinal_xy, info["ordinal"], ordinal_font, outer_stroke=1)

    asset.save(output)
    return {
        "recipe": "embedded-alpha-in-window-calendar-strip",
        "year_text": year_text,
        "year_font_size": year_size,
        "year_xy": year_xy,
        "month_text": info["month_name"],
        "month_font_size": month_size,
        "month_xy": month_xy,
        "ordinal_text": info["ordinal"],
        "ordinal_font_size": ordinal_size,
        "ordinal_xy": ordinal_xy,
        "weekday_abbr_preserved": info["weekday_abbr"],
        "digit_art_preserved": True,
        "decoration_core_pixels_restored": decoration_count,
        "suffix_brick_reconstruction": brick_info,
        "sign_reconstruction_box": [38, 24, 137, 67],
        "mask": ":a one cell; signboard translucency rebuilt, brick alpha opaque, English text silhouettes regenerated",
    }


def render_all(source_dir: Path, output_dir: Path, report_path: Path) -> dict:
    source_dir = Path(source_dir); output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    book = FontBook()
    card_model = build_card_background_model(source_dir)
    # Save the derived clean card plate as an inspection aid, never as a replacement.
    qa_debug = GRAPHICS_EDIT_ROOT / "qa" / "calendar_inspection"
    qa_debug.mkdir(parents=True, exist_ok=True)
    card_model.image.save(qa_debug / "card_clean_background_model.jpg", quality=95, subsampling=0)

    report = {
        "format": "princess-holiday-calendar-render-report-v1",
        "source_dir": str(source_dir),
        "output_dir": str(output_dir),
        "fonts": book.describe(),
        "weekday_order_verification": {
            "script_lines_762_798": "calendar sprite loading only:  is expanded to :a;date_<id>.jpg and drawn as sprite 21 at (534,0); no weekday arithmetic occurs there",
            "finding": "Heaven's Day is final; the cyclic week starts Wind Day, then Flame/Sea/Forest/Iron/Earth/Heaven. 110 is Flame and 115 is Heaven; script lines 12808 and 12813 explicitly call day 115 Heaven's Day and the final rest day. 116 is Wind and 117 returns to Flame.",
            "locked_cycle": ["Wind Day", "Flame Day", "Sea Day", "Forest Day", "Iron Day", "Earth Day", "Heaven's Day"],
        },
        "files": {},
    }

    for day_id in REQUIRED_IDS:
        info = date_info(day_id)
        filename = f"{day_id}.jpg"
        source = source_dir / filename
        output = output_dir / filename
        detail = render_card(source, output, book, card_model, info)
        detail["family"] = "full-screen day transition card"
        detail["date_info"] = {k: v for k, v in info.items() if k != "weekday_color"}
        detail["source_sha256"] = sha256(source)
        detail["output_sha256"] = sha256(output)
        detail["output_bytes"] = output.stat().st_size
        report["files"][filename] = detail

    for day_id in REQUIRED_IDS:
        info = date_info(day_id)
        filename = f"date_{day_id}.jpg"
        source = source_dir / filename
        output = output_dir / filename
        detail = render_strip(source, output, book, info)
        detail["family"] = "in-window calendar strip"
        detail["date_info"] = {k: v for k, v in info.items() if k != "weekday_color"}
        detail["source_sha256"] = sha256(source)
        detail["output_sha256"] = sha256(output)
        detail["output_bytes"] = output.stat().st_size
        report["files"][filename] = detail

    report["file_count"] = len(report["files"])
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    report = render_all(args.source_dir, args.output_dir, args.report)
    print(f"rendered {report['file_count']} CALENDAR files -> {args.output_dir}")
    print(f"report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())