# Princess Holiday — English PC injector (kotohako translation v1.4.0)

This toolkit applies the kotohako English translation of **Princess Holiday** to your
own legally-owned copy of the game. It ships **no game content whatsoever** —
no original script, no original or edited images. Every byte of game data it
produces is transformed on your own machine from your own files.

## What you need

1. **A legal copy of Princess Holiday** installed on your PC. This translation is
   keyed to one exact original release; see "Troubleshooting" if yours differs.
2. **Python 3.10 or newer**: <https://www.python.org/downloads/> (Windows
   installer works; on Linux use your distribution's python3).
3. Two Python libraries. Install with:

   ```
   python3 -m pip install pillow numpy
   ```

   

4. **An ONScripter-family engine** to actually run the patched game, for
   example [ONScripter-EN](https://github.com/kaeza/ONScripter-EN) or
   [ONScripter-Yuri](https://github.com/YuriSizuku/OnscripterYuri). These are
   separate projects — download them from their own sites; this toolkit does
   not include an engine.

## How to use

Open a terminal (on Windows: PowerShell or Command Prompt) in this directory
and run:

```
python3 inject.py --game-dir "C:\path\to\Princess Holiday"
```

pointing at the folder containing your game's `nscript.dat` and `arc*.nsa`
files. The tool will:

1. verify your `nscript.dat` is the exact original this translation targets;
2. extract the original artwork it needs from your own `arc*.nsa` archives;
3. inject the English script translation;
4. re-typeset the baked Japanese text in the game's images into English
   (rendered fresh from your originals — this takes a few minutes);
5. write a complete patched copy of the game to `Princess Holiday-en`
   beside the original. Your original installation is never modified.

When it finishes, run the `-en` copy with your ONScripter executable.

### Options

- `--output-dir PATH` — choose where the patched copy goes.
- `--in-place` — patch inside the original directory instead of copying.
  The original `nscript.dat` is backed up as `nscript.ja.dat` and any original
  loose image the translation overrides is backed up with a `.ja` suffix.
- `--skip-images` — only translate the script (much faster; menus and other
  baked image text stay Japanese).
- `--skip-script` — only typeset images.
- `--keep-work` — keep intermediate files for inspection.

## What the patched copy contains

The output is your original game plus:

- `nscript.dat` — the English script (original backed up as `nscript.ja.dat`);
- a set of loose `.jpg` files — English re-typeset replacements for images
  that had Japanese text baked in. ONScripter-family engines read loose files
  in the game directory in preference to archive contents, so these override
  the originals inside the archives at runtime. Nothing inside your `.nsa`
  archives is ever modified.

## Fonts and exact reproduction

The released overlays were typeset with Windows system fonts (Trebuchet,
Tahoma, Yu Gothic). On Windows those fonts are already installed and output is
byte-for-byte identical to the released translation. On other systems the bundled
DejaVu fallbacks are used instead: fully typeset and correct-looking, but compressed
bytes will differ slightly from the released build.

## Troubleshooting

**"not the original script this translation targets"** — the injection is
keyed to the exact original `nscript.dat` (sha256 `a39cf9fd0f752fa2…`).
If yours differs, your copy is a different edition, or it has already been
patched or modified. Reinstall a clean original copy. If you are certain your
copy is a legitimate unmodified original, please report your file's hash to
the project.

**"archive arcN.nsa not found" / "images do not match the original artwork"** —
the image typesetter needs the original art pixels from your own archives as
they shipped. A partial install, a different edition, or archives that were
already modified will trigger this. `--skip-images` still gives you the full
English script.

**Missing Python libraries** — `python3 -m pip install pillow numpy`.

**Windows vs Linux/macOS** — the tool runs anywhere Python runs. Paths with
spaces are fine as long as you quote them.

## Licensing and distribution

The translation text, the typesetting logic, and this tooling are the
kotohako project's own creative work, distributed under CC BY-SA 4.0. The
bundled DejaVu fonts are distributed under their own free license (see
`fonts/LICENSE.txt`). No copyrighted material from the original game is
included in this toolkit or needed from any source other than your own
legally-owned copy. Please do not redistribute the patched game copy it
produces — it contains your game data.
