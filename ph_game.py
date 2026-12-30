"""Princess Holiday image pipeline driver — validated render order.

render_hard imports render_settingsmusic, so settingsmusic runs first.
Each renderer takes --source-dir/--output-dir/--report; inputs are the loose
original JPEGs extracted into graphics-extract/.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ORDER = [
    "render_easy.py",
    "render_settingsmusic.py",
    "render_saveload.py",
    "render_gallery.py",
    "render_calendar.py",
    "render_hard.py",
    "render_bonus_credits.py",
]


def run(img_work: Path, log) -> dict:
    tk = img_work / "graphics-edit" / "toolkit"
    src_dir = img_work / "graphics-extract"
    out_dir = img_work / "graphics-edit" / "replacements"
    out_dir.mkdir(parents=True, exist_ok=True)

    def runscript(script):
        # the renderers use package-relative imports — invoke as modules with
        # graphics-edit as the cwd/pythonpath root so `toolkit` resolves
        module = "toolkit." + script[:-3]
        cmd = [sys.executable, "-m", module,
               "--source-dir", str(src_dir),
               "--output-dir", str(out_dir),
               "--report", str(img_work / "graphics-edit" / (script[:-3] + "_report.json"))]
        env = dict(os.environ)
        ge = img_work / "graphics-edit"
        env["PYTHONPATH"] = os.pathsep.join([str(ge), str(img_work), env.get("PYTHONPATH", "")])
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ge), env=env)
        if r.returncode:
            print(r.stdout[-1500:])
            print(r.stderr[-2500:], file=sys.stderr)
            raise RuntimeError(f"Princess Holiday render step failed: {script}")
        return r

    for script in ORDER:
        if not (tk / script).exists():
            log(f"skipping missing renderer {script}")
            continue
        runscript(script)
        log(f"rendered {script}")

    outputs = {}
    for p in sorted(out_dir.glob("*.jpg")):
        outputs[p.name] = p
    return outputs
