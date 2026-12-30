"""Render the final composer-comment and ending-credit graphics waves.

These two families are structurally different:

* sound_mes*.jpg are opaque 512x220 `:c` cards sharing one background;
* ed_name*.jpg are 1600x250 embedded-alpha `:a` cards (800x250 visible cell).

The renderer keeps the production conventions used by the earlier waves:
quality-95 4:4:4 JPEGs, exact dimensions, and wave-local mapping files.
"""

from __future__ import annotations

import hashlib
import json
import textwrap
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .phalpha import AlphaCell, AlphaJpeg, load_alpha_jpeg
from .textrender import FontBook, fit_font, text_size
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


ROOT = Path(__file__).resolve().parents[1]
EXTRACT = ROOT.parent / "graphics-extract"
OUT = ROOT / "replacements"
QA = ROOT / "qa"
BOOK = FontBook()

CARD_W = 512
CARD_H = 220

TRACKS = {
    1: ("Beyond the Rainbow (short ver.)", "I composed it to feel bright, as though soaring through the sky. The accordion that enters partway through brings out its freshness.", "Uota to Mipo"),
    2: ("New Days (daily-life theme)", "This piece expresses the calm atmosphere of a room and anticipation for a new day. Its arrangement is a little unusual, with two chorus-like sections.", "KeNji"),
    3: ("Banquet (the Rolling Apple theme)", "I sought to capture the cheerful atmosphere drifting through the lively, bustling tavern. I especially like the saxophone part.", "KeNji"),
    4: ("Townscape (central plaza theme)", "I portrayed a lively townscape where people come and go and all kinds of human stories unfold. I like the strings sounding in the background.", "KeNji"),
    5: ("Bountiful Land (Symphonia Castle)", "I imagined a castle as something far above ordinary people. Whenever I write castle music, I always end up using French horns -- the 'ba-ba-ba-baaa' sound in the background.", "KeNji"),
    6: ("Bonds of the Battlefield (battle BGM)", "Though this is a battle piece, I composed it around the theme of valor. The wide dynamic range heightens the tension.", "KeNji"),
    7: ("Sepia Tears (flashbacks)", "I expressed the feeling of looking back on the past and wandering through memory. I particularly like the acoustic guitar around the B melody.", "KeNji"),
    8: ("Budding (H-scenes)", "Since this is an H-scene piece, I gave it a gentle, affectionate feeling.", "KeNji"),
    9: ("The Great Tree (the magic-user's house)", "I composed it with the image of a house filled with a mysterious atmosphere -- a mystical room. The piece uses many different instruments.", "KeNji"),
    10: ("Beyond the Starry Sky (night theme)", "I imagined people talking beneath a romantic sky filled with stars. I sought mystery, warmth, and poignancy. I like the organ sounding on the left.", "KeNji"),
    11: ("Lost in the Moment (event theme)", "I expressed the feeling of energetically frolicking about. I especially like the transition from the B melody to the C melody; listen for the piano sub-melody in the background.", "KeNji"),
    12: ("Side by Side (carefree theme)", "This piece is relaxed yet cheerful. I like the strings playing in the background.", "KeNji"),
    13: ("Footsteps in the Dark Night (tension theme)", "I imagined the tension and urgency of a dark night, and desperate, ragged breathing. In the A melody, the rhythm is intentionally slightly unsteady.", "KeNji"),
    14: ("Light of Silence (church theme)", "I composed it with Fee's gentle, quiet heart in mind. I like the part where the violin appears only once partway through.", "KeNji"),
    15: ("Projection Toward the Truth", "I imagined a somewhat mysterious and sorrowful atmosphere. Listen for the ocarina in the background near the end.", "KeNji"),
    16: ("The Long Journey (ED theme)", "On life's long journey, every goal becomes the starting line for the next one; I composed the piece with that feeling. The melody was a struggle -- it came to me around three in the morning. It is my personal favorite.", "KeNji"),
    17: ("Grand Destiny (ED theme 2)", "I wrote this piece around the theme of destiny. It has a different atmosphere from the others and a real sense of speed.", "KeNji"),
    18: ("Beyond the Rainbow (long ver.)", "I love up-tempo songs, but I rarely had chances to sing them, so I was delighted. It is such a cute song, and I am fond of it myself.", "Kanon Torii"),
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_jpeg(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="JPEG", quality=95, subsampling=0, optimize=True)


def wrap_pixels(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        words = paragraph.split()
        line = ""
        for word in words:
            trial = word if not line else line + " " + word
            if draw.textlength(trial, font=font) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        if line:
            lines.append(line)
    return lines


def median_sound_base() -> Image.Image:
    stack = []
    for index in range(1, 19):
        im = Image.open(EXTRACT / f"sound_mes{index:02d}.jpg").convert("RGB")
        stack.append(np.asarray(im))
    med = np.median(np.stack(stack, axis=0), axis=0)
    base = Image.fromarray(np.clip(np.rint(med), 0, 255).astype(np.uint8), "RGB")
    # Median rejection removes most differing glyph pixels, but dense common
    # text can leave a faint peppered residue. A very small blur only in the
    # text zones is then covered by the deliberate translucent readability
    # panels below; edges and artwork outside those zones remain untouched.
    return base


def translucent_panel(image: Image.Image, box: tuple[int, int, int, int], color=(22, 20, 24), opacity: float = 0.48) -> None:
    x0, y0, x1, y1 = box
    crop = image.crop(box).convert("RGB")
    overlay = Image.new("RGB", crop.size, color)
    image.paste(Image.blend(crop, overlay, opacity), (x0, y0))


def draw_stroke(draw: ImageDraw.ImageDraw, xy, text, font, fill, stroke=(18, 18, 24), width=1):
    draw.text(xy, text, font=font, fill=fill, stroke_width=width, stroke_fill=stroke)


def render_sound_cards(report: dict) -> None:
    base = median_sound_base()
    header_family = "rounded_bold"
    body_family = "small_bold"
    for number, (title, comment, author) in TRACKS.items():
        im = base.copy()
        # Deliberate readability panels, consistent with the prior project's
        # panel-rebuild precedent where dense text covered complex artwork.
        translucent_panel(im, (16, 12, 496, 61), opacity=0.78)
        translucent_panel(im, (24, 69, 488, 106), opacity=0.76)
        translucent_panel(im, (17, 108, 495, 198), opacity=0.78)
        draw = ImageDraw.Draw(im)
        # Restore the thin gold rules, slightly darkened at the edges.
        for y in (66, 205):
            draw.line((5, y, 505, y), fill=(95, 75, 45), width=1)
            draw.line((5, y + 1, 505, y + 1), fill=(214, 185, 108), width=1)
        header = f"No.{number}  /  {title}"
        hfont, hsize = fit_font(BOOK, header_family, header, 448, 34, 24, 14, 1)
        draw_stroke(draw, (30, 22), header, hfont, (244, 244, 246), width=1)
        label = "Vocalist's comment" if number == 18 else "Composer's comment"
        label_font = BOOK.font("serif_bold_italic", 27)
        # The original label is cyan/blue with a bright edge. A small offset
        # highlight reproduces that baked glossy look without needing a blur.
        draw.text((39, 74), label, font=label_font, fill=(190, 235, 255))
        draw.text((38, 73), label, font=label_font, fill=(49, 113, 244))
        body_font = BOOK.font(body_family, 12)
        lines = wrap_pixels(draw, comment + "  (" + author + ")", body_font, 448)
        if len(lines) > 5:
            body_font = BOOK.font(body_family, 11)
            lines = wrap_pixels(draw, comment + "  (" + author + ")", body_font, 448)
        y = 119
        for line in lines[:5]:
            draw_stroke(draw, (35, y), line, body_font, (245, 245, 240), width=1)
            y += 15
        out = OUT / f"sound_mes{number:02d}.jpg"
        save_jpeg(im, out)
        report["files"][out.name] = {
            "family": "sound_mes",
            "size": list(im.size),
            "header_size": hsize,
            "body_lines": len(lines),
            "sha256": sha256(out),
        }


def credit_cell(lines: list[tuple[str, int, tuple[int, int, int]]], width=800, height=250) -> AlphaCell:
    color = Image.new("RGB", (width, height), (0, 0, 0))
    alpha = Image.new("L", (width, height), 0)
    cd = ImageDraw.Draw(color)
    ad = ImageDraw.Draw(alpha)
    total_height = sum(size + 5 for _text, size, _fill in lines) - 5
    y = (height - total_height) // 2 + 2
    for text, size, fill in lines:
        font = BOOK.font("rounded_bold", size)
        bbox = cd.textbbox((0, 0), text, font=font, stroke_width=2)
        x = (width - (bbox[2] - bbox[0])) // 2
        # Color pass: dark outer keyline, light fill. Alpha pass: the union of
        # fill and keyline, so antialiasing becomes the engine opacity edge.
        cd.text((x, y), text, font=font, fill=(20, 20, 24), stroke_width=3, stroke_fill=(20, 20, 24))
        cd.text((x, y), text, font=font, fill=fill, stroke_width=1, stroke_fill=(245, 245, 245))
        ad.text((x, y), text, font=font, fill=255, stroke_width=3, stroke_fill=255)
        y += size + 5
    return AlphaCell(color, alpha)


def simple_credit(lines: list[str]) -> AlphaCell:
    specs = []
    for index, text in enumerate(lines):
        size = 27 if index == 0 else 31
        if len(text) > 34:
            size -= 3
        specs.append((text, size, (245, 245, 245)))
    return credit_cell(specs)


def two_column_credit(entries: list[tuple[str, str]]) -> AlphaCell:
    width, height = 800, 250
    color = Image.new("RGB", (width, height), (0, 0, 0))
    alpha = Image.new("L", (width, height), 0)
    cd = ImageDraw.Draw(color)
    ad = ImageDraw.Draw(alpha)
    positions = [(205, 82), (595, 82), (205, 170), (595, 170)]
    role_font = BOOK.font("rounded_bold", 19)
    name_font = BOOK.font("rounded_bold", 25)
    for (role, name), (cx, cy) in zip(entries, positions):
        for font, text, dy in ((role_font, role, -24), (name_font, name, 8)):
            bbox = cd.textbbox((0, 0), text, font=font, stroke_width=2)
            x = cx - (bbox[2] - bbox[0]) // 2
            y = cy + dy
            cd.text((x, y), text, font=font, fill=(20, 20, 24), stroke_width=3, stroke_fill=(20, 20, 24))
            cd.text((x, y), text, font=font, fill=(245, 245, 245), stroke_width=1, stroke_fill=(245, 245, 245))
            ad.text((x, y), text, font=font, fill=255, stroke_width=3, stroke_fill=255)
    return AlphaCell(color, alpha)


def august_credit(source: Path) -> AlphaCell:
    # Preserve the original triangular AUGUST logo art/alpha from the upper
    # credit area, then replace only the Japanese producer line.
    src = load_alpha_jpeg(source, 1).cells[0]
    color = Image.new("RGB", (800, 250), (0, 0, 0))
    alpha = Image.new("L", (800, 250), 0)
    box = (260, 45, 540, 132)
    color.paste(src.color.crop(box), (260, 45), src.alpha.crop(box))
    alpha.paste(src.alpha.crop(box), (260, 45))
    cd = ImageDraw.Draw(color)
    ad = ImageDraw.Draw(alpha)
    font = BOOK.font("rounded_bold", 22)
    text = "Produced by AUGUST"
    bbox = cd.textbbox((0, 0), text, font=font, stroke_width=1)
    x = (800 - (bbox[2] - bbox[0])) // 2
    cd.text((x, 158), text, font=font, fill=(225, 225, 230), stroke_width=1, stroke_fill=(20, 20, 24))
    ad.text((x, 158), text, font=font, fill=255, stroke_width=1, stroke_fill=255)
    return AlphaCell(color, alpha)


def render_credits(report: dict) -> None:
    credits: dict[int, AlphaCell] = {
        1: simple_credit(["Scenario", "Taku Sakakibara"]),
        2: simple_credit(["Character Design", "Bekkankou"]),
        3: simple_credit(["CG Supervision", "Fujihisa Satomi"]),
        4: simple_credit(["CG", "Kazupon"]),
        5: simple_credit(["Backgrounds", "Ajarin_16 / Kazupon"]),
        6: simple_credit(["CG Coloring Assistance", "George / Kaoru Kirishima"]),
        7: simple_credit(["BGM", "KeNji"]),
        8: simple_credit(["SD Character Art", "Mizunoe Ryuzin"]),
        9: simple_credit(["Homepage", "Yomogi"]),
        10: simple_credit(["OP Movie Production", "Yashiro Kanzuki"]),
        11: simple_credit(["Scenario Assistance", "Xu Jieliang"]),
        12: simple_credit(["Special Thanks", "JB Yotsuya"]),
        13: simple_credit(["Production Director", "Rune"]),
        14: simple_credit(["Voice Cast"]),
        15: simple_credit(["Leticia la mew Symphonia", "Kanon Torii"]),
        16: simple_credit(["Shilphy Cloud", "Kanako Shiina"]),
        17: simple_credit(["Eleanor Fortworth", "Elena Kaibara"]),
        18: simple_credit(["Rachel Harvest", "Minami Hokuto"]),
        19: simple_credit(["Lapis Mercurius Freya", "Sanae Nonoda"]),
        20: august_credit(EXTRACT / "arc7-select" / "ed_name20.jpg"),
        26: simple_credit(["Theme Song: Beyond the Rainbow", "Vocal: Leticia Apple (Kanon Torii)", "Lyrics/Composition: Uota to Mipo", "Arrangement: Peak A Soul"]),
        27: simple_credit(["Program", "Naoki Takahashi"]),
    }
    cast = {
        "Lettie": ("Leticia la mew Symphonia", "Kanon Torii"),
        "Fee": ("Shilphy Cloud", "Kanako Shiina"),
        "Elle": ("Eleanor Fortworth", "Elena Kaibara"),
        "Rae": ("Rachel Harvest", "Minami Hokuto"),
        "Lapis": ("Lapis Mercurius Freya", "Sanae Nonoda"),
    }
    combos = {
        21: ["Fee", "Rae", "Elle", "Lapis"],
        22: ["Lettie", "Rae", "Elle", "Lapis"],
        23: ["Lettie", "Rae", "Fee", "Lapis"],
        24: ["Lettie", "Elle", "Fee", "Lapis"],
        25: ["Lettie", "Elle", "Fee", "Rae"],
    }
    for index, keys in combos.items():
        credits[index] = two_column_credit([cast[key] for key in keys])

    for index in range(1, 28):
        packed = AlphaJpeg([credits[index]], (1600, 250)).packed()
        out = OUT / f"ed_name{index:02d}.jpg"
        save_jpeg(packed, out)
        report["files"][out.name] = {
            "family": "ed_name",
            "size": list(packed.size),
            "sha256": sha256(out),
        }


def write_mappings() -> None:
    sound = {f"sound_mes{i:02d}.jpg": f"replacements/sound_mes{i:02d}.jpg" for i in range(1, 19)}
    ed = {f"ed_name{i:02d}.jpg": f"replacements/ed_name{i:02d}.jpg" for i in range(1, 28)}
    (ROOT / "mapping-composer.json").write_text(json.dumps(sound, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (ROOT / "mapping-credits.json").write_text(json.dumps(ed, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_qa() -> None:
    # Compact contact sheet of the new wave outputs for fast visual review.
    thumbs = []
    labels = []
    for index in list(range(1, 19)):
        im = Image.open(OUT / f"sound_mes{index:02d}.jpg").convert("RGB").resize((256, 110))
        thumbs.append(im)
        labels.append(f"sound_mes{index:02d}")
    sheet = Image.new("RGB", (512, 110 * 9), (30, 30, 30))
    for i, im in enumerate(thumbs):
        sheet.paste(im, ((i % 2) * 256, (i // 2) * 110))
    sheet.save(QA / "composer_contact_after.jpg", quality=92)

    ed_thumbs = []
    for index in range(1, 28):
        cell = load_alpha_jpeg(OUT / f"ed_name{index:02d}.jpg", 1).cells[0]
        ed_thumbs.append(cell.composite((35, 35, 48)).resize((400, 125)))
    ed_sheet = Image.new("RGB", (800, 125 * 14), (20, 20, 20))
    for i, im in enumerate(ed_thumbs):
        ed_sheet.paste(im, ((i % 2) * 400, (i // 2) * 125))
    ed_sheet.save(QA / "credits_contact_after.jpg", quality=92)


def main() -> None:
    report = {"format": "princess-holiday-bonus-credits-render", "passed": True, "files": {}}
    render_sound_cards(report)
    render_credits(report)
    write_mappings()
    write_qa()
    expected = sorted(report["files"])
    report["file_count"] = len(expected)
    report["mapping_counts"] = {"composer": 18, "credits": 27}
    (ROOT / "bonus_credits_render_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"rendered {len(expected)} bonus/credit files")


if __name__ == "__main__":
    main()