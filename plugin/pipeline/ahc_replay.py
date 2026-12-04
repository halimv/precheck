"""Run a PreCheck protocol in AHC's simulator, step by step, through AHC's own tools: no model in the loop.

The protocol must be one AHC can run as written: made in AHC mode (`pipeline.py --target ahc`) or moved there
(`pipeline.py --to-ahc`), so every item of its deck is on its AHC layout (healed/<stem>.ahc_layout.yaml) and it has no
device steps. Each IR step becomes the AHC call that does it:

    tips_on   -> pick_up_tips (the tip column's rows for the step's channels)
    aspirate  -> aspirate      dispense -> dispense      (plate wells, or the container itself)
    tips_off  -> drop_tips
    manual    -> request_manual_step (instruction, labware, about how long, the wells it empties)

around AHC's own session: configure the simulated STARlet, report the plan and the deck, load the layout, check the
deck, then the steps, then check the final volumes against the ones the IR leaves (`volumes_match`, judged by AHC's
digital twin). AHC asks a person to confirm a new deck and each manual step; in simulation this replay records those
verdicts with a note saying no person was there, so no record claims a person approved. Any call AHC refuses stops
the replay, and the refusal is reported.

It runs in the Python AHC runs in (it needs `mcp` and `yaml`, not PreCheck's own packages):

    <AHC's python> pipeline/ahc_replay.py healed/<stem>.json --task <task folder> [--ahc-mcp <ahc-mcp>]

The task folder gets AHC's run log (.ahc/runs/*.jsonl) and replay.json: each call, what AHC answered, the manual
steps, refusals, and the final volume check.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROWS = "ABCDEFGH"
MAX_PLAN = 40  # AHC's report_decision takes a plan of 1 to 40 steps
DEVICE = "starlet.pip"
NO_PERSON = ("Automated simulation replay of a PreCheck protocol: no person. Recorded so the run can go on; nothing "
             "here is a person's verdict.")


class NotForAHC(ValueError):
    """The protocol has a step AHC has no tool for (a device step): move it to AHC first (--to-ahc)."""


def _wells(labware: str, column: int, channels: List[int]) -> List[str]:
    """AHC targets for one plate or tip-rack column on these channels: one range when the rows are contiguous."""
    chans = sorted(channels)
    if chans == list(range(chans[0], chans[-1] + 1)):
        first, last = ROWS[chans[0]], ROWS[chans[-1]]
        return [f"{labware}:{first}{column}" if first == last else f"{labware}:{first}{column}:{last}{column}"]
    return [f"{labware}:{ROWS[c]}{column}" for c in chans]


def calls_for(protocol: Dict[str, Any], kinds: Dict[str, str]) -> List[Tuple[int, str, Dict[str, Any]]]:
    """(IR step, AHC tool, arguments) for every step, in order. `kinds` is each labware's kind on the deck (plate,
    tip_rack, container, trash). Raises NotForAHC on a step AHC has no tool for."""
    out = []
    for s in protocol["steps"]:
        n, action, lid, chans = s["step"], s["action"], s.get("labware"), s.get("channels", [0])
        if action == "tips_on":
            out.append((n, "pick_up_tips", {"device": DEVICE, "tips": _wells(lid, s["column"], chans)}))
        elif action in ("aspirate", "dispense"):
            targets = _wells(lid, s["column"], chans) if kinds.get(lid) == "plate" else [lid]
            out.append((n, action, {"device": DEVICE, "targets": targets, "volumes": float(s["volume_ul"])}))
        elif action == "tips_off":
            out.append((n, "drop_tips", {"device": DEVICE}))
        elif action == "manual":
            args: Dict[str, Any] = {"instruction": s["instruction"],
                                    "why": "PreCheck's protocol hands this step to the operator"}
            if lid:
                args["labware"] = [lid]
            if isinstance(s.get("duration_min"), (int, float)):
                args["duration_min"] = float(s["duration_min"])
            empties = [t for e in s.get("empties") or []
                       for t in _wells(e["labware"], e["column"], e.get("channels", list(range(8))))]
            if empties:
                args["empties"] = empties
            out.append((n, "request_manual_step", args))
        else:
            raise NotForAHC(f"step {n} is '{action}', which AHC has no tool for: move the protocol to AHC first "
                            "(pipeline.py --to-ahc), which makes device steps manual steps")
    return out


def expected_volumes(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Dict[str, float]:
    """The volume the IR leaves in every plate well it touches, as AHC targets ({"plate:A1": uL}): what was loaded,
    plus what was dispensed, less what was drawn, and 0 for the wells a manual step empties."""
    from collections import defaultdict
    vol: Dict[str, float] = defaultdict(float)
    for key, v in (protocol.get("initial_volumes_ul") or {}).items():
        if ":" not in key:  # a trough or tube: its own volume
            vol[key] = float(v)
        else:
            lid, _, spec = key.partition(":")
            parts = spec.split(":")
            if len(parts) == 2 and parts[0][:1] in ROWS:
                (r1, c1), (r2, c2) = (ROWS.index(parts[0][0]), int(parts[0][1:])), (ROWS.index(parts[1][0]), int(parts[1][1:]))
                for c in range(min(c1, c2), max(c1, c2) + 1):
                    for r in range(min(r1, r2), max(r1, r2) + 1):
                        vol[f"{lid}:{ROWS[r]}{c}"] = float(v)
            elif parts[0][:1] in ROWS:
                vol[f"{lid}:{parts[0]}"] = float(v)
    touched = set()
    for s in protocol["steps"]:
        lid, action = s.get("labware"), s["action"]
        if action in ("aspirate", "dispense") and kinds.get(lid) == "plate":
            for ch in s.get("channels", [0]):
                well = f"{lid}:{ROWS[ch]}{s['column']}"
                vol[well] += float(s["volume_ul"]) * (1 if action == "dispense" else -1)
                touched.add(well)
        elif action in ("aspirate", "dispense") and kinds.get(lid) == "container":
            vol[lid] += float(s["volume_ul"]) * len(s.get("channels", [0])) * (1 if action == "dispense" else -1)
            if action == "dispense":  # what is dispensed into is checked; a source only drawn from is not
                touched.add(lid)
        elif action == "manual":
            for e in s.get("empties") or []:
                for ch in e.get("channels", list(range(8))):
                    well = f"{e['labware']}:{ROWS[ch]}{e['column']}"
                    vol[well] = 0.0
                    touched.add(well)
    return {w: round(max(vol[w], 0.0), 3) for w in sorted(touched)}


def plan_for(protocol: Dict[str, Any]) -> Tuple[List[str], Dict[int, int]]:
    """AHC's plan for the protocol (report_decision takes at most 40 steps, so the IR's steps go in groups, one plan
    step per group), and the plan step each IR step belongs to. Plan step 1 loads the layout, 2 checks the deck, the
    last checks the final volumes."""
    steps = protocol["steps"]
    size = -(-len(steps) // (MAX_PLAN - 3))
    groups = [steps[i:i + size] for i in range(0, len(steps), size)]
    plan_step_of = {s["step"]: 3 + g for g, group in enumerate(groups) for s in group}
    plan = (["Load PreCheck's deck as its AHC layout", "Check the deck matches the layout"]
            + [(f"IR step {g[0]['step']}" if len(g) == 1 else f"IR steps {g[0]['step']}-{g[-1]['step']}")
               + f": {g[0].get('description') or g[0]['action']}" for g in groups]
            + ["Check the final volumes against the ones PreCheck's protocol leaves"])
    return plan, plan_step_of


def layout_name(stem: str) -> str:
    """A name AHC saves a layout under: letters, digits, '_', '.', '-', at most 64 characters. A longer protocol name
    keeps its start and its end (the date and the version, which tell versions apart)."""
    import re
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", stem).lstrip("_.-") or "precheck"
    return name if len(name) <= 64 else f"{name[:36]}-{name[-27:]}"


def _kinds(layout: Dict[str, Any]) -> Dict[str, str]:
    """Each layout labware's kind, from its AHC type."""
    out = {}
    for carrier in layout.get("carriers", []):
        for item in (carrier.get("sites") or {}).values():
            t = item["type"].lower()
            out[item["name"]] = ("tip_rack" if "tiprack" in t else "plate" if "wellplate" in t else "container")
    return out


