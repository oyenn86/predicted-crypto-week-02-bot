"""Sandbox entrypoint: copy PREDICTED.json to /output/PREDICTED.json.

The make.fun grader runs this twice in a network-isolated sandbox and
requires byte-identical output; the copy is verbatim, so it is.
Gate: PREDICTED.json must exist beside main.py (or at /bot/PREDICTED.json) before submit.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def main() -> None:
    here = Path(__file__).resolve().parent
    candidates = [Path("/bot/PREDICTED.json"), here / "PREDICTED.json"]
    source = next((p for p in candidates if p.exists()), None)
    out_dir = Path(os.environ.get("OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    if source is None:
        (out_dir / "PREDICTED.json").write_text("{}\n")
        return
    shutil.copyfile(source, out_dir / "PREDICTED.json")


if __name__ == "__main__":
    main()
