"""Pictures of a deck for the chat: a labelled top-down drawing, and a picture of PyLabRobot's 3D viewer.

Two uses, both made by the `deck_preview` tool:
- Before a new draft: the lab's deck as it is now (config/instrument/ahc_deck.lay, the VENUS layout), drawn
  top-down from the positions PyLabRobot builds for it.
- After a protocol is generated: the deck the protocol needs, as the simulator has it. The picture is a screenshot of
  PyLabRobot's 3D viewer (headless Chrome over the devtools protocol, as PyLabRobot's own browser tests drive it), and
  the drawing beside it is its key: every carrier and labware labelled, numbered, and coloured by what the protocol
  does with it. Without Chrome, or if the viewer cannot be drawn, the drawing alone is shown.

The drawing is an SVG, turned into a PNG with macOS's qlmanage (which renders it into a square; sips crops the
padding away). Elsewhere the SVG is kept and no PNG is made. Claude Code shows a PNG in the chat with its Read tool.
"""

import asyncio
import base64
import contextlib
import html
import io
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pipeline import paths
from pipeline.deck import build_deck
from pipeline.venus_layout import RAIL_MM

RAIL_1_X = 100.0  # x of rail 1 on a STAR deck, mm
SCALE = 1.5  # px per mm in the drawing
SKIP = {"trash_core96"}  # the 96-head's slide waste, off the left of the rails: not something a scientist places

# what the protocol does with a piece of labware -> fill, stroke (deck_view's status)
COLOURS = {
    "used": ("#d8efe0", "#2f7d4a"),
    "assumption": ("#fbefc4", "#a07a00"),
    "issue": ("#f9d6d3", "#b3261e"),
    "idle": ("#eceff3", "#8a94a3"),
    "lab": ("#e3ebf6", "#41618f"),  # the lab's deck, no protocol
}
CARRIER_FILL, CARRIER_STROKE = "#f6f7f9", "#9aa3af"


def find_chrome() -> str:
    """Chrome for the viewer picture: PLR_CHROME, then the path, then the macOS install; "" when there is none."""
    named = os.environ.get("PLR_CHROME", "")
    if named:
        return named
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(name):
            return shutil.which(name)
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    return mac if os.path.isfile(mac) else ""


# --- the drawing ------------------------------------------------------------------------------------------------------

def _abs(r) -> Tuple[float, float]:
    loc = r.get_absolute_location()
    return loc.x, loc.y


def _esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _ul(v: Optional[float]) -> str:
    if v is None:
        return ""
    return f"{v / 1000:g} mL" if v >= 1000 else f"{v:g} uL"


def _items(deck_config: Dict[str, Any], protocol: Optional[Dict[str, Any]], report: Optional[Dict[str, Any]]):
    """Per labware ID: what the key says about it. With a protocol, deck_view's reading (role, status, what it
    holds, assumptions and problems); without one, nothing: the lab's deck as it stands."""
    if protocol is None:
        return {}
    from pipeline.deck_view import deck_view
    return {i["id"]: i for c in deck_view(protocol, deck_config, report)["carriers"] for i in c["labware"]}


