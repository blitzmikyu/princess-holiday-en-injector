"""NSA/SAR archive extraction for the kotohako PC injector toolkit.

Supports the two archive table variants seen across the four covered games:

* variant "sar" (SarReader layout): u16be num_files, u32be base_offset,
  entries name\0 + u8 type + u32be offset + u32be length + u32be original_length.
  File bytes live at base_offset + offset, compressed length `length`.
  Compression types: 0 = raw. Type 1 (NSA-LZSS) is not needed by any of the
  covered games (all entries are raw in their archives).

* variant "nsa2" (Tsuki wa Higashi quirk): u32be num_files, u32be base_offset,
  same per-entry layout, but data begins two bytes after base+offset
  (a quirk of the original archiver; reverse-engineered 2026-12-15).

* variant "ns2ph" (Princess Holiday, script starts with ``ns2``): one leading
  padding byte, then the classic sar layout (u16be count, u32be stored base).
  Absolute payload positions are nsa_offset(1) + stored_base + relative_offset.

Only type-0 (raw) entries are extracted; that covers 100% of the image
entries in the covered games. A clear error is raised for anything else.
"""
from __future__ import annotations

import struct
from pathlib import Path


class ArchiveError(RuntimeError):
    pass


def parse_sar(path):
    """Parse the classic SarReader table. Returns (entries, base)."""
    entries = []
    with open(path, "rb") as f:
        head = f.read(6)
        if len(head) < 6:
            raise ArchiveError(f"{path}: too small to be an NSA/SAR archive")
        num, base = struct.unpack(">HI", head)
        for _ in range(num):
            name = b""
            while True:
                ch = f.read(1)
                if not ch:
                    raise ArchiveError(f"{path}: truncated entry table")
                if ch == b"\x00":
                    break
                name += ch
            rest = f.read(13)
            if len(rest) < 13:
                raise ArchiveError(f"{path}: truncated entry table")
            ctype = rest[0]
            off, length, olen = struct.unpack(">III", rest[1:13])
            entries.append({
                "name": name.decode("cp932", "replace"),
                "type": ctype,
                "offset": off,
                "length": length,
                "original_length": olen,
            })
    return entries, base


def parse_nsa2(path):
    """Parse the Tsuki wa Higashi variant table. Returns (entries, base)."""
    size = Path(path).stat().st_size
    with open(path, "rb") as f:
        head = f.read(8)
        if len(head) < 8:
            raise ArchiveError(f"{path}: too small")
        num, base = struct.unpack(">II", head)
        f.seek(8)
        hdr = f.read(base - 8)
    entries = []
    pos = 0
    for _ in range(num):
        end = hdr.index(b"\x00", pos)
        name = hdr[pos:end].decode("cp932", "replace")
        pos = end + 1
        if pos + 13 > len(hdr):
            rem = hdr[pos:] + b"\x00" * (13 - (len(hdr) - pos))
            ctype = rem[0]
            off, ln, orig = struct.unpack(">III", rem[1:13])
            entries.append({"name": name, "type": ctype, "offset": off,
                            "length": ln, "original_length": orig})
            break
        ctype = hdr[pos]
        off, ln, orig = struct.unpack(">III", hdr[pos + 1:pos + 13])
        pos += 13
        entries.append({"name": name, "type": ctype, "offset": off,
                        "length": ln, "original_length": orig})
    return entries, base


def parse_ns2ph(path):
    """Parse the Princess Holiday ns2 table: one padding byte, then sar layout.

    Returns (entries, base) where `base` is the absolute byte position of
    payload-relative-offset zero (i.e. 1 + stored_base).
    """
    entries = []
    with open(path, "rb") as f:
        pad = f.read(1)
        head = f.read(6)
        if len(head) < 6:
            raise ArchiveError(f"{path}: too small to be an NSA archive")
        num, stored_base = struct.unpack(">HI", head)
        for _ in range(num):
            name = b""
            while True:
                ch = f.read(1)
                if not ch:
                    raise ArchiveError(f"{path}: truncated entry table")
                if ch == b"\x00":
                    break
                name += ch
            rest = f.read(13)
            if len(rest) < 13:
                raise ArchiveError(f"{path}: truncated entry table")
            ctype = rest[0]
            off, length, olen = struct.unpack(">III", rest[1:13])
            entries.append({
                "name": name.decode("cp932", "replace"),
                "type": ctype,
                "offset": off,
                "length": length,
                "original_length": olen,
            })
    # data base: padding byte + stored base
    return entries, 1 + stored_base


