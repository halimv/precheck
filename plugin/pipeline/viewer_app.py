"""The viewer: PreCheck's web app cut down to one thing, replaying a passed protocol in PyLabRobot's 3D viewer.

    precheck view healed/<name>.json [--port 8010] [--no-browser]

One page: the protocol's steps, PyLabRobot's 3D viewer beside them, and the controls of a replay (play again, pace).
The step being replayed is highlighted as it runs. Nothing else of the app is here: no drafting, no revising, no
execution, nothing sent to a robot. Only a protocol that passes the simulator now is replayed (it is checked when
the viewer starts).
"""

import argparse
import asyncio
import contextlib
import io
import json
import re
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional

from pipeline import paths
from pipeline.deck import ROOT, deck_config_for

PACES = (0.25, 0.5, 1.0, 2.0)
STEP_MARK = re.compile(r"^(\s+)# step (\d+):.*$", re.MULTILINE)

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>__TITLE__: replay</title>
<style>
  :root { color-scheme: light; --ink: #1d2433; --muted: #667085; --line: #e4e7ec; --accent: #2457c5; --now: #fff4d6; }
  * { box-sizing: border-box; }
  body { margin: 0; font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: var(--ink);
         display: grid; grid-template-rows: auto 1fr; height: 100vh; }
  header { display: flex; gap: 16px; align-items: center; padding: 10px 16px; border-bottom: 1px solid var(--line); }
  header h1 { font-size: 16px; margin: 0; }
  header .muted { color: var(--muted); }
  header .controls { margin-left: auto; display: flex; gap: 8px; align-items: center; }
  button { font: inherit; padding: 6px 14px; border-radius: 6px; border: 1px solid var(--accent); background: var(--accent);
           color: #fff; cursor: pointer; }
  button:disabled { opacity: .5; cursor: default; }
  select { font: inherit; padding: 5px; }
  main { display: grid; grid-template-columns: 360px 1fr; min-height: 0; }
  ol { margin: 0; padding: 8px 0; overflow: auto; border-right: 1px solid var(--line); list-style: none; }
  li { padding: 5px 14px; display: grid; grid-template-columns: 34px 1fr; gap: 6px; }
  li .n { color: var(--muted); text-align: right; }
  li.manual .d::before { content: "by hand: "; color: #b54708; font-weight: 600; }
  li.done { color: var(--muted); }
  li.now { background: var(--now); font-weight: 600; }
  #stage { position: relative; }
  iframe { border: 0; width: 100%; height: 100%; }
  #status { position: absolute; left: 12px; bottom: 12px; background: rgba(255,255,255,.92); padding: 6px 10px;
            border-radius: 6px; border: 1px solid var(--line); }
  #status a { color: var(--accent); }
</style></head>
<body>
<header>
  <h1>__TITLE__</h1>
  <span class="muted">Replay only: the protocol that passed the simulator, on PyLabRobot's STAR model. Nothing is sent to a robot.</span>
  <div class="controls">
    <label class="muted">Pace <select id="pace">__PACES__</select></label>
    <button id="play">Replay</button>
  </div>
</header>
<main>
  <ol id="steps"></ol>
  <div id="stage"><iframe id="viewer" title="PyLabRobot 3D viewer"></iframe><div id="status">Starting the viewer...</div></div>
</main>
<script>
const $ = (id) => document.getElementById(id);
let current = -1, total = 0;
async function load() {
  const p = await (await fetch("api/protocol")).json();
  total = p.steps.length;
  for (const s of p.steps) {
    const li = document.createElement("li");
    li.id = "s" + s.step;
    if (s.action === "manual") li.className = "manual";
    li.innerHTML = `<span class="n">${s.step}</span><span class="d"></span>`;
    li.querySelector(".d").textContent = s.description;
    $("steps").append(li);
  }
  play();
  setInterval(poll, 400);
}
async function play() {
  $("play").disabled = true;
  $("status").textContent = "Starting the viewer...";
  const r = await fetch("api/replay", { method: "POST", headers: { "Content-Type": "application/json" },
                                        body: JSON.stringify({ pace: parseFloat($("pace").value) }) });
  const j = await r.json();
  if (!r.ok) { $("status").textContent = j.error; $("play").disabled = false; return; }
  $("viewer").src = j.url;
  mark(0);
}
function mark(n) {
  if (n === current) return;
  current = n;
  for (const li of $("steps").children) {
    const k = parseInt(li.id.slice(1));
    li.classList.toggle("done", k < n);
    li.classList.toggle("now", k === n);
  }
  const now = $("s" + n);
  if (now) now.scrollIntoView({ block: "center", behavior: "smooth" });
}
async function poll() {
  const g = await (await fetch("api/progress")).json();
  mark(g.step || 0);
  if (g.error) $("status").textContent = "The replay stopped: " + g.error;
  else if (g.done) $("status").textContent = `Finished: ${total} steps. The deck stays as the run left it.`;
  else if (g.running && g.step) $("status").textContent = `Step ${g.step} of ${total}`;
  else if (g.running) $("status").textContent = "Waiting for the viewer to connect...";
  $("play").disabled = g.running;
}
load();
</script>
</body></html>
"""


def progress_source(source: str) -> str:
    """The compiled protocol with a progress call before each step (after its `# step N:` comment)."""
    return STEP_MARK.sub(lambda m: f"{m.group(0)}\n{m.group(1)}await __progress__({m.group(2)})", source)


class Replayer:
    """PyLabRobot's viewer and one replay at a time, on an event loop in its own thread."""

    def __init__(self, protocol: Dict[str, Any], deck_config: Dict[str, Any], name: str):
        self.protocol, self.deck_config, self.name = protocol, deck_config, name
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="viewer-loop").start()
        self.session = None
        self.state: Dict[str, Any] = {"step": 0, "running": False, "done": False, "error": None}

    def start(self, pace: float) -> str:
        return asyncio.run_coroutine_threadsafe(self._start(pace), self.loop).result(timeout=60)

    async def _start(self, pace: float) -> str:
        from pipeline.stage4_visualizer import start_visualizer
        if self.session is not None:
            with contextlib.suppress(Exception):
                await self.session.stop()
        self.session = await start_visualizer(self.protocol, self.deck_config, open_browser=False, name=self.name)
        self.state = {"step": 0, "running": True, "done": False, "error": None}
        asyncio.get_running_loop().create_task(self._replay(self.session, pace))
        return self.session.url

    async def _replay(self, session, pace: float) -> None:
        from pipeline.pipetting import set_pace
        from pipeline.stage2_compiler import compile_protocol
        from pipeline.stage4_visualizer import _wait_for_browser

        async def progress(n: int) -> None:
            if self.session is session:
                self.state["step"] = n

        namespace: Dict[str, Any] = {"__progress__": progress}
        source = progress_source(compile_protocol(self.protocol, self.deck_config))
        exec(compile(source, "<viewer_replay>", "exec"), namespace)
        try:
            await _wait_for_browser(session.visualizer, 60.0)
            await asyncio.sleep(1.0)  # let the page draw the deck before anything moves
            set_pace(pace)
            with contextlib.redirect_stdout(io.StringIO()):
                await namespace["run_protocol"](session.lh, session.resources)
            if self.session is session:
                self.state.update(running=False, done=True, step=len(self.protocol["steps"]) + 1)
        except Exception as e:  # noqa: BLE001  a replay of a passed protocol should not fail; say so if it does
            if self.session is session:
                self.state.update(running=False, error=f"{type(e).__name__}: {e}")
        finally:
            set_pace(0.0)


def make_app(protocol: Dict[str, Any], deck_config: Dict[str, Any], name: str):
    from flask import Flask, jsonify, request

    app = Flask(__name__)
    replayer = Replayer(protocol, deck_config, name)
    paces = "".join(f'<option value="{p}"{" selected" if p == 0.5 else ""}>{p:g} s per move</option>' for p in PACES)
    page = PAGE.replace("__TITLE__", name).replace("__PACES__", paces)

    @app.get("/")
    def index():
        return page

    @app.get("/api/protocol")
    def get_protocol():
        return jsonify({"name": name, "steps": [{k: s.get(k) for k in ("step", "action", "labware", "volume_ul",
                                                                          "description")} for s in protocol["steps"]]})

    @app.post("/api/replay")
    def replay():
        pace = float((request.get_json(silent=True) or {}).get("pace", 0.5))
        try:
            return jsonify({"url": replayer.start(min(max(pace, 0.0), 5.0))})
        except Exception as e:  # noqa: BLE001
            return jsonify({"error": f"Could not start the viewer: {type(e).__name__}: {e}"}), 500

    @app.get("/api/progress")
    def progress():
        return jsonify(replayer.state)

    app.replayer = replayer  # for tests
    return app


def passes(protocol: Dict[str, Any], deck_config: Dict[str, Any], name: str) -> Optional[str]:
    """None if the protocol passes the simulator now, else why not."""
    from pipeline.self_heal import SelfHealer
    with contextlib.redirect_stdout(io.StringIO()):
        gate = SelfHealer(deck_config=deck_config, work_dir=str(paths.BUILD / name)).evaluate(protocol, 0)
    return None if gate.passed else gate.summary


def main(argv) -> int:
    parser = argparse.ArgumentParser(prog="precheck view", description=__doc__.split("\n\n")[0])
    parser.add_argument("protocol", help="a protocol that passed (healed/<name>.json)")
    parser.add_argument("--port", type=int, default=0, help="port for the page (default: a free one)")
    parser.add_argument("--no-browser", action="store_true", help="print the address without opening it")
    args = parser.parse_args(argv)
    path = Path(args.protocol)
    path = path if path.is_absolute() or path.exists() else paths.resolve(args.protocol)
    protocol = json.loads(Path(path).read_text())
    deck_config = deck_config_for(protocol, ROOT)
    why = passes(protocol, deck_config, path.stem)
    if why:
        print(f"Not replayed: {path.name} does not pass the simulator now ({why}).", file=sys.stderr)
        return 1
    from werkzeug.serving import make_server
    app = make_app(protocol, deck_config, f"{path.stem} ({len(protocol['steps'])} steps)")
    server = make_server("127.0.0.1", args.port, app, threaded=True)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Replay of {path.name}: {url}\n(viewer only; Ctrl+C stops it)", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
