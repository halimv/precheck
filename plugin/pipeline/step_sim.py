"""Step-by-step simulation: the simulator as a debugger, not only a gate.

Stage 3 (pipeline/stage3_simulator.py) runs the whole compiled protocol and stops at the first exception. That is the
right gate, but a poor debugger: it names one failure, and says nothing about what the deck held at any step.

`simulate` runs the same IR on the same STAR model (ChatterBox, tip and volume tracking on), one IR step at a time,
using the compiler's own translation of each step (`stage2_compiler.translate_step`). After every step it records:

- what PyLabRobot's trackers hold: every reagent container's volume, the wells the step touched, which channels hold
  a tip;
- what each of those holds, reagent by reagent (`design_review.trace_mixtures`, which follows every microliter), so
  "column 3 holds 100 uL" also says "of which 1 uL is culture".

With `keep_going` (the default), a failing step is recorded with its lab-concept diagnostic
(pipeline/diagnostics.py) and the run carries on, so one call lists every failure. A failure after an earlier one is
marked `after_earlier_failure`: it may only be a consequence (no tip was picked up, so the next aspirate fails too).

`state_at` answers "what was on the deck after step N": every container and every non-empty well, with contents.
"""

import asyncio
import concurrent.futures
import contextlib
import io
from typing import Any, Dict, List, Optional, Tuple

from pylabrobot.resources import set_tip_tracking, set_volume_tracking

from pipeline import diagnostics
from pipeline.deck import build_deck, machines
from pipeline.design_review import trace_mixtures
from pipeline.instrument import firmware_configuration
from pipeline.pipetting import close_device, mounted_channels, open_device
from pipeline.stage2_compiler import CompilationError, translate_step, venus_troughs

ROWS = "ABCDEFGH"
# Everything a translated step may call, as compile_protocol imports it.
HEADER = ("from pipeline.deck import heater_shaker, reach\n"
          "from pipeline.pipetting import aspirate, dispense, manual_step, tips_off, tips_on\n")


def _round(v: float) -> float:
    return round(v, 3) if abs(v) >= 0.001 else float(f"{v:.3g}")


def _contents(mix: Dict[str, float]) -> Dict[str, float]:
    return {k: _round(v) for k, v in sorted(mix.items(), key=lambda kv: -kv[1]) if v > 1e-9}


def _kinds(deck_config: Dict[str, Any]) -> Dict[str, str]:
    return {lid: spec["kind"] for lid, spec in deck_config["labware"].items()}


def _touched(step: Dict[str, Any], kinds: Dict[str, str]) -> List[Tuple[str, Optional[int], Optional[int]]]:
    """The places a step acts on: (labware, column, row) for plate wells, (labware, None, None) otherwise."""
    lid = step.get("labware")
    places = []
    if step.get("action") == "manual":
        for e in step.get("empties") or []:
            places += [(e.get("labware"), e.get("column"), ch) for ch in e.get("channels", list(range(8)))]
        return places
    if step.get("action") in ("tips_on", "tips_off") or lid not in kinds or kinds[lid] in ("tip_rack", "trash"):
        return places
    if kinds[lid] == "plate" and step.get("column") is not None:
        return [(lid, step["column"], ch) for ch in step.get("channels", [0])]
    return [(lid, None, None)]


def _well_name(lid: str, col: Optional[int], row: Optional[int]) -> str:
    return lid if col is None else f"{lid}:{ROWS[row]}{col}"


def _plr_volume(res: Dict[str, Any], lid: str, col: Optional[int], row: Optional[int]) -> Optional[float]:
    try:
        r = res[lid] if col is None else res[lid].get_item(f"{ROWS[row]}{col}")
        return _round(r.tracker.get_used_volume())
    except Exception:
        return None


def _traced(protocol: Dict[str, Any], kinds: Dict[str, str], upto: int) -> Dict[Any, Dict[str, float]]:
    where, _ = trace_mixtures({**protocol, "steps": protocol.get("steps", [])[:upto]}, kinds)
    return where


def _mix_at(where: Dict[Any, Dict[str, float]], kinds: Dict[str, str], lid: str, col: Optional[int],
            row: Optional[int]) -> Dict[str, float]:
    key = (lid, col, row) if kinds.get(lid) == "plate" else lid
    return where.get(key, {})