def deck_svg(deck_config: Dict[str, Any], protocol: Optional[Dict[str, Any]] = None,
             report: Optional[Dict[str, Any]] = None, title: str = "", subtitle: str = "") -> Tuple[str, List[Dict]]:
    """The deck seen from above, front of the instrument at the bottom, and its key. Returns (svg, key rows)."""
    deck, res = build_deck(deck_config, (protocol or {}).get("initial_volumes_ul"))
    items = _items(deck_config, protocol, report)
    used = {s.get("labware") for s in (protocol or {}).get("steps", [])}
    num_rails = getattr(deck, "num_tracks", None) or getattr(deck, "num_rails", 30)

    parts = [c for c in deck.children if c.name not in SKIP]
    xs = [_abs(c)[0] for c in parts] + [RAIL_1_X]
    xe = [_abs(c)[0] + c.get_size_x() for c in parts] + [RAIL_1_X + (num_rails - 1) * RAIL_MM]
    ys = [_abs(c)[1] for c in parts]
    ye = [_abs(c)[1] + c.get_size_y() for c in parts]
    x0, x1 = min(xs) - 15, max(xe) + 15
    y0, y1 = min(ys) - 5, max(ye) + 15

    subtitle = (subtitle + "  " if subtitle else "") + "Seen from above: the front of the instrument is at the bottom."
    pad, head = 24, 64
    deck_w, deck_h = (x1 - x0) * SCALE, (y1 - y0) * SCALE
    rails_h = 26

    def X(x: float) -> float:
        return pad + (x - x0) * SCALE

    def Y(y: float) -> float:  # PLR y grows toward the back; the drawing has the back at the top
        return head + (y1 - y) * SCALE

    def rect(r, fill, stroke, width=1.0, dash="", rx=2.0) -> str:
        x, y = _abs(r)
        d = f' stroke-dasharray="{dash}"' if dash else ""
        return (f'<rect x="{X(x):.1f}" y="{Y(y + r.get_size_y()):.1f}" width="{r.get_size_x() * SCALE:.1f}" '
                f'height="{r.get_size_y() * SCALE:.1f}" rx="{rx}" fill="{fill}" stroke="{stroke}" '
                f'stroke-width="{width}"{d}/>')

    body: List[str] = []
    # the deck plate and its rails
    body.append(f'<rect x="{X(x0):.1f}" y="{Y(y1):.1f}" width="{deck_w:.1f}" height="{deck_h:.1f}" fill="#fbfbfc" '
                f'stroke="#c9ced6"/>')
    for rail in range(1, num_rails + 1):
        x = RAIL_1_X + (rail - 1) * RAIL_MM
        body.append(f'<line x1="{X(x):.1f}" y1="{Y(y1):.1f}" x2="{X(x):.1f}" y2="{Y(y0):.1f}" stroke="#eef0f3"/>')
        if rail == 1 or rail % 5 == 0:
            body.append(f'<text x="{X(x):.1f}" y="{Y(y0) + 16:.1f}" font-size="11" fill="#6b7280" '
                        f'text-anchor="middle">{rail}</text>')
    body.append(f'<text x="{X(x0) + 2:.1f}" y="{Y(y0) + 16:.1f}" font-size="11" fill="#6b7280">rail</text>')

    key: List[Dict[str, Any]] = []
    badges: List[str] = []
    configured = {spec["name"]: spec for spec in deck_config["carriers"]}

    for part in parts:
        x, y = _abs(part)
        spec = configured.get(part.name)
        if spec is None:  # the deck's own fixtures: waste block, trash, a machine on the rails
            label = "waste" if "trash" in part.name or "waste" in part.name else part.name
            if part.get_size_x() < 1:  # the trash area is a plane: draw it on the waste block
                continue
            body.append(rect(part, "#e5e7eb", "#9ca3af"))
            body.append(f'<text transform="translate({X(x + part.get_size_x() / 2) + 4:.1f},'
                        f'{Y(y + part.get_size_y() / 2):.1f}) rotate(-90)" font-size="12" fill="#4b5563" '
                        f'text-anchor="middle">{_esc(label)}</text>')
            continue
        added = bool(spec.get("added"))
        body.append(rect(part, CARRIER_FILL, "#2563eb" if added else CARRIER_STROKE, 2.0 if added else 1.0,
                         dash="6 3" if added else ""))
        # empty sites, dashed: where labware could go
        for site in getattr(part, "sites", {}).values() if isinstance(getattr(part, "sites", None), dict) else \
                getattr(part, "sites", []) or []:
            if not site.children and site.get_size_x() > 1:
                body.append(rect(site, "none", "#cfd4dc", 0.8, dash="3 3"))
        # the carrier's name along its front edge
        name = spec.get("venus_type") or spec.get("factory") or part.name
        rails = spec.get("rails")
        colour = "#1d4ed8" if added else "#374151"
        where = f"rail {rails}{' · to add' if added else ''}"
        if part.get_size_x() * SCALE >= len(name) * 7 + 8:  # it fits across the carrier's front
            body.append(f'<text x="{X(x + part.get_size_x() / 2):.1f}" y="{Y(y) - 20:.1f}" font-size="11" '
                        f'fill="{colour}" text-anchor="middle" font-weight="600">{_esc(name)}</text>')
            body.append(f'<text x="{X(x + part.get_size_x() / 2):.1f}" y="{Y(y) - 7:.1f}" font-size="10" '
                        f'fill="#6b7280" text-anchor="middle">{where}</text>')
        else:  # a narrow carrier (a tube or trough carrier): along its length, reading from the front
            body.append(f'<text transform="translate({X(x + part.get_size_x() / 2) + 4:.1f},{Y(y) - 6:.1f}) '
                        f'rotate(-90)" font-size="10" fill="{colour}" font-weight="600" paint-order="stroke" '
                        f'stroke="#ffffff" stroke-width="3">{_esc(name)} <tspan font-weight="400" '
                        f'fill="#6b7280">{where}</tspan></text>')

    # labware, in carrier order (left to right), rear-most first, as the key reads
    def order(lid_spec):
        lid, ls = lid_spec
        carrier = next((s for s in deck_config["carriers"] if s["name"] == ls.get("carrier")), {})
        return (carrier.get("rails", 99), -ls.get("slot", 0))

    placed = [(lid, ls) for lid, ls in deck_config["labware"].items()
              if ls.get("kind") != "trash" and lid in res and (ls.get("carrier") or ls.get("on"))]
    for n, (lid, ls) in enumerate(sorted(placed, key=order), start=1):
        r = res[lid]
        item = items.get(lid, {})
        status = item.get("status") or ("lab" if protocol is None else "used" if lid in used else "idle")
        fill, stroke = COLOURS.get(status, COLOURS["idle"])
        x, y = _abs(r)
        w, h = r.get_size_x(), r.get_size_y()
        kind = ls.get("kind")
        round_tube = kind == "container" and w < 40 and h < 40
        if round_tube:
            cx, cy, rad = X(x + w / 2), Y(y + h / 2), max(w, h) / 2 * SCALE
            body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rad:.1f}" fill="{fill}" stroke="{stroke}" '
                        f'stroke-width="1.4"/>')
        else:
            body.append(rect(r, fill, stroke, 1.4, rx=3))
            # wells and tips: what makes a plate read as a plate
            for child in r.children:
                cxx, cyy = _abs(child)
                cw, ch = child.get_size_x(), child.get_size_y()
                if cw <= 0 or cw > 30:
                    continue
                vol = getattr(getattr(child, "tracker", None), "get_used_volume", lambda: 0)()
                dot = stroke if vol else "#ffffff"
                body.append(f'<circle cx="{X(cxx + cw / 2):.1f}" cy="{Y(cyy + ch / 2):.1f}" '
                            f'r="{max(min(cw, ch) / 2 * SCALE * 0.7, 1.2):.1f}" fill="{dot}" stroke="{stroke}" '
                            f'stroke-width="0.5" opacity="0.85"/>')
        # its number, on it
        bx, by = (X(x + w / 2), Y(y + h / 2)) if round_tube else (X(x) + 11, Y(y + h) + 11)
        badges.append(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="9" fill="#111827" opacity="0.85"/>'
                      f'<text x="{bx:.1f}" y="{by + 4:.1f}" font-size="11" fill="#fff" text-anchor="middle" '
                      f'font-weight="700">{n}</text>')
        if not round_tube and w * SCALE > 110:
            body.append(f'<text x="{X(x + w / 2):.1f}" y="{Y(y + h / 2) + 4:.1f}" font-size="11" fill="#111827" '
                        f'text-anchor="middle" font-weight="600" paint-order="stroke" stroke="#ffffff" '
                        f'stroke-width="3">{_esc(lid)}</text>')
        carrier = configured.get(ls.get("carrier"), {})
        n_sites = len(getattr(r.parent.parent, "sites", []) or []) if r.parent is not None else 0
        key.append({
            "n": n, "id": lid, "type": ls.get("venus_type") or ls.get("factory"), "kind": kind,
            "carrier": carrier.get("venus_type") or carrier.get("factory") or ls.get("on"),
            "rails": carrier.get("rails"), "position": item.get("position") or (n_sites - ls["slot"] if "slot" in ls
                                                                                 and n_sites else None),
            "status": status, "role": item.get("role", ""), "holds": item.get("holds"),
            "loaded": _ul(item.get("loaded_ul")) if item.get("loaded_ul") else "",
            "added": bool(carrier.get("added")),
        })

    # the key, under the drawing
    top = head + deck_h + rails_h + 8
    rows = [f'<text x="{pad}" y="{top + 14}" font-size="13" font-weight="700" fill="#111827">Key</text>']
    cols = [(pad, "#"), (pad + 28, "labware"), (pad + 210, "type"), (pad + 470, "on"), (pad + 690, "what it is")]
    for cx, label in cols:
        rows.append(f'<text x="{cx}" y="{top + 34}" font-size="11" fill="#6b7280" font-weight="600">{label}</text>')
    for i, k in enumerate(key):
        ry = top + 52 + i * 18
        fill, stroke = COLOURS.get(k["status"], COLOURS["idle"])
        where = f'{k["carrier"] or ""}, rail {k["rails"]}' + (f', pos {k["position"]}' if k["position"] else "")
        what = ", ".join(p for p in [k["role"], k["holds"] and str(k["holds"])[:40], k["loaded"] and f'load {k["loaded"]}',
                                     "carrier to add" if k["added"] else ""] if p)
        rows.append(f'<rect x="{pad - 4}" y="{ry - 12}" width="{pad + 1100}" height="17" fill="{fill}" opacity="0.5"/>')
        for cx, text in zip([c for c, _ in cols], [k["n"], k["id"], k["type"], where, what]):
            rows.append(f'<text x="{cx}" y="{ry}" font-size="11" fill="#111827">{_esc(str(text)[:42])}</text>')
    legend_y = top + 52 + len(key) * 18 + 10
    legend = [("lab", "on the lab's deck")] if protocol is None else \
        [("used", "used by the protocol"), ("assumption", "an assumption is about it"), ("issue", "a problem to check"),
         ("idle", "on the deck, not used")]
    lx = pad
    for status, text in legend:
        fill, stroke = COLOURS[status]
        rows.append(f'<rect x="{lx}" y="{legend_y}" width="14" height="12" fill="{fill}" stroke="{stroke}"/>'
                    f'<text x="{lx + 20}" y="{legend_y + 10}" font-size="11" fill="#374151">{_esc(text)}</text>')
        lx += 30 + len(text) * 6
    if any(s.get("added") for s in deck_config["carriers"]):
        rows.append(f'<rect x="{lx}" y="{legend_y}" width="14" height="12" fill="none" stroke="#2563eb" '
                    f'stroke-width="2" stroke-dasharray="4 2"/><text x="{lx + 20}" y="{legend_y + 10}" '
                    f'font-size="11" fill="#374151">carrier to add to the deck</text>')

    width = max(deck_w + 2 * pad, 1160)
    height = legend_y + 28
    title_svg = (f'<text x="{pad}" y="28" font-size="18" font-weight="700" fill="#111827">{_esc(title)}</text>'
                 + (f'<text x="{pad}" y="50" font-size="12" fill="#4b5563">{_esc(subtitle)}</text>' if subtitle else ""))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
           f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="Helvetica, Arial, sans-serif">'
           f'<rect width="100%" height="100%" fill="#ffffff"/>{title_svg}{"".join(body)}{"".join(badges)}'
           f'{"".join(rows)}</svg>')
    return svg, key


