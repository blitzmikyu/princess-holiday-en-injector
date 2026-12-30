"""Render the Princess Holiday SAVE/LOAD screen graphics family.

The 18 files in this family are opaque :c JPEGs (not embedded-alpha :a
files).  The renderer therefore preserves RGB pixels and exact dimensions; no
alpha half exists to regenerate.  It uses one shared template recipe for the
normal page variants and the button-definition hover variants:

* rebuild the small parchment text wells by donor patching;
* rebuild the top-right title wall using the wall's exact 20-vertical-pixel
  brick repeat and 32-horizontal-pixel brick pitch;
* redraw the three small brick menu plaques at their measured coordinates;
* render all text in consistent theme-aware typography.

Coordinates were measured from save_bg01.jpg/load_bg01.jpg and checked
against the script hitboxes at script-decoded.txt lines 1976-2648.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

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
DEFAULT_REPORT = GRAPHICS_EDIT_ROOT / "saveload_render_report.json"

SAVELOAD_FILES = [
    *[f"save_bg{i:02d}.jpg" for i in range(1, 9)],
    "save_bg_btn.jpg",
    *[f"load_bg{i:02d}.jpg" for i in range(1, 9)],
    "load_bg_btn.jpg",
]

# Theme colors measured from clustered pixels in the source JPEGs.  JPEG noise
# varies around these intentional values.
THEMES = {
    "save": {
        "outer": (232, 134, 10),
        "outer_dark": (150, 70, 18),
        "shadow": (82, 43, 24),
        "title_top": (238, 174, 116),
        "title_mid": (213, 130, 80),
        "title_bottom": (139, 67, 32),
        "hover_top": (250, 207, 15),
        "hover_bottom": (245, 165, 0),
    },
    "load": {
        "outer": (0, 102, 160),
        "outer_dark": (28, 60, 128),
        "shadow": (28, 49, 82),
        "title_top": (150, 180, 235),
        "title_mid": (78, 123, 212),
        "title_bottom": (24, 70, 155),
        "hover_top": (250, 207, 15),
        "hover_bottom": (245, 165, 0),
    },
}

WHITE = (255, 255, 255)
SUBTITLE_GREEN = (127, 202, 146)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_opaque_jpeg(image: Image.Image, path: Path) -> None:
    """Save an opaque :c replacement with mask-safe JPEG settings.

    These files have no data half, but using 4:4:4 chroma still avoids ringing
    around the sharp UI outlines and keeps the recipe consistent with the rest
    of the toolkit.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(path, format="JPEG", quality=95, subsampling=0, optimize=True)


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
    donor = donor_source.crop(donor_box).convert("RGB").resize((width, height), Image.Resampling.NEAREST)
    target_crop = target.crop(target_box).convert("RGB")
    alpha = _feather_mask((width, height), feather)[:, :, None]
    merged = (
        np.asarray(donor).astype(np.float32) * alpha
        + np.asarray(target_crop).astype(np.float32) * (1.0 - alpha)
    )
    target.paste(Image.fromarray(np.clip(np.rint(merged), 0, 255).astype(np.uint8), "RGB"), target_box)


def _binary_dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    """Binary dilation implemented with Pillow's maximum filter."""

    if radius <= 0:
        return mask.astype(bool)
    im = Image.fromarray((mask.astype(np.uint8) * 255), "L")
    im = im.filter(ImageFilter.MaxFilter(radius * 2 + 1))
    return np.asarray(im) > 0


def _japanese_core_mask(reference: Image.Image) -> np.ndarray:
    """High-confidence white/orange pixels in the reference save screen.

    The Japanese labels are pixel-aligned across the save and load themes.  The
    orange save outline is much easier to separate from parchment than the blue
    load outline, so one save-referenced core mask is used for every file.
    """

    arr = np.asarray(reference.convert("RGB")).astype(np.int16)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    white = (r > 215) & (g > 210) & (b > 200)
    orange = (r > 185) & (g > 60) & (g < 185) & (b < 110) & ((r - g) > 45)
    return white | orange


