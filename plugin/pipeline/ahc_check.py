"""Ask AHC's own layout loader whether it would load a deck, without starting AHC or touching a device.

AHC builds a layout on a scratch deck before it loads it (`preview_layout`): every carrier and labware type must be
on its list, on its tracks, and nothing may stand above the height the channels travel at. In AHC mode
(pipeline/plr_catalog.py) PreCheck builds decks to the same rules; this runs AHC's own code on the exported layout as
the last word, in AHC's own Python, so PreCheck never has to import it.

AHC's Python is found as: $AHC_PYTHON, else the newest AHC plugin installed for Claude Code
(~/.claude/plugins/cache/agentic-hardware-control/ahc/<version>/.venv). With neither, nothing runs and the caller
says the loader was not consulted.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

PLUGIN_CACHE = Path.home() / ".claude" / "plugins" / "cache" / "agentic-hardware-control" / "ahc"

PREVIEW = """
import asyncio, json, sys
from ahc.core.errors import LabError
from ahc.devices.hamilton.starlet import STARletAdapter
from ahc.devices.spec import device_spec
import ahc
layout = json.loads(sys.stdin.read())
async def main():
    adapter = STARletAdapter(device_spec("hamilton.starlet"), "sim", {})
    try:
        await adapter.preview_layout(layout)
        out = {"ok": True}
    except LabError as e:
        out = {"ok": False, "code": e.code, "message": e.message, "hint": e.hint}
    out["ahc"] = getattr(ahc, "__version__", None) or ahc.__file__
    print("AHC_PREVIEW " + json.dumps(out))
asyncio.run(main())
"""


def _version_key(path: Path):
    return [int(p) if p.isdigit() else p for p in re.split(r"[.\-]", path.name)]


def ahc_python() -> Optional[str]:
    """The Python AHC runs in, or None when AHC is not installed here."""
    if os.environ.get("AHC_PYTHON"):
        return os.environ["AHC_PYTHON"]
    for version in sorted((p for p in PLUGIN_CACHE.glob("*") if (p / ".venv" / "bin" / "python").exists()),
                          key=_version_key, reverse=True):
        return str(version / ".venv" / "bin" / "python")
    return None


def preview(layout: Dict[str, Any], python: Optional[str] = None, timeout_s: int = 120) -> Dict[str, Any]:
    """AHC's verdict on `layout`: {"ran": True, "ok": bool, "code", "message", "hint", "python"}, or
    {"ran": False, "why": ...} when AHC's loader could not be run."""
    python = python or ahc_python()
    if python is None:
        return {"ran": False, "why": "AHC is not installed here (set AHC_PYTHON to the Python AHC runs in)"}
    try:
        proc = subprocess.run([python, "-c", PREVIEW], input=json.dumps(layout), capture_output=True, text=True,
                              timeout=timeout_s)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ran": False, "why": f"AHC's loader could not be run with {python}: {e}"}
    line = next((l for l in proc.stdout.splitlines() if l.startswith("AHC_PREVIEW ")), None)
    if line is None:
        return {"ran": False, "why": f"AHC's loader did not answer ({python}): {(proc.stderr or proc.stdout).strip()[-400:]}"}
    return {"ran": True, "python": python, **json.loads(line[len("AHC_PREVIEW "):])}