def svg_to_png(svg: Path, png: Path, width_px: int = 2200) -> Optional[Path]:
    """The SVG as a PNG, `width_px` wide, with macOS's qlmanage; None where there is no qlmanage or it fails.
    qlmanage renders into a square and does not always scale a non-square drawing to fit, so the drawing is first
    padded to a square (itself in the middle), rendered, and cropped back to its own shape."""
    if not shutil.which("qlmanage") or not shutil.which("sips"):
        return None
    import re
    text = svg.read_text()
    m = re.search(r'width="([\d.]+)" height="([\d.]+)" viewBox="0 0 ([\d.]+) ([\d.]+)"', text[:400])
    if not m:
        return None
    w, h = float(m.group(1)), float(m.group(2))
    side = max(w, h)
    size = int(round(width_px * side / w))  # so the drawing itself comes out width_px wide
    # declared at the pixel size wanted: asked for more pixels than an SVG declares, qlmanage misplaces it
    # and centred in the square, because sips crops from the centre (it ignores --cropOffset here)
    square = text.replace(m.group(0), f'width="{size}" height="{size}" '
                                      f'viewBox="{-(side - w) / 2:.1f} {-(side - h) / 2:.1f} {side:.0f} {side:.0f}"', 1)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / svg.name
        src.write_text(square)
        done = subprocess.run(["qlmanage", "-t", "-s", str(size), "-o", tmp, str(src)],
                              capture_output=True, text=True, timeout=60)
        made = Path(tmp) / (svg.name + ".png")
        if done.returncode != 0 or not made.exists():
            return None
        out_w, out_h = int(round(size * w / side)), int(round(size * h / side))
        subprocess.run(["sips", "-c", str(out_h), str(out_w), str(made)],
                       capture_output=True, timeout=60, check=True)
        png.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(made), png)
    return png