def _restricted_dilated_text_mask(
    reference: Image.Image,
    regions: list[tuple[int, int, int, int]],
    radius: int,
) -> np.ndarray:
    """Build a text mask only inside measured label regions."""

    core = _japanese_core_mask(reference)
    out = np.zeros(core.shape, dtype=bool)
    for x0, y0, x1, y1 in regions:
        sub = np.zeros(core.shape, dtype=bool)
        sub[y0:y1, x0:x1] = core[y0:y1, x0:x1]
        sub = _binary_dilate(sub, radius)
        limited = np.zeros_like(sub)
        # Allow dilation to extend a few pixels beyond the measurement, but not
        # into unrelated interface geometry such as the header rule or plaque.
        pad = radius + 1
        limited[max(0, y0 - pad):min(core.shape[0], y1 + pad), max(0, x0 - pad):min(core.shape[1], x1 + pad)] = True
        out |= sub & limited
    return out


def _offset_donor_array(source: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """Return an array A where A[y,x] = source[y+dy,x+dx], without wraparound."""

    height, width = source.shape[:2]
    out = np.zeros_like(source)
    tx0 = max(0, -dx)
    tx1 = min(width, width - dx) if dx >= 0 else width
    ty0 = max(0, -dy)
    ty1 = min(height, height - dy) if dy >= 0 else height
    if tx1 <= tx0 or ty1 <= ty0:
        return out
    out[ty0:ty1, tx0:tx1] = source[ty0 + dy:ty1 + dy, tx0 + dx:tx1 + dx]
    return out


def blend_masked_donor(
    image: Image.Image,
    original: Image.Image,
    mask: np.ndarray,
    dx: int,
    dy: int,
    blur_radius: float = 0.65,
) -> int:
    """Replace only text-shaped pixels with offset donor texture.

    A soft mask edge avoids a hard noise seam while keeping all untouched
    parchment exactly original.  Returns the number of hard-masked pixels.
    """

    target = np.asarray(image.convert("RGB")).copy()
    source = np.asarray(original.convert("RGB"))
    donor = _offset_donor_array(source, dx, dy)
    alpha_img = Image.fromarray((mask.astype(np.uint8) * 255), "L").filter(
        ImageFilter.GaussianBlur(blur_radius)
    )
    alpha = (np.asarray(alpha_img).astype(np.float32) / 255.0)[:, :, None]
    merged = target.astype(np.float32) * (1.0 - alpha) + donor.astype(np.float32) * alpha
    image.paste(Image.fromarray(np.clip(np.rint(merged), 0, 255).astype(np.uint8), "RGB"), (0, 0))
    return int(mask.sum())


HEADER_MASK_REGIONS = [(90, 40, 160, 72), (335, 40, 480, 72)]
MENU_STRIP_MASK_REGIONS = [
    (588, 202 + row * 40, 752, 220 + row * 40) for row in range(3)
]


def reference_text_mask(source: Image.Image, regions, radius=3) -> np.ndarray:
    return _restricted_dilated_text_mask(source, regions, radius)


def restore_header_wells(image: Image.Image, original: Image.Image, text_reference: Image.Image) -> dict:
    """Restore the two parchment header wells using text-shaped donor fills."""

    mask = reference_text_mask(text_reference, HEADER_MASK_REGIONS, radius=4)
    left_mask = np.zeros_like(mask)
    right_mask = np.zeros_like(mask)
    left_mask[39:73, 92:158] = mask[39:73, 92:158]
    right_mask[39:73, 337:478] = mask[39:73, 337:478]
    left_count = blend_masked_donor(image, original, left_mask, dx=70, dy=0)
    right_count = blend_masked_donor(image, original, right_mask, dx=-150, dy=0)
    return {
        "recipe": "text-shaped same-row parchment donor fills over preserved original texture",
        "regions": [
            {"name": "date_header", "target": [92, 39, 158, 73], "donor_offset": [70, 0], "masked_pixels": left_count},
            {"name": "ingame_date_header", "target": [337, 39, 478, 73], "donor_offset": [-150, 0], "masked_pixels": right_count},
        ],
    }


def restore_title_wall(image: Image.Image, original: Image.Image, text_reference: Image.Image) -> dict:
    """Rebuild the brick rectangle behind the large Save/Load title.

    The clean bottom-right wall shares the upper wall's measured masonry phase
    (target row 35 aligns with donor row 553; two courses repeat every 20
    pixels).  A tight rectangle is copied so the replacement is continuous
    masonry rather than glyph-shaped islands, then all four edges are feathered
    back into the untouched original artwork.  The horizontal phase alignment
    makes the top/bottom transitions effectively invisible; the vertical side
    feather hides the wall's irregular left edge.
    """

    x0, y0, x1, y1 = 610, 33, 743, 88
    src = np.asarray(original.convert("RGB"))
    before = np.asarray(image.convert("RGB")).copy()
    donor = before.copy()
    for y in range(y0, y1):
        source_y = 553 + ((y - 35) % 20)
        donor[y, x0:x1] = src[source_y, x0:x1]

    # Raised-cosine edge feather: three pixels at the sides, two at top/bottom.
    alpha = np.ones((y1 - y0, x1 - x0), dtype=np.float32)
    width, height = x1 - x0, y1 - y0
    fx, fy = 5.0, 3.0
    for yy in range(height):
        for xx in range(width):
            ax = min(1.0, (xx + 1) / fx, (width - xx) / fx)
            ay = min(1.0, (yy + 1) / fy, (height - yy) / fy)
            alpha[yy, xx] = min(ax, ay)
    full_alpha = np.zeros(before.shape[:2], dtype=np.float32)
    full_alpha[y0:y1, x0:x1] = alpha
    alpha3 = full_alpha[:, :, None]
    merged = before.astype(np.float32) * (1.0 - alpha3) + donor.astype(np.float32) * alpha3
    image.paste(Image.fromarray(np.clip(np.rint(merged), 0, 255).astype(np.uint8), "RGB"), (0, 0))
    return {
        "recipe": "tight phase-aligned bottom-wall rectangle with feathered edges",
        "target": [x0, y0, x1, y1],
        "vertical_period": 20,
        "source_phase_row": 553,
        "edge_feather_pixels": [fx, fy],
    }


def restore_menu_parchment_strip(
    image: Image.Image,
    original: Image.Image,
    text_reference: Image.Image,
    row: int,
) -> dict:
    """Restore text-shaped contamination above one menu plaque.

    Most of this strip is clean original parchment, so replacing the whole
    rectangle creates a visible patch.  Instead the save-referenced Japanese
    mask is filled from the clean parchment band y176-192.  Unmasked diagonal
    parchment grain remains pixel-original.
    """

    regions = [MENU_STRIP_MASK_REGIONS[row]]
    mask = reference_text_mask(text_reference, regions, radius=4)
    dy = -27 - row * 40
    count = blend_masked_donor(image, original, mask, dx=0, dy=dy)
    return {
        "target": list(MENU_STRIP_MASK_REGIONS[row]),
        "donor_offset": [0, dy],
        "masked_pixels": count,
    }


def _noise_for_shape(shape: tuple[int, int], seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    height, width = shape
    noise = rng.normal(0.0, 1.0, (height, width, 3)).astype(np.float32)
    noise[:, :, 0] *= 4.5
    noise[:, :, 1] *= 3.5
    noise[:, :, 2] *= 3.5
    # Sparse dark/light mineral speckles imitate the original baked brick grain.
    dark = rng.random((height, width, 1)) < 0.035
    light = rng.random((height, width, 1)) < 0.020
    noise += dark * np.array([-19.0, -14.0, -12.0], dtype=np.float32)
    noise += light * np.array([9.0, 7.0, 6.0], dtype=np.float32)
    return noise


def draw_brick_plaque(image: Image.Image, row: int) -> dict:
    """Redraw one measured two-course menu brick plaque.

    The original plaques are simple tiled interface chrome rather than unique
    artwork.  Measurements from clean edges:
    outer x596-743, interior x598-741, top highlight y220/230, mortar y229/239,
    top-row joints x614+16n, bottom-row staggered joints x606+16n.
    """

    arr = np.asarray(image.convert("RGB")).copy()
    top = 216 + row * 40
    x_left, x_right = 596, 743  # inclusive outer span; x742 is the dark right joint
    interior_x0, interior_x1 = 598, 742  # exclusive
    fill_y0 = top + 4       # y220
    mid_mortar = top + 13   # y229
    low_light = top + 14    # y230
    bottom_fill_y0 = top + 15  # y231
    bottom_fill_y1 = top + 23  # exclusive y239
    bottom_mortar = top + 23   # y239

    # Soft contact shadows around the plaque.  These are translucent in the
    # original and therefore depend on the already-restored parchment beneath.
    def blend_rect(box, color, alpha):
        x0, y0, x1, y1 = box
        region = arr[y0:y1, x0:x1].astype(np.float32)
        arr[y0:y1, x0:x1] = np.rint(region * (1.0 - alpha) + np.array(color, dtype=np.float32) * alpha).astype(np.uint8)

    # top edge shadow and side/bottom contact shadow
    blend_rect((x_left, top, x_right + 1, top + 4), (78, 50, 42), 0.28)
    blend_rect((x_left, top + 4, x_left + 2, bottom_mortar + 1), (75, 50, 45), 0.42)
    blend_rect((x_left, bottom_mortar + 1, x_right + 1, bottom_mortar + 2), (75, 50, 42), 0.24)

    # Fill the two brick courses with deterministic fine grain.
    width = interior_x1 - interior_x0
    top_height = mid_mortar - (fill_y0 + 1)  # y221-228 inclusive as array rows
    # Highlight rows are slightly lighter and lower contrast.
    for y, height, base in [
        (fill_y0, 1, (228, 194, 188)),
        (fill_y0 + 1, 8, (216, 154, 144)),
        (low_light, 1, (226, 193, 187)),
        (bottom_fill_y0, 8, (216, 154, 144)),
    ]:
        noise = _noise_for_shape((height, width), 9100 + row * 37 + y)
        patch = np.clip(np.array(base, dtype=np.float32) + noise, 0, 255)
        arr[y:y + height, interior_x0:interior_x1] = np.rint(patch).astype(np.uint8)

    # Horizontal mortar and highlight structure.
    def noisy_line(y, x0, x1, base, seed, alpha_noise=5.0):
        noise = _noise_for_shape((1, x1 - x0), seed) * (alpha_noise / 7.0)
        patch = np.clip(np.array(base, dtype=np.float32) + noise, 0, 255)
        arr[y:y + 1, x0:x1] = np.rint(patch).astype(np.uint8)

    noisy_line(mid_mortar, interior_x0, interior_x1, (80, 58, 54), 9200 + row)
    noisy_line(bottom_mortar, interior_x0, interior_x1, (80, 58, 54), 9300 + row)

    # Vertical joints: top course is aligned to full bricks; bottom course is
    # staggered by half a brick.  A one-pixel joint plus slight per-pixel grain
    # matches the measured source geometry.
    for x in range(614, 727, 16):
        noisy_slice = arr[fill_y0:mid_mortar + 1, x].astype(np.float32)
        mortar = np.array((82, 59, 55), dtype=np.float32)
        arr[fill_y0:mid_mortar + 1, x] = np.rint(noisy_slice * 0.12 + mortar * 0.88).astype(np.uint8)
    for x in range(606, 735, 16):
        noisy_slice = arr[low_light:bottom_mortar + 1, x].astype(np.float32)
        mortar = np.array((82, 59, 55), dtype=np.float32)
        arr[low_light:bottom_mortar + 1, x] = np.rint(noisy_slice * 0.12 + mortar * 0.88).astype(np.uint8)

    # Outer right joint.  The left side remains a soft shadow in the source;
    # drawing a hard black line there would make the plaque heavier than the original.
    arr[fill_y0:bottom_mortar + 1, 742] = (78, 56, 52)

    image.paste(Image.fromarray(arr, "RGB"), (0, 0))
    return {
        "row": row,
        "outer_span": [x_left, top, x_right, bottom_mortar + 1],
        "interior": [interior_x0, fill_y0, interior_x1, bottom_mortar],
        "top_joints": list(range(614, 727, 16)),
        "bottom_joints": list(range(606, 735, 16)),
    }


def restore_menu_rows(image: Image.Image, original: Image.Image, text_reference: Image.Image) -> dict:
    reports = []
    for row in range(3):
        strip = restore_menu_parchment_strip(image, original, text_reference, row)
        plaque = draw_brick_plaque(image, row)
        reports.append({"strip": strip, "plaque": plaque})
    return {"recipe": "donor parchment strip plus procedurally rebuilt two-course brick plaque", "rows": reports}


def restore_logo_subtitle_band(image: Image.Image) -> dict:
    """Remove the tiny Japanese logo subtitle and restore green ribbon grain.

    The central ribbon is only nine pixels high.  Rather than smoothing it, the
    recipe resamples actual same-row green-ribbon pixels into the small text
    rectangle, preserving the original granular color distribution.  The apple
    at x719+ is outside the erase rectangle and is never modified.
    """

    arr = np.asarray(image.convert("RGB")).copy()
    x0, y0, x1, y1 = 592, 543, 719, 551
    rng = np.random.default_rng(4412)
    donors_used = 0
    for y in range(y0, y1):
        row = arr[y, 586:724].astype(np.int16)
        r, g, b = row[:, 0], row[:, 1], row[:, 2]
        clean = (g > r + 22) & (g > b + 4) & (r < 165) & (g > 115)
        clean_indices = np.flatnonzero(clean)
        if len(clean_indices) >= 5:
            choices = rng.choice(clean_indices, size=x1 - x0, replace=True)
            arr[y, x0:x1] = row[choices].astype(np.uint8)
            donors_used += len(clean_indices)
        else:
            # Conservative fallback: median of greenish pixels, or of the row.
            green = row[clean] if len(clean_indices) else row
            arr[y, x0:x1] = np.rint(np.median(green, axis=0)).astype(np.uint8)
    image.paste(Image.fromarray(arr, "RGB"), (0, 0))
    return {
        "recipe": "same-row green-ribbon grain resampling; apple preserved",
        "target": [x0, y0, x1, y1],
        "donor_pixels_available": int(donors_used),
    }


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


def draw_styled_ui_text(
    base: Image.Image,
    center: tuple[float, float],
    text: str,
    font,
    theme: dict,
    fill_mode: str,
    outer_stroke: int,
    inner_white_stroke: int = 0,
) -> dict:
    """Draw one period-style outlined UI label with a vertical-gradient fill."""

    xy = text_position_for_center(font, text, center[0], center[1], outer_stroke)
    _draw_shadowed_shape(
        base,
        xy,
        text,
        font,
        theme["outer"],
        outer_stroke,
        theme["shadow"],
    )
    draw = ImageDraw.Draw(base)
    # Outermost colored silhouette.
    draw.text(xy, text, font=font, fill=theme["outer"], stroke_width=outer_stroke, stroke_fill=theme["outer"])
    if inner_white_stroke:
        draw.text(xy, text, font=font, fill=WHITE, stroke_width=inner_white_stroke, stroke_fill=WHITE)
    if fill_mode == "white":
        _composite_text_fill(base, xy, text, font, fill=WHITE)
    elif fill_mode == "title":
        _composite_text_fill(
            base,
            xy,
            text,
            font,
            gradient=(theme["title_top"], theme["title_mid"], theme["title_bottom"]),
        )
    elif fill_mode == "hover":
        _composite_text_fill(
            base,
            xy,
            text,
            font,
            gradient=(theme["hover_top"], theme["hover_top"], theme["hover_bottom"]),
        )
    else:
        raise ValueError(f"unknown fill mode {fill_mode!r}")
    return {"text": text, "xy": list(xy), "center": list(center), "fill_mode": fill_mode, "outer_stroke": outer_stroke}


def render_screen(source: Path, output: Path, book: FontBook) -> dict:
    filename = source.name
    theme_name = "save" if filename.startswith("save_") else "load"
    theme = THEMES[theme_name]
    is_button_definition = filename.endswith("_btn.jpg")

    original = Image.open(source).convert("RGB")
    image = original.copy()
    # The save and load templates are pixel-aligned.  Save's orange outlines
    # are easier to segment than load's blue-on-blue outlines, so this file is
    # the canonical reference for the shape of the original Japanese labels.
    reference_path = source.parent / "save_bg01.jpg"
    text_reference = Image.open(reference_path).convert("RGB") if reference_path.exists() else original

    restoration = {
        "headers": restore_header_wells(image, original, text_reference),
        "title_wall": restore_title_wall(image, original, text_reference),
        "menus": restore_menu_rows(image, original, text_reference),
        "logo_subtitle_band": restore_logo_subtitle_band(image),
    }

    text_report = {"headers": [], "title": None, "menus": [], "logo_subtitle": None}

    # Header pair.  Trebuchet Bold 20 matches the compact rounded UI face while
    # keeping the longer English second heading comfortably inside the column.
    header_font = book.font("ui_bold", 22)
    for text, center in [
        ("Date", (124.0, 56.5)),
        ("In-Game Date", (405.5, 56.5)),
    ]:
        text_report["headers"].append(
            draw_styled_ui_text(image, center, text, header_font, theme, "white", outer_stroke=2)
        )

    # Large screen title.  The original uses a colored gradient inside a white
    # inner keyline and a saturated outer keyline, unlike the solid-white small labels.
    title_font = book.font("ui_bold", 30)
    title_text = "Save Slots" if theme_name == "save" else "Load Slots"
    text_report["title"] = draw_styled_ui_text(
        image,
        (672.0, 59.0),
        title_text,
        title_font,
        theme,
        "title",
        outer_stroke=3,
        inner_white_stroke=1,
    )

    # Menu labels.  Normal screens use solid white fills; the btndef variant is
    # the hover source image and uses the measured yellow-orange hover fill.
    menu_font = book.font("ui_bold", 21)
    fill_mode = "hover" if is_button_definition else "white"
    for row, (text, center_y) in enumerate([
        ("Back to Game", 224.0),
        ("Back to Title", 264.0),
        ("Exit Game", 304.0),
    ]):
        report = draw_styled_ui_text(
            image,
            (669.5, center_y),
            text,
            menu_font,
            theme,
            fill_mode,
            outer_stroke=2,
        )
        report["row"] = row
        text_report["menus"].append(report)

    # Tiny localized logo subtitle.  At this reproduction size the locked full
    # subtitle fits only at 6px; this mirrors the original, whose subtitle is
    # also a very small green-on-green brand line beneath the English logo.
    subtitle_font = book.font("compact_bold", 6)
    subtitle = "One Thousand and One Nights at the Rolling Apple"
    sx, sy = text_position_for_center(subtitle_font, subtitle, 656.0, 546.7, 0)
    subtitle_draw = ImageDraw.Draw(image)
    subtitle_draw.text((sx, sy), subtitle, font=subtitle_font, fill=SUBTITLE_GREEN, stroke_width=1, stroke_fill=WHITE)
    text_report["logo_subtitle"] = {
        "text": subtitle,
        "xy": [sx, sy],
        "font_family": "compact_bold",
        "font_size": 6,
        "note": "full locked subtitle rendered at the tiny reproduction size used by this screen logo",
    }

    output.parent.mkdir(parents=True, exist_ok=True)
    save_opaque_jpeg(image, output)

    return {
        "file": filename,
        "theme": theme_name,
        "button_definition_hover_source": is_button_definition,
        "script_tag": ":c opaque JPEG; no embedded-alpha mask present",
        "source_size": list(original.size),
        "output_size": list(image.size),
        "output_sha256": sha256(output),
        "restoration": restoration,
        "text": text_report,
        "fonts": {
            "header": {"family": "ui_bold", "size": 22},
            "title": {"family": "ui_bold", "size": 30},
            "menus": {"family": "ui_bold", "size": 21},
            "logo_subtitle": {"family": "compact_bold", "size": 6},
        },
    }


def render_all(source_dir: Path, output_dir: Path, report_path: Path) -> dict:
    source_dir = Path(source_dir)
    output_dir = Path(output_dir)
    book = FontBook()
    files = {}
    errors = []
    for filename in SAVELOAD_FILES:
        try:
            files[filename] = render_screen(source_dir / filename, output_dir / filename, book)
        except Exception as exc:
            files[filename] = {"passed": False, "error": str(exc)}
            errors.append(f"{filename}: {exc}")
    report = {
        "format": "princess-holiday-saveload-render-report-v1",
        "source_dir": str(source_dir),
        "output_dir": str(output_dir),
        "file_count": len(SAVELOAD_FILES),
        "passed": not errors,
        "errors": errors,
        "font_paths": book.describe(),
        "files": files,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--only", help="render just one named file (for iterative QA)")
    args = parser.parse_args()
    if args.only:
        book = FontBook()
        result = render_screen(Path(args.source_dir) / args.only, Path(args.output_dir) / args.only, book)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    report = render_all(args.source_dir, args.output_dir, args.report)
    print(f"rendered {report['file_count']} save/load files; passed={report['passed']}")
    print(f"report: {args.report}")
    if not report["passed"]:
        for error in report["errors"]:
            print("error:", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())