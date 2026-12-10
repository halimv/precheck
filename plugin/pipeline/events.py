"""A run's progress as it happens, one JSON object per line, so it can be followed live from a terminal or by Claude.

    precheck "<protocol>" --yes --events build/events/trial1.jsonl     (default: build/events/<time>.jsonl)
    precheck watch build/events/trial1.jsonl                            (or: precheck watch --latest)

`watch` prints one readable line per event (a few for an event with a list) and exits when the run ends, or when the
run's process is gone without ending. Each line starts with the event's number, so a watch that was stopped can pick
up where it left off with `--after <n>`.

Every stage writes here: the requirements read from the SOP, each draft attempt and why it was sent back (it does not
compile, it changes the experiment, no real labware for a need), each repair round (where the simulator failed, what
the model proposed, which edits were applied and which rejected, and why), each model of the ladder finishing, and the
end: written to healed/ with its checks, held back with the reasons, or not passing.

Nothing is written unless `configure` was called (the command line does it; the tools and the MCP server do not).
"""

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, TextIO

_state: Dict[str, Any] = {"path": None, "n": 0, "ended": False}


def configure(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    _state.update(path=path, n=0, ended=False)
    return path


def path() -> Optional[Path]:
    return _state["path"]


def emit(kind: str, **data: Any) -> None:
    if _state["path"] is None or _state["ended"]:
        return
    _state["n"] += 1
    event = {"n": _state["n"], "t": round(time.time(), 2), "kind": kind, **data}
    with open(_state["path"], "a") as f:
        f.write(json.dumps(event, default=str) + "\n")


def end(code: Any = 0, message: Optional[str] = None) -> None:
    """The run is over: `code` as sys.exit got it (0, 1, or the message it exits with)."""
    if _state["path"] is None or _state["ended"]:
        return
    if isinstance(code, str):
        code, message = 1, message or code
    emit("end", code=code or 0, message=(message or "").strip() or None)
    _state["ended"] = True


# --- reading it -------------------------------------------------------------------------------------------------------

def describe_step(s: Dict[str, Any]) -> str:
    parts = [str(s.get("action", "?"))]
    if s.get("volume_ul") is not None:
        parts.append(f"{s['volume_ul']:g} uL" if isinstance(s["volume_ul"], (int, float)) else f"{s['volume_ul']} uL")
    if s.get("labware"):
        parts.append(f"{'from' if s.get('action') == 'aspirate' else 'in' if s.get('action') != 'dispense' else 'into'} "
                     f"{s['labware']}" + (f" col {s['column']}" if s.get("column") is not None else ""))
    if s.get("channels") is not None and s.get("channels") != list(range(8)):
        parts.append(f"channels {s['channels']}")
    if s.get("action") == "manual" and s.get("instruction"):
        parts.append(f"\"{_short(s['instruction'], 80)}\"")
    return " ".join(parts)


def describe_edit(e: Dict[str, Any]) -> str:
    if e.get("op") == "set_initial_volume":
        return f"load {e.get('volume_ul')} uL into {e.get('labware')} before the run"
    if e.get("op") == "replace_step":
        new = e.get("new_steps") or []
        if not new:
            return f"delete step {e.get('step')}"
        return f"replace step {e.get('step')} with {len(new)} step(s): " + "; ".join(describe_step(s) for s in new[:6]) \
            + (f"; and {len(new) - 6} more" if len(new) > 6 else "")
    return json.dumps(e)


def _short(text: Any, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _bullets(items: List[Any], n: int = 12, width: int = 300) -> List[str]:
    lines = [f"    - {_short(i, width)}" for i in items[:n]]
    if len(items) > n:
        lines.append(f"    - and {len(items) - n} more")
    return lines


def lines(ev: Dict[str, Any]) -> List[str]:
    """The event as a person reads it."""
    k = ev.get("kind")
    if k == "start":
        return [f"precheck started: {ev.get('what')} (target {ev.get('target')})"]
    if k == "requirements":
        return [f"Requirements read from the SOP: {len(ev.get('requirements') or [])}"] + _bullets(
            [f"{r.get('id')}: {r.get('what') or ''} {r.get('volume_ul', '')}{' uL' if r.get('volume_ul') else ''}"
             f" ({_short(r.get('quote'), 90)})" for r in ev.get("requirements") or []], n=30, width=160)
    if k == "briefing":
        return [f"The scientist's answers before drafting: {len(ev.get('answers') or [])}"] + _bullets(
            [f"{b.get('question')} -> {b.get('answer')}" for b in ev.get("answers") or []], n=20, width=200)
    if k == "practices":
        return [f"Practices to follow: {len(ev.get('adopted') or [])}"] + _bullets(ev.get("adopted") or [])
    if k == "labware_plan":
        return [f"Labware the scientist chose (target {ev.get('target')}): {len(ev.get('items') or [])}"] + _bullets(
            [f"{i.get('name')} = {i.get('type')}" + (f" (for {i['named']})" if i.get("named") else "")
             for i in ev.get("items") or []])
    if k == "requirements_rejected":
        return [f"REJECTED requirements, attempt {ev.get('attempt')}: sent back to the reader"] + _bullets(ev.get("errors") or [])
    if k == "draft_rejected":
        why = {"structure": "it does not compile", "fidelity": "it changes the experiment",
               "deck": "no real labware for some needs"}.get(ev.get("reason"), ev.get("reason"))
        return [f"REJECTED draft attempt {ev.get('attempt')} ({why}): sent back to the drafter"] + _bullets(ev.get("errors") or [])
    if k == "operations":
        return [f"Plan written as {ev.get('operations')} assay operation(s), expanded into {ev.get('steps')} steps"]
    if k == "draft":
        return [f"Draft written: {ev.get('file')} ({ev.get('steps')} steps, {ev.get('attempts')} attempt(s), "
                f"${ev.get('cost_usd', 0):.3f}); {ev.get('assumptions', 0)} assumption(s) for the scientist"]
    if k == "heal_start":
        return [f"Checking and repairing: {' -> '.join(ev.get('models') or [])}, up to {ev.get('max_rounds')} round(s) "
                f"each, on {ev.get('simulated_on')}"]
    if k == "gate":
        where = f" at step {ev['step']}" if ev.get("step") is not None else ""
        if ev.get("passed"):
            return [f"Round {ev.get('round')}: PASSED compile and simulate ({ev.get('step_count')} steps)"]
        out = [f"Round {ev.get('round')}: FAILED {ev.get('stage')}{where}"
               + (f" [{ev['error_code']}]" if ev.get("error_code") else "") + f": {_short(ev.get('summary'), 300)}"]
        if ev.get("explanation") and ev.get("explanation") != ev.get("summary"):
            out.append(f"    why: {_short(ev['explanation'], 300)}")
        return out
    if k == "escalate":
        return [f"Round {ev.get('round')}: {ev.get('code')} at step {ev.get('step')} came back {ev.get('repeats')} time(s): "
                "the model is asked to reason past the knowledge base"]
    if k == "model_request":
        return [f"Round {ev.get('round')}: asking {ev.get('model') or 'the model'} for a repair"
                + (" (escalated)" if ev.get("escalated") else "")]
    if k == "model_reply":
        out = [f"Round {ev.get('round')}: the model says: {_short(ev.get('reasoning'), 400)}"]
        edits = ev.get("edits") or []
        out += [f"    proposes: {describe_edit(e)}" for e in edits[:8]] or ["    proposes no edits"]
        if len(edits) > 8:
            out.append(f"    proposes {len(edits) - 8} more edit(s)")
        return out
    if k == "edits":
        if not ev.get("accepted"):
            return [f"Round {ev.get('round')}: REJECTED every edit (the reasons go back to the model):"] + _bullets(ev.get("errors") or [])
        out = [f"Round {ev.get('round')}: applied: {_short(ev.get('description'), 300)} ({ev.get('step_count')} steps now)"]
        if ev.get("errors"):
            out += ["    but REJECTED:"] + _bullets(ev["errors"])
        return out
    if k == "tier":
        return [f"{ev.get('model')}: {ev.get('status')} after {ev.get('rounds')} repair round(s) (${ev.get('cost_usd', 0):.3f})"]
    if k == "gave_up":
        return [f"NOT READY: no model made it pass the simulator. Summary: {ev.get('summary')}"]
    if k == "not_written":
        return ["NOT WRITTEN: it passed the simulator but was held back:"] + _bullets(
            [x for x in str(ev.get("reason") or "").splitlines() if x.strip()], n=15)
    if k == "passed":
        out = [f"PASSED and written: {ev.get('ir')}"]
        o = ev.get("outcomes") or {}
        if o:
            out.append(f"    outcomes: {o.get('pass', 0)} met, {o.get('fail', 0)} not met, {o.get('error', 0)} not checkable")
        out.append(f"    {ev.get('advisories', 0)} SOP difference(s) to review, {ev.get('open_questions', 0)} open "
                   f"question(s) for the scientist; cost ${ev.get('cost_usd', 0):.3f}")
        pr = ev.get("practices") or {}
        if any(pr.values()):
            out.append(f"    practices you chose: {pr.get('followed', 0)} followed, {pr.get('not followed', 0)} not "
                       f"followed, {pr.get('not checkable', 0)} not checkable from the steps")
        out.append(f"    report: {ev.get('report')}")
        out.append(f"    next: show the scientist the deck and labware it needs (deck_preview with protocol {ev.get('ir')}),")
        out.append(f"          then offer the 3D replay of it: precheck view {ev.get('ir')}")
        return out
    if k == "end":
        return [f"Finished{'' if not ev.get('code') else ' (stopped)'}" + (f": {_short(ev['message'], 300)}" if ev.get("message") else "")]
    return [f"{k}: {_short(json.dumps({x: y for x, y in ev.items() if x not in ('n', 't', 'kind')}), 300)}"]


def _alive(pid: Any) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def latest(folder: Path) -> Optional[Path]:
    files = sorted(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def watch(file: Path, after: int = 0, out: TextIO = sys.stdout, poll_s: float = 0.5, wait_s: float = 120.0) -> int:
    """Print each event of `file` as it is written, until the run ends. Returns 0 when it ended, 1 when its process
    is gone without ending (or the file never appeared)."""
    waited = 0.0
    while not file.exists():
        if waited >= wait_s:
            print(f"#0 No events at {file} after {wait_s:.0f} s: did the run start?", file=out, flush=True)
            return 1
        time.sleep(poll_s)
        waited += poll_s
    pid, buf = None, ""
    with open(file) as f:
        while True:
            chunk = f.readline()
            if chunk:
                buf += chunk
                if not buf.endswith("\n"):
                    continue
                line, buf = buf.strip(), ""
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                pid = ev.get("pid", pid)
                if ev.get("n", 0) > after:
                    for i, text in enumerate(lines(ev)):
                        print(f"#{ev.get('n')} {text}" if i == 0 else f"   {text}", file=out, flush=True)
                if ev.get("kind") == "end":
                    return 0
                continue
            if pid is not None and not _alive(pid):
                print("#- precheck stopped without finishing (its process is gone): see its output", file=out, flush=True)
                return 1
            time.sleep(poll_s)


def main(argv: List[str]) -> int:
    """precheck watch <events.jsonl> [--after N] | precheck watch --latest [--after N]"""
    from pipeline import paths
    after = 0
    if "--after" in argv:
        i = argv.index("--after")
        after = int(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    if not argv or argv[0] == "--latest":
        file = latest(paths.BUILD / "events")
        if file is None:
            print(f"No runs in {paths.BUILD / 'events'} yet.", file=sys.stderr)
            return 1
        print(f"# following {paths.in_work(file)}", flush=True)
    else:
        file = Path(argv[0]) if Path(argv[0]).is_absolute() else paths.WORK / argv[0]
    return watch(file, after)