# --- the picture: PyLabRobot's 3D viewer, in headless Chrome ----------------------------------------------------------

def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class _Chrome:
    """Headless Chrome on the devtools protocol: enough of it to load the viewer, frame it and take its picture."""

    def __init__(self, chrome: str, width: int, height: int):
        self.chrome, self.width, self.height = chrome, width, height
        self.port = _free_port()
        self.profile = tempfile.mkdtemp(prefix="precheck_chrome_")
        self.proc: Optional[subprocess.Popen] = None
        self.ws: Any = None
        self.n = 0

    async def __aenter__(self) -> "_Chrome":
        import websockets
        self.proc = subprocess.Popen(
            [self.chrome, "--headless=new", f"--remote-debugging-port={self.port}", f"--user-data-dir={self.profile}",
             "--enable-unsafe-webgpu", "--no-first-run", "--hide-scrollbars",
             f"--window-size={self.width},{self.height}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=2))
                    url = next(t["webSocketDebuggerUrl"] for t in tabs if t["type"] == "page")
                    self.ws = await websockets.connect(url, max_size=None)
                    return self
                except Exception:
                    if time.monotonic() > deadline:
                        raise RuntimeError("headless Chrome did not start")
                    await asyncio.sleep(0.2)
        except BaseException:
            await self.__aexit__()
            raise

    async def __aexit__(self, *_: Any) -> None:
        if self.ws is not None:
            with contextlib.suppress(Exception):
                await self.ws.close()
        if self.proc is not None:
            self.proc.kill()
            with contextlib.suppress(Exception):
                self.proc.wait(timeout=5)
        shutil.rmtree(self.profile, ignore_errors=True)

    async def call(self, method: str, params: Optional[dict] = None, timeout: float = 30.0) -> Any:
        self.n += 1
        mine = self.n
        await self.ws.send(json.dumps({"id": mine, "method": method, "params": params or {}}))

        async def reply():
            while True:
                msg = json.loads(await self.ws.recv())
                if msg.get("id") == mine:
                    if "error" in msg:
                        raise RuntimeError(f"{method}: {msg['error'].get('message')}")
                    return msg.get("result", {})

        return await asyncio.wait_for(reply(), timeout)

    async def evaluate(self, expression: str) -> Any:
        r = await self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                                 "awaitPromise": True})
        if r.get("exceptionDetails"):
            raise RuntimeError(json.dumps(r["exceptionDetails"])[:300])
        return r.get("result", {}).get("value")

    async def settle(self, expression: str, seconds: float) -> Any:
        deadline = time.monotonic() + seconds
        while True:
            with contextlib.suppress(RuntimeError, asyncio.TimeoutError):
                value = await self.evaluate(expression)
                if value:
                    return value
            if time.monotonic() > deadline:
                raise TimeoutError(f"the viewer did not get ready in {seconds:.0f} s ({expression})")
            await asyncio.sleep(0.2)