async def _run(protocol: Dict[str, Any], deck_config: Dict[str, Any], keep_going: bool,
               stop_after: Optional[int]) -> Dict[str, Any]:
    set_tip_tracking(True)
    set_volume_tracking(True)
    kinds = _kinds(deck_config)
    troughs = venus_troughs(deck_config)
    namespace: Dict[str, Any] = {}
    exec(compile(HEADER, "<step header>", "exec"), namespace)
    deck, res = build_deck(deck_config, protocol.get("initial_volumes_ul"))
    containers = [lid for lid, k in kinds.items() if k == "container"]
    steps = protocol.get("steps", [])
    records: List[Dict[str, Any]] = []
    violations: List[Dict[str, Any]] = []
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        lh = await open_device(deck, "chatterbox", firmware_configuration(deck_config))
        for machine in machines(res):
            await machine.setup()
        try:
            for i, step in enumerate(steps):
                n = step.get("step", i + 1)
                record: Dict[str, Any] = {"step": n, "action": step.get("action"), "labware": step.get("labware"),
                                          "description": step.get("description"), "ok": True}
                if step.get("sop") is not None:
                    record["sop"] = step["sop"]
                try:
                    code = translate_step(step, kinds, troughs)
                    body = "\n".join("    " + line for line in code.splitlines())
                    exec(compile(f"async def _step(lh, res):\n{body}\n", f"<step {n}>", "exec"), namespace)
                    await namespace["_step"](lh, res)
                except CompilationError as e:
                    record.update(ok=False, stage="compile", error=str(e))
                except Exception as exc:  # what PyLabRobot (or a device) refused
                    state = diagnostics.capture_state(lh, res, deck_config, step)
                    diag = diagnostics.translate(exc, step, protocol, res, state)
                    record.update(ok=False, stage="simulate", error=diag["raw_error"], error_code=diag["error_code"],
                                  explanation=diag["explanation"], suggested_fixes=diag["suggested_fixes"])
                if not record["ok"]:
                    v = {k: record[k] for k in ("step", "action", "labware", "stage", "error", "error_code",
                                                "explanation", "suggested_fixes") if k in record}
                    if violations:
                        v["after_earlier_failure"] = True
                    violations.append(v)
                where = _traced(protocol, kinds, i + 1)
                record["tips_mounted"] = mounted_channels(lh)
                record["containers_ul"] = {lid: _plr_volume(res, lid, None, None) for lid in containers}
                record["touched"] = [
                    {"where": _well_name(lid, col, row), "ul": _plr_volume(res, lid, col, row),
                     "contents": _contents(_mix_at(where, kinds, lid, col, row))}
                    for lid, col, row in _touched(step, kinds)]
                records.append(record)
                if (not record["ok"] and not keep_going) or (stop_after is not None and n == stop_after):
                    break
            final = _deck_state(res, deck_config, kinds, _traced(protocol, kinds, len(records)), lh)
        finally:
            for machine in machines(res):
                await machine.stop()
            await close_device(lh)
    return {
        "status": "PASSED" if not violations else "FAILED",
        "steps_run": len(records),
        "steps_total": len(steps),
        "violations": violations,
        "steps": records,
        "final_state": final,
        "log": log.getvalue(),
    }


def _deck_state(res: Dict[str, Any], deck_config: Dict[str, Any], kinds: Dict[str, str],
                where: Dict[Any, Dict[str, float]], lh: Any) -> Dict[str, Any]:
    """Every container and every non-empty plate well: PyLabRobot's volume and the traced contents."""
    containers, wells = {}, {}
    for lid, kind in kinds.items():
        if kind == "container":
            containers[lid] = {"ul": _plr_volume(res, lid, None, None), "contents": _contents(where.get(lid, {}))}
        elif kind == "plate":
            plate = res[lid]
            for col in range(1, (getattr(plate, "num_items_x", 12) or 12) + 1):
                for row in range(getattr(plate, "num_items_y", 8) or 8):
                    vol = _plr_volume(res, lid, col, row)
                    mix = where.get((lid, col, row), {})
                    if (vol or 0) > 1e-9 or sum(mix.values()) > 1e-9:
                        wells[_well_name(lid, col, row)] = {"ul": vol, "contents": _contents(mix)}
    return {"tips_mounted": mounted_channels(lh), "containers": containers, "wells": wells}


def _in_loop(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:  # already in a loop (Jupyter, a server)
        return pool.submit(asyncio.run, coro).result()


def simulate(protocol: Dict[str, Any], deck_config: Dict[str, Any], keep_going: bool = True,
             include_steps: bool = True) -> Dict[str, Any]:
    """Run the protocol step by step on the simulated STAR. Returns {"status", "violations", "steps" (one record per
    step: ok, error and diagnostic if it failed, tips, container volumes, the wells it touched with their contents),
    "final_state"}. With `include_steps=False` the per-step records are left out (for a short answer)."""
    out = _in_loop(_run(protocol, deck_config, keep_going, None))
    out.pop("log", None)
    if not include_steps:
        out.pop("steps")
    return out


def state_at(protocol: Dict[str, Any], deck_config: Dict[str, Any], step: int) -> Dict[str, Any]:
    """The deck after step `step` (an IR step number): what that step did, and every container and non-empty well,
    with PyLabRobot's volume and the traced contents. Failures before it are listed: the state is the simulator's,
    after it refused those steps."""
    numbers = [s.get("step") for s in protocol.get("steps", [])]
    if step not in numbers:
        raise ValueError(f"step {step} is not in the protocol (it has steps {numbers[0]}-{numbers[-1]})"
                         if numbers else "the protocol has no steps")
    out = _in_loop(_run(protocol, deck_config, True, step))
    record = out["steps"][-1]
    return {"step": step, "this_step": record, "failures_so_far": out["violations"], "state": out["final_state"]}
