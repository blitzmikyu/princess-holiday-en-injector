"""Shared library for the kotohako NScripter PC injector toolkits.

This module contains the game-independent machinery:

* nscript.dat decode/encode (XOR 0x84 + cp932)
* translation-table-driven script rebuild (pagination, csel handling)
* per-game postprocess steps driven by declarative rule tables
* user-install discovery and validation

The per-game content (translations, name tables, substitution rules) ships as
data files inside each game's toolkit directory; nothing in the toolchain
contains original game content.
"""
from __future__ import annotations

import hashlib
import json
import re
import textwrap
from pathlib import Path

XOR_KEY = 0x84


# --------------------------------------------------------------------------
# nscript.dat primitives (mirrors tools/nscripter_tools.py, self-contained
# so the toolkit does not depend on the kotohako repo layout)

def decode_bytes(data: bytes) -> str:
    return bytes(b ^ XOR_KEY for b in data).decode("cp932", errors="replace")


def encode_text(text: str) -> bytes:
    return bytes(b ^ XOR_KEY for b in text.encode("cp932", errors="replace"))


def load_script(path) -> str:
    return decode_bytes(Path(path).read_bytes())


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --------------------------------------------------------------------------
# cp932 sanitizer (same policy as tools/bgi_script.sanitize_cp932 used by the
# original build chain: characters outside cp932 are replaced so encoding
# never fails)

def sanitize_cp932(text: str) -> str:
    return text.encode("cp932", errors="replace").decode("cp932")


# --------------------------------------------------------------------------
# build_patches nscripter replication (verbatim algorithm copy; do not modify
# semantics — byte parity with the released translations depends on it)

CSEL_ENTRY_RE = re.compile(r'"((?:[^"]|"")*)",(\*[A-Za-z0-9_]+)')


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def rebuild_csel(row, original_lines=None, end=None):
    source = row.get("source") or ""
    entries = list(CSEL_ENTRY_RE.findall(source))
    if not entries or not source.strip().startswith('"'):
        return (None, None)
    target = (row.get("target") or "").strip()
    choices = [c.strip() for c in target.split(" / ")] if " / " in target else [c.strip() for c in target.split("/")]
    new_end = end
    if original_lines is not None and end is not None:
        while len(entries) < len(choices) and new_end < len(original_lines):
            nl = original_lines[new_end]
            m = CSEL_ENTRY_RE.search(nl)
            if not nl.strip().startswith('"') or not m:
                break
            entries.append((m.group(1), m.group(2)))
            new_end += 1
    if len(choices) != len(entries) or len(entries) < 2:
        return ("fallback", end)
    out = []
    for i, (choice, (_, label)) in enumerate(zip(choices, entries)):
        clean = sanitize_cp932(choice).replace('"', "'")
        comma = "," if i < len(entries) - 1 else ""
        out.append(f'"{clean}",{label}{comma}')
    return (out, new_end)


def expand_stripped_rows(rows):
    """Re-express stripped toolkit rows in the schema build_nscripter consumes.

    Toolkit rows carry csel_labels/color_prefix instead of Japanese source
    text. The builder reads row['source'] only for csel structure detection
    and color prefixes; we synthesize a minimal source carrying exactly that
    structural information. The Japanese choice text itself is never needed:
    choice labels are ASCII engine symbols and the replacement text comes
    from the target; overflow entry lines are read from the user's own script.
    """
    out = []
    for r in rows:
        nr = dict(r)
        labels = nr.pop("csel_labels", None)
        color = nr.pop("color_prefix", None)
        if labels:
            # labels already carry their leading '*' (captured from the
            # original script structure at packaging time)
            nr["source"] = ",".join(f'"",{label}' for label in labels)
        elif color:
            nr["source"] = color
        elif "source" not in nr:
            nr["source"] = ""
        out.append(nr)
    return out


def build_nscripter(script_path, rows, output_path, page_lines=3):
    """Rebuild an XOR-encoded nscript.dat with translation rows applied.

    `rows` is a list of dicts (already filtered/normalized by the caller).
    Byte parity with tools/build_patches.py nscripter is a hard requirement.
    """
    if page_lines < 1:
        raise ValueError("page_lines must be positive")
    original_lines = load_script(script_path).splitlines()
    by_span = {}
    for row in rows:
        if row.get("target") and row.get("line_start") and row.get("line_end"):
            by_span[(int(row["line_start"]), int(row["line_end"]))] = row
    output_lines = []
    line_no = 1
    translated = 0
    fallback = 0
    while line_no <= len(original_lines):
        match = None
        for end in range(line_no, min(len(original_lines), line_no + 80) + 1):
            if (line_no, end) in by_span:
                match = ((line_no, end), by_span[(line_no, end)])
                break
        if not match:
            output_lines.append(original_lines[line_no - 1])
            line_no += 1
            continue
        (start, end), row = match
        target = sanitize_cp932(row["target"].strip())
        color_prefix = ""
        color_match = re.match(r"^#[0-9A-Fa-f]{6}", row.get("source") or "")
        if color_match:
            color_prefix = color_match.group(0)
            if target.startswith(color_prefix):
                target = target[len(color_prefix):]
        csel_lines, csel_end = rebuild_csel(row, original_lines, end)
        if csel_lines == "fallback":
            output_lines.extend(original_lines[start - 1:end])
            fallback += 1
            line_no = end + 1
            continue
        if csel_lines:
            output_lines.extend(csel_lines)
            translated += 1
            line_no = csel_end + 1
            continue
        wrapped = textwrap.wrap(target, width=40, break_long_words=False, break_on_hyphens=False) or [""]
        for i in range(len(wrapped) - 1):
            if wrapped[i] and not wrapped[i].endswith((" ", "-")):
                wrapped[i] += " "
        for idx, chunk in enumerate(wrapped):
            end_of_page = (idx % page_lines == page_lines - 1) or (idx == len(wrapped) - 1)
            suffix = "\\" if end_of_page else ""
            if idx == 0 and color_prefix:
                output_lines.append(color_prefix + chunk + suffix)
            else:
                output_lines.append((">" + chunk + suffix) if chunk else suffix)
        translated += 1
        line_no = end + 1
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(encode_text("\n".join(output_lines) + "\n"))
    return translated, fallback