# The 3D area alone, filling the window: the toolbars, the tree and the overlays are behind it.
FULL_VIEWPORT_CSS = ("#viewport{position:fixed!important;left:0!important;top:0!important;width:100vw!important;"
                     "height:100vh!important;z-index:2147483646!important;background:#ffffff}")
# where the camera looks from (x right, y back, z up): from the front left and above, onto the carriers.
VIEW_DIRECTIONS = {"iso": [-0.45, -1.0, 1.25], "top": [0, -0.001, 1], "front": [0, -1, 0.6]}
# In the page: the viewer's own modules (the same instances the page runs), to switch the channel halos off, hide the
# instrument's enclosure (it stands between the camera and the deck) and frame the carriers the protocol needs from
# VIEW_DIRECTIONS; plrViewer.projection redraws. False if the viewer has changed.
FRAME_JS = """(async () => {
  try {
    const r = await import('./renderer.js'), d = await import('./drawn.js'), t = await import('./tools.js');
    if (t.switchHalos) t.switchHalos(false);
    const names = window.plrViewer.resources(), want = %(names)s;
    // the instrument itself: its enclosure, arm, heads and gripper (every model drawn for the device or one of its own
    // parts, named after it), not the deck, the carriers and the labware. Taken out of the scene: hiding only ghosts
    // them, and `visible` is reset on every draw.
    const device = names[0], own = (n) => n === device || n.startsWith(device + '_');
    for (const built of d.modelMeshes) {
      const standing = String(built.key).split('\\n').slice(1);
      if (standing.length && standing.every(own)) for (const m of built.meshes) m.removeFromParent();
    }
    for (const root of d.meshRoots) if (own(String(root.userData.key).split('\\n')[0])) root.removeFromParent();
    for (const n of names) if (n !== device && own(n)) window.plrViewer.hide(n);  // its parts drawn as boxes
    let box = null;
    for (const n of want) {
      const i = names.indexOf(n);
      if (i < 0) continue;
      const b = d.worldBox(i);
      box = box ? box.union(b) : b;
    }
    if (!box) return false;
    const [x, y, z] = %(dir)s;
    window.plrViewer.projection('perspective');
    r.frameBox(box, r.VIEWS.iso.clone().set(x, y, z));
    if (r.dolly) r.dolly(%(back)s);  // a little room around the carriers
    window.plrViewer.projection('perspective');
    return true;
  } catch (e) { return false; }
})()"""