def _answer(result: Any) -> Tuple[bool, Any]:
    texts = [c.text for c in result.content if getattr(c, "text", None)]
    error = bool(getattr(result, "is_error", getattr(result, "isError", False)))
    try:
        return error, json.loads(texts[0]) if texts else {}
    except json.JSONDecodeError:
        return error, {"text": "\n".join(texts)}


async def replay(protocol_path: Path, task: Path, ahc_mcp: str, layout_path: Optional[Path] = None,
                 log=print, pace_s: float = 0.0) -> Dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    protocol = json.loads(protocol_path.read_text())
    layout_path = layout_path or protocol_path.with_name(f"{protocol_path.stem}.ahc_layout.yaml")
    layout = yaml.safe_load(layout_path.read_text())
    kinds = _kinds(layout)
    calls = calls_for(protocol, kinds)
    expected = expected_volumes(protocol, kinds)
    plan, plan_step_of = plan_for(protocol)
    record: Dict[str, Any] = {"protocol": str(protocol_path), "layout": str(layout_path), "task": str(task),
                              "ahc_mcp": ahc_mcp, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "calls": [],
                              "refused": None, "manual_steps": 0, "finished": False}
    task.mkdir(parents=True, exist_ok=True)
    params = StdioServerParameters(command=ahc_mcp, args=["--backend", "sim", "--device", "hamilton.starlet",
                                                          "--workspace", str(task)])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            async def call(tool: str, args: Dict[str, Any], ir_step: Optional[int] = None) -> Any:
                error, answer = _answer(await session.call_tool(tool, args))
                record["calls"].append({"tool": tool, "ir_step": ir_step, "ok": not error,
                                        **({"answer": answer} if error else {})})
                if error:
                    record["refused"] = {"tool": tool, "ir_step": ir_step, "args": args, "answer": answer}
                    raise RuntimeError(f"AHC refused {tool} (IR step {ir_step}): {answer}")
                return answer

            async def confirm(answer: Dict[str, Any], what: str) -> None:
                """A check AHC leaves to a person: recorded as passed, saying no person was there."""
                if answer.get("verdict") == "pending" and answer.get("check_id"):
                    await call("record_verdict", {"check_id": answer["check_id"], "verdict": "pass", "note": NO_PERSON})
                    record.setdefault("recorded_for_the_person", []).append(what)

            try:
                overview = await call("lab_overview", {})
                record["ahc_version"] = overview.get("version") or overview.get("ahc_version")
                configured = await call("configure_devices", {"devices": [{"id": "starlet", "model": "hamilton.starlet",
                                                                           "backend": "sim"}]})
                await call("confirm_config", {"summary": configured["config"]["confirm_summary"]})
                await call("report_decision", {"decision": f"Replay PreCheck's protocol {protocol_path.name} in "
                                                           "simulation, step by step", "plan": plan, "layout": layout})
                await call("load_layout", {"plan_step": 1, "layout": layout, "name": layout_name(protocol_path.stem)})
                await confirm(await call("verify", {"check": "deck_matches_layout", "plan_step": 2}), "deck_matches_layout")
                log(f"[ahc] deck loaded and checked; {len(calls)} steps to replay")
                for ir_step, tool, args in calls:
                    if pace_s:  # so a person watching AHC's dashboard can follow it
                        await asyncio.sleep(pace_s)
                    answer = await call(tool, {**args, "plan_step": plan_step_of[ir_step]}, ir_step)
                    if tool == "request_manual_step":
                        record["manual_steps"] += 1
                        await confirm(answer, f"manual step (IR step {ir_step})")
                if expected:
                    check = await call("verify", {"check": "volumes_match", "plan_step": len(plan),
                                                  "expected": expected, "tolerance_ul": 0.5})
                    record["volumes_match"] = {"verdict": check.get("verdict"), "wells": len(expected)}
                await call("report_decision", {"decision": "Replay finished", "plan_done": True})
                record["finished"] = True
            except RuntimeError as e:
                log(f"[ahc] {e}")
    record["ended"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    record["run_logs"] = [str(p) for p in sorted((task / ".ahc" / "runs").glob("*.jsonl"))]
    (task / "replay.json").write_text(json.dumps(record, indent=2, default=str))
    return record


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run a PreCheck protocol in AHC's simulator through AHC's tools.")
    parser.add_argument("protocol", help="healed/<stem>.json, made in AHC mode or moved there with --to-ahc")
    parser.add_argument("--task", required=True, help="AHC task folder (its run log and replay.json go here)")
    parser.add_argument("--layout", default=None, help="the AHC layout (default: healed/<stem>.ahc_layout.yaml)")
    parser.add_argument("--ahc-mcp", default=str(Path(sys.executable).parent / "ahc-mcp"),
                        help="AHC's MCP server command (default: ahc-mcp next to this Python)")
    parser.add_argument("--pace", type=float, default=0.0,
                        help="seconds to wait before each step, to follow it on AHC's dashboard (default 0)")
    args = parser.parse_args(argv)
    try:
        record = asyncio.run(replay(Path(args.protocol), Path(args.task).resolve(), args.ahc_mcp,
                                    Path(args.layout) if args.layout else None, pace_s=args.pace))
    except NotForAHC as e:
        print(f"Not replayed: {e}", file=sys.stderr)
        return 2
    vm = record.get("volumes_match") or {}
    print(f"{'FINISHED' if record['finished'] else 'STOPPED'}: {len(record['calls'])} AHC calls, "
          f"{record['manual_steps']} manual step(s), final volumes {vm.get('verdict', 'not checked')}"
          + (f"; refused: {record['refused']['tool']} at IR step {record['refused']['ir_step']}" if record["refused"] else ""))
    print(f"Run log: {', '.join(record['run_logs'])}\nReplay record: {Path(args.task) / 'replay.json'}")
    return 0 if record["finished"] else 1


if __name__ == "__main__":
    sys.exit(main())
