"""Font resolution for the kotohako PC injector toolkits.

The validated translation builds rasterized replacement text with specific
fonts. Resolution order, per logical family:

1. a font file shipped inside the toolkit's fonts/ directory (only
   freely-redistributable faces such as DejaVu are ever shipped);
2. a host font at a well-known per-platform path (Windows system fonts —
   present on any Windows machine, never redistributed by us);
3. the bundled DejaVu fallback.

Binary Pot's pipeline is entirely DejaVu-based and therefore byte-exact
everywhere. Princess Holiday / Operation Sanctuary / August Fan Box were
built on a Windows host with Trebuchet/Tahoma/Yu Gothic faces: byte-exact
reproduction of the released overlays requires those host fonts (present on
a normal Windows install). On hosts without them, rendering falls back to
DejaVu and output remains fully typeset and correct-looking, but compressed
bytes will differ from the released build — a documented, benign difference.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def windows_fonts_dir() -> Path | None:
    if sys.platform.startswith("win"):
        win = os.environ.get("WINDIR", r"C:\Windows")
        return Path(win) / "Fonts"
    # WSL hosts the Windows font directory through the automount
    for cand in (Path("/mnt/c/Windows/Fonts"),):
        if cand.exists():
            return cand
    return None


def resolve_font(family_candidates, toolkit_fonts_dir: Path | None = None):
    """Return the first existing path from a candidate list.

    Candidates may be absolute paths or 'toolkit:'-prefixed names resolved
    inside the toolkit fonts directory.
    """
    for cand in family_candidates:
        cand = str(cand)
        if cand.startswith("toolkit:") and toolkit_fonts_dir is not None:
            p = toolkit_fonts_dir / cand[len("toolkit:"):]
            if p.exists():
                return p
        else:
            p = Path(cand)
            if p.exists():
                return p
    return None