async def _viewer_shot(protocol: Dict[str, Any], deck_config: Dict[str, Any], png: Path, view: str, chrome: str,
                       width: int, height: int, timeout_s: float) -> Path:
    from pipeline.stage4_visualizer import start_visualizer
    focus = [c["name"] for c in deck_config["carriers"]] or ["deck"]  # what the picture is of
    session = await start_visualizer(protocol, deck_config, open_browser=False,
                                     name=protocol.get("protocol_name") or "deck")
    try:
        async with _Chrome(chrome, width, height) as browser:
            await browser.call("Page.enable")
            await browser.call("Emulation.setDeviceMetricsOverride",
                               {"width": width, "height": height, "deviceScaleFactor": 2, "mobile": False})
            await browser.call("Page.navigate", {"url": session.url.replace("/#", f"/?view={view}#", 1)})
            await browser.settle("window.plrViewer && window.plrViewer.resources().length > 0", timeout_s)
            await browser.evaluate(f"(() => {{ const s = document.createElement('style'); "
                                   f"s.textContent = {json.dumps(FULL_VIEWPORT_CSS)}; "
                                   f"document.head.appendChild(s); return true; }})()")
            await asyncio.sleep(0.5)  # the viewport's new size reaches the renderer
            framed = await browser.evaluate(FRAME_JS % {"names": json.dumps(focus), "dir": json.dumps(VIEW_DIRECTIONS[view]),
                                                        "back": 1.25})
            if not framed:  # an older viewer: its own preset, around the whole instrument
                await browser.evaluate(f"window.plrViewer.view({json.dumps(view)}) || true")
            await asyncio.sleep(1.0)
            # drawn and settled: the viewer says "idle" once nothing has been drawn for 0.4 s
            await browser.settle("document.body.innerText.includes('idle')", timeout_s)
            shot = await browser.call("Page.captureScreenshot", {"format": "png"}, timeout=timeout_s)
            png.parent.mkdir(parents=True, exist_ok=True)
            png.write_bytes(base64.b64decode(shot["data"]))
    finally:
        with contextlib.suppress(Exception):
            await session.stop()
    return png


