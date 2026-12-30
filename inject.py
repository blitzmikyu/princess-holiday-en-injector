#!/usr/bin/env python3
"""kotohako NScripter PC translation injector.

Applies a kotohako English translation data pack to a legally-owned copy of
the game on the user's own machine. The toolkit ships no original game
content: it reads the user's own nscript.dat and NSA/SAR archives, injects
the English script translation, typesets translated image replacements, and
writes a patched copy.

Usage:
    python3 inject.py --game-dir PATH_TO_GAME [--output-dir OUT] [--in-place]
                      [--skip-images] [--skip-script] [--keep-work]

Run from inside a game-specific toolkit directory (or pass --toolkit).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import injectlib  # noqa: E402
import nsaextract  # noqa: E402


def err(msg, code=1):
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(code)


def load_game_spec(toolkit_dir: Path) -> dict:
    spec_path = toolkit_dir / "game-spec.json"
    if not spec_path.exists():
        err(f"game spec not found: {spec_path} — run this tool from a game toolkit directory or pass --toolkit")
    return json.loads(spec_path.read_text(encoding="utf-8"))


def find_file_case_insensitive(directory: Path, name: str):
    """Find a file by case-insensitive name in a directory (non-recursive)."""
    if not directory.exists():
        return None
    lname = name.lower()
    for p in directory.iterdir():
        if p.is_file() and p.name.lower() == lname:
            return p
    return None


def validate_original_script(script_path: Path, spec: dict) -> None:
    expected = spec["original_nscript_sha256"]
    actual = injectlib.sha256_file(script_path)
    if actual != expected:
        err(
            f"{script_path} is not the original {spec['game_title']} script this translation targets.\n"
            f"  expected sha256: {expected}\n"
            f"  actual sha256:   {actual}\n"
            "The injection is keyed to one exact original script version. If your game is a\n"
            "different edition or already patched, install a clean original copy. If you are\n"
            "sure your copy is a legitimate unmodified original and it still does not match,\n"
            "report the actual hash to the translation project."
        )


def build_translation_rows(toolkit_dir: Path, spec: dict) -> list[dict]:
    """Load the stripped translation rows and reconstruct the minimal source
    structure the builder needs (csel choice rows and color-prefixed rows)."""
    rows = injectlib.read_jsonl(toolkit_dir / spec["translation_rows"])
    return rows


def build_rows_for_injection(rows, spec):
    """Normalize rows into the exact build-input form the validated chain uses.

    Applies the per-game input filtering and em-dash normalization replicated
    from the original rebuild drivers. Returns the row list consumed by
    build_nscripter (rows in the same schema build_patches expects).
    """
    chain = spec["script_chain"]
    out = []
    emdash_normalized = 0
    for row in rows:
        if chain.get("drop_var_rows") and "var:" in (row.get("notes") or ""):
            continue
        t = row.get("target") or ""
        if chain.get("drop_empty_target", True) and not t.strip():
            continue
        row = dict(row)
        if chain.get("emdash_to_double_hyphen") and "\u2014" in t:
            row["target"] = t.replace("\u2014", "--")
            emdash_normalized += 1
        out.append(row)
    return out, emdash_normalized


def run_script_injection(game_dir: Path, toolkit_dir: Path, spec: dict, work_dir: Path) -> Path:
    """Run the full script-injection chain. Returns path to the final nscript.dat."""
    chain = spec["script_chain"]
    script_src = find_file_case_insensitive(game_dir, "nscript.dat")
    if script_src is None:
        err(f"no nscript.dat found in {game_dir} — is this a {spec['game_title']} install directory?")
    validate_original_script(script_src, spec)

    rows = injectlib.read_jsonl(toolkit_dir / spec["translation_rows"])

    # step 1: seltext pre-patch (line-scoped choice-string substitutions) if any
    seltext = chain.get("seltext")
    if seltext:
        sub_path = toolkit_dir / seltext["substitutions"]
        subs = json.loads(sub_path.read_text(encoding="utf-8"))
        text = injectlib.load_script(script_src)
        lines = text.split("\n")
        applied = 0
        for row in subs:
            ln, var, en = row["line"], row["var"], row["en"]
            idx = ln - 1
            if idx >= len(lines):
                err(f"seltext substitution line {ln} out of range — original script mismatch?")
            import re as _re
            m = _re.match(r"(\s*mov\s+" + _re.escape(var) + r"\s*,\s*\")(.*)(\"\s*)$", lines[idx])
            if not m:
                err(
                    f"seltext substitution line {ln} does not have the expected 'mov {var},\"...\"'\n"
                    "shape in your nscript.dat — the script differs from the original this\n"
                    "translation targets."
                )
            lines[idx] = m.group(1) + en.replace('"', "'") + m.group(3)
            applied += 1
        expected_applied = seltext.get("expected_count", len(subs))
        if applied != expected_applied:
            err(f"seltext applied {applied}/{expected_applied} substitutions — aborting")
        pre = work_dir / "nscript-seltext.dat"
        pre.write_bytes(injectlib.encode_text("\n".join(lines)))
        print(f"  seltext pre-patch: {applied} choice strings substituted")
        build_input_script = pre
    else:
        build_input_script = script_src

    # step 2: filter/normalize rows into the exact validated build input
    build_rows, emdash = build_rows_for_injection(rows, spec)
    if emdash:
        print(f"  em-dash normalization: {emdash} rows (build input only)")

    # step 3: paginating rebuild (rows expanded into builder schema)
    raw = work_dir / "nscript-rawbuild.dat"
    expanded = injectlib.expand_stripped_rows(build_rows)
    translated, fallback = injectlib.build_nscripter(
        build_input_script, expanded, raw, page_lines=chain["page_lines"]
    )
    print(f"  paginating rebuild: {translated} blocks translated (page lines={chain['page_lines']})")

    # step 4: game-specific postprocess
    final = work_dir / "nscript-final.dat"
    post = chain["postprocess"]
    post_script = toolkit_dir / post["script"]
    if not post_script.exists():
        err(f"postprocess script missing from toolkit: {post_script}")
    cmd = [sys.executable, str(post_script), str(raw), str(final)]
    if post.get("passes_merged_jsonl"):
        cmd.append(str(toolkit_dir / spec["translation_rows"]))
    env = dict(os.environ)
    env["PYTHONPATH"] = str(toolkit_dir) + os.pathsep + str(HERE) + os.pathsep + env.get("PYTHONPATH", "")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(toolkit_dir))
    if r.returncode:
        print(r.stdout[-2000:])
        print(r.stderr[-3000:], file=sys.stderr)
        err("postprocess step failed — see output above")
    # surface postprocess diagnostics (one line)
    diag = (r.stdout or "").strip().splitlines()
    if diag:
        print("  postprocess:", diag[-1][:160])

    # verify byte-parity against the released translation when available
    expected_final = chain.get("final_nscript_sha256")
    if expected_final:
        actual = injectlib.sha256_file(final)
        if actual == expected_final:
            print(f"  script parity: sha256 matches the released {spec['version']} translation exactly")
        else:
            print(
                f"  warning: built script sha256 {actual} differs from the released build\n"
                f"  ({expected_final}). This can happen with a different Python/Pillow version\n"
                "  for image content, but script content should be deterministic — please report this."
            )
    return final


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game-dir", type=Path, required=True,
                    help="path to your legally-owned game installation directory")
    ap.add_argument("--toolkit", type=Path, default=None,
                    help="toolkit directory containing game-spec.json (default: the directory of this script's parent data pack)")
    ap.add_argument("--output-dir", type=Path, default=None,
                    help="write the patched copy here (default: <game-dir>-en alongside the game)")
    ap.add_argument("--in-place", action="store_true",
                    help="patch inside the game directory: originals are renamed to *.ja backups")
    ap.add_argument("--skip-images", action="store_true", help="only inject the script translation")
    ap.add_argument("--skip-script", action="store_true", help="only typeset images")
    ap.add_argument("--keep-work", action="store_true", help="keep the intermediate work directory")
    args = ap.parse_args(argv)

    toolkit_dir = args.toolkit or HERE
    spec = load_game_spec(toolkit_dir)
    game_dir = args.game_dir.resolve()
    if not game_dir.exists():
        err(f"game directory does not exist: {game_dir}")

    print(f"{spec['game_title']} — kotohako English injector v{spec['version']}")
    print(f"game directory: {game_dir}")

    output_dir = args.output_dir
    if output_dir is None and not args.in_place:
        output_dir = game_dir.parent / (game_dir.name + "-en")
    if output_dir:
        output_dir = output_dir.resolve()

    work_root = Path(tempfile.mkdtemp(prefix="kotohako-inject-"))
    try:
        final_script = None
        if not args.skip_script:
            print("\n== script injection")
            final_script = run_script_injection(game_dir, toolkit_dir, spec, work_root)

        images = {}
        if not args.skip_images and spec.get("image_chain"):
            print("\n== image typesetting")
            from imagepipe import run_image_pipeline
            images = run_image_pipeline(game_dir, toolkit_dir, spec, work_root)
            print(f"  typeset images produced: {len(images)}")

        # --- deliver
        print("\n== writing patched copy")
        deliver(game_dir, output_dir, args.in_place, final_script, images, spec)
        print("\ndone. See README.md for how to run the patched game.")
    finally:
        if args.keep_work:
            print(f"work directory kept at: {work_root}")
        else:
            shutil.rmtree(work_root, ignore_errors=True)


def deliver(game_dir: Path, output_dir: Path | None, in_place: bool,
            final_script: Path | None, images: dict, spec: dict):
    """Write the patched game copy.

    Output-dir mode copies the original game tree (archives, movies, config)
    and then overlays the patched nscript.dat plus loose image replacements.
    In-place mode rewrites the user's own directory after backing up the
    original nscript.dat and any original loose files it replaces.
    """
    target = game_dir if in_place else output_dir
    if target is None:
        err("internal: no delivery target")
    if not in_place:
        if target.exists() and any(target.iterdir()):
            err(f"output directory already exists and is not empty: {target}\n"
                "Choose an empty/new directory or remove it first.")
        print(f"copying original game tree to {target} (this can take a while for large games)...")
        shutil.copytree(game_dir, target, ignore=shutil.ignore_patterns(
            "gloval.sav", "envdata", "NScrflog.dat", "kidoku.dat", "*.sav",
            "save*.dat", "stderr.txt", "stdout.txt"))

    # backup original nscript before overwriting (both modes)
    nscript_target = target / "nscript.dat"
    if final_script is not None:
        backup = target / "nscript.ja.dat"
        if nscript_target.exists() and not backup.exists():
            shutil.copy2(nscript_target, backup)
            print(f"  original script backed up as {backup.name}")
        shutil.copy2(final_script, nscript_target)
        print(f"  patched nscript.dat written ({nscript_target.stat().st_size:,} bytes)")
        # some postprocess chains emit a UTF-8 plaintext sibling (0.utf) which
        # ONScripter-EN prefers over nscript.dat for correct proportional
        # rendering — ship it alongside when produced
        utf_sibling = final_script.parent / "0.utf"
        if utf_sibling.exists():
            shutil.copy2(utf_sibling, target / "0.utf")
            print("  0.utf UTF-8 script sibling written (preferred by ONScripter-EN)")

    # loose image overrides: ONScripter reads loose files in the game directory
    # before archive content, so dropping the typeset JPEGs beside nscript.dat
    # replaces the baked Japanese originals at runtime.
    if images:
        replaced = 0
        for name, path in sorted(images.items()):
            dest = target / name
            if dest.exists() and not dest.samefile(path):
                bak = target / (name + ".ja")
                if not bak.exists():
                    shutil.copy2(dest, bak)
            shutil.copy2(path, dest)
            replaced += 1
        print(f"  {replaced} typeset image overrides written")


if __name__ == "__main__":
    main()