def _validate(entries, base, file_size, data_shift=0):
    """Structural sanity check for a parsed table."""
    if not entries or len(entries) > 20000:
        return False
    if base <= 0 or base >= file_size:
        return False
    prev_end = 0
    for e in entries[:200]:
        name = e["name"]
        if not name or len(name) > 64:
            return False
        if not all(32 <= ord(c) < 127 or ord(c) >= 0x80 for c in name):
            return False
        if "." not in name:
            return False
        if e["length"] <= 0 or e["length"] > file_size:
            return False
        start = base + e["offset"] + data_shift
        if start < 0 or start + e["length"] > file_size:
            return False
    return True


def detect_variant(path):
    """Determine the table variant by structural validation.

    Tries each candidate layout and accepts the first whose table parses with
    printable names and in-range payload positions. The layouts are ambiguous
    in their first bytes (a sar u16 count can alias the ns2ph padding+count),
    so validation against the actual file size is the reliable discriminator.
    """
    file_size = Path(path).stat().st_size
    candidates = []
    with open(path, "rb") as f:
        head = f.read(8)
    if len(head) < 8:
        raise ArchiveError(f"{path}: too small")

    # Order matters: test the most specific layouts first.
    for variant, parser, shift in [
        ("nsa2", parse_nsa2, 2),
        ("ns2ph", parse_ns2ph, 0),
        ("sar", parse_sar, 0),
    ]:
        try:
            entries, base = parser(path)
        except Exception:
            continue
        if _validate(entries, base, file_size, shift):
            return variant
    raise ArchiveError(
        f"{path}: no NSA/SAR table variant validated structurally; "
        "this does not look like a supported archive"
    )


def list_entries(path, variant=None):
    variant = variant or detect_variant(path)
    if variant == "sar":
        return parse_sar(path)
    if variant == "nsa2":
        return parse_nsa2(path)
    if variant == "ns2ph":
        return parse_ns2ph(path)
    raise ArchiveError(f"unknown variant: {variant}")


def read_entry(path, entry, variant=None):
    """Read one entry's bytes. Only type-0 (raw) entries are supported."""
    variant = variant or detect_variant(path)
    if entry["type"] != 0:
        raise ArchiveError(
            f"{path}: entry {entry['name']} uses compression type {entry['type']}, "
            "which this toolkit does not support (none of the covered games need it)"
        )
    with open(path, "rb") as f:
        if variant == "sar":
            entries, base = parse_sar(path)
            f.seek(base + entry["offset"])
        elif variant == "ns2ph":
            entries, base = parse_ns2ph(path)
            f.seek(base + entry["offset"])
        else:
            entries, base = parse_nsa2(path)
            f.seek(base + entry["offset"] + 2)
        return f.read(entry["length"])


def extract_files(archive_path, names, outdir, variant=None):
    """Extract `names` (case-insensitive) from archive into outdir.

    Returns (written, missing). Files are written with their lowercase archive
    names. `names` may be a list of archive filenames or None for everything.
    """
    variant = variant or detect_variant(archive_path)
    entries, base = list_entries(archive_path, variant)
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    if names is not None:
        wanted = {n.lower() for n in names}
    else:
        wanted = None
    written, missing = [], []
    found = set()
    with open(archive_path, "rb") as f:
        blob = f.read()
    for e in entries:
        key = e["name"].lower()
        if wanted is not None and key not in wanted:
            continue
        if e["type"] != 0:
            raise ArchiveError(
                f"{archive_path}: entry {e['name']} uses compression type {e['type']}; unsupported"
            )
        if variant == "nsa2":
            start = base + e["offset"] + 2
        else:
            start = base + e["offset"]
        data = blob[start:start + e["length"]]
        out = outdir / key
        out.write_bytes(data)
        written.append(key)
        found.add(key)
    if wanted is not None:
        missing = sorted(wanted - found)
    return written, missing