def viewer_png(protocol: Dict[str, Any], deck_config: Dict[str, Any], png: Path, view: str = "iso",
               width: int = 1400, height: int = 900, timeout_s: float = 45.0) -> Path:
    """A picture of the deck in PyLabRobot's 3D viewer, with the protocol's starting volumes. Raises when there is no
    Chrome or the viewer cannot be drawn."""
    chrome = find_chrome()
    if not chrome:
        raise RuntimeError("no Chrome found (set PLR_CHROME to its path)")
    if view not in ("iso", "top", "front"):
        raise ValueError("view must be iso, top or front")
    with contextlib.redirect_stdout(io.StringIO()):  # the viewer's and the device's printouts
        return asyncio.run(asyncio.wait_for(
            _viewer_shot(protocol, deck_config, png, view, find_chrome(), width, height, timeout_s), timeout_s * 3))


# --- both, for the chat -----------------------------------------------------------------------------------------------

def preview(deck_config: Dict[str, Any], protocol: Optional[Dict[str, Any]] = None,
            report: Optional[Dict[str, Any]] = None, name: str = "deck", title: str = "", subtitle: str = "",
            viewer: bool = False, view: str = "iso", out_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Write the drawing (SVG, and PNG where qlmanage is) and, with `viewer`, the 3D viewer's picture. Returns the
    files (paths in the working folder), `show` (the PNGs to open, absolute) and the key. The viewer failing is
    reported, not raised: the drawing stands."""
    out_dir = out_dir or paths.BUILD / "previews"
    out_dir.mkdir(parents=True, exist_ok=True)
    svg, key = deck_svg(deck_config, protocol, report, title=title, subtitle=subtitle)
    svg_path = out_dir / f"{name}_deck.svg"
    svg_path.write_text(svg)
    png = svg_to_png(svg_path, out_dir / f"{name}_deck.png")
    answer: Dict[str, Any] = {
        "drawing_png": paths.in_work(png) if png else None,
        "drawing_svg": paths.in_work(svg_path),
        "key": key,
    }
    if png is None:
        answer["drawing_note"] = "No PNG: qlmanage (macOS) is not here. Open the SVG instead."
    shot = None
    if viewer:
        try:
            shot = viewer_png(protocol or {"steps": []}, deck_config, out_dir / f"{name}_viewer_{view}.png", view=view)
            answer["viewer_png"] = paths.in_work(shot)
        except Exception as e:  # noqa: BLE001  the drawing is the fallback
            answer["viewer_png"] = None
            answer["viewer_error"] = f"{type(e).__name__}: {e}"
    # what to open in the chat, in order, as absolute paths (the Read tool's): the picture, then its key
    answer["show"] = [str(f) for f in (shot, png) if f is not None]
    return answer
