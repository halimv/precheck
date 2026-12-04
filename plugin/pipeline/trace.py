"""The translation, traceable both ways: SOP sentence -> requirement -> operation -> IR steps -> script lines.

PreCheck's product is a translation of a document into a robot protocol, and a translation is trusted when each part
of it can be checked against its source. The pieces are already tagged: every requirement carries its SOP quote
(pipeline/fidelity.py), steps carry the requirement they carry out ("sop") and the operation they came from ("op",
pipeline/operations.py), and the compiler marks every step in the script with a `# step N` comment
(pipeline/stage2_compiler.py). This module joins them:

- `trace` gives one row per requirement (its quote, how it is carried out, its operations, steps and script lines),
  the steps that move liquid with no requirement behind them, and requirements nothing carries out;
- `trace_step` and `trace_requirement` answer one question each, with the script's own lines;
- `markdown` renders the table a scientist reads to review the translation.

Script line numbers are those of the standalone script written to healed/ (`<stem>_plr.py`).
"""

from typing import Any, Dict, List, Optional, Tuple

from pipeline.stage2_compiler import compile_standalone

LIQUID = ("aspirate", "dispense", "empty", "manual", "incubate", "shake")


def _tags(step: Dict[str, Any]) -> List[str]:
    tag = step.get("sop")
    if isinstance(tag, str):
        return [tag]
    return [t for t in tag if isinstance(t, str)] if isinstance(tag, list) else []


def script_lines(protocol: Dict[str, Any], deck_config: Dict[str, Any]) -> Tuple[List[str], Dict[int, Tuple[int, int]]]:
    """The standalone script's lines and, for each IR step number, the (first, last) script line it compiled to
    (1-based, the `# step N` comment included)."""
    code = compile_standalone(protocol, deck_config, protocol.get("deck_config") or "deck", "protocol_plr.py")
    lines = code.splitlines()
    marks = []
    for i, line in enumerate(lines, start=1):
        s = line.strip()
        if s.startswith("# step "):
            head = s[len("# step "):].split(":", 1)[0].strip()
            if head.isdigit():
                marks.append((int(head), i))
    ranges: Dict[int, Tuple[int, int]] = {}
    for k, (n, start) in enumerate(marks):
        end = marks[k + 1][1] - 1 if k + 1 < len(marks) else start
        if k + 1 == len(marks):  # the last step runs until the function body ends
            while end + 1 <= len(lines) and lines[end].startswith("    "):
                end += 1
        ranges[n] = (start, end)
    return lines, ranges


def _runs(numbers: List[int]) -> str:
    """[1, 2, 3, 7, 9, 10] -> '1-3, 7, 9-10'."""
    numbers = sorted(set(numbers))
    out, i = [], 0
    while i < len(numbers):
        j = i
        while j + 1 < len(numbers) and numbers[j + 1] == numbers[j] + 1:
            j += 1
        out.append(f"{numbers[i]}" if i == j else f"{numbers[i]}-{numbers[j]}")
        i = j + 1
    return ", ".join(out)


def _line_span(ranges: Dict[int, Tuple[int, int]], steps: List[int]) -> List[Tuple[int, int]]:
    spans: List[Tuple[int, int]] = []
    for n in sorted(steps):
        if n not in ranges:
            continue
        a, b = ranges[n]
        if spans and a == spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], b)
        else:
            spans.append((a, b))
    return spans


def trace(protocol: Dict[str, Any], deck_config: Dict[str, Any]) -> Dict[str, Any]:
    """The whole translation as a table. Returns {"requirements": [...], "untraced_steps": [...],
    "unrealized": [...], "operations": [...], "script": "protocol_plr.py line numbers"}."""
    from pipeline.fidelity import describe

    steps = protocol.get("steps", [])
    _, ranges = script_lines(protocol, deck_config)
    by_req: Dict[str, List[Dict[str, Any]]] = {}
    for s in steps:
        for t in _tags(s):
            by_req.setdefault(t, []).append(s)
    ops = {o.get("id"): o for o in protocol.get("operations") or []}
    outside = set(protocol.get("outside_run") or [])
    rows = []
    for r in protocol.get("requirements") or []:
        rid = r["id"]
        tagged = by_req.get(rid, [])
        numbers = [s.get("step") for s in tagged]
        actions = {s.get("action") for s in tagged}
        how = ("before or after the run, by hand" if rid in outside else "not carried out" if not tagged else
               "by hand" if actions <= {"manual"} else
               "on a device" if actions <= {"incubate", "shake"} else "on the robot"
               + (" and by hand" if "manual" in actions else ""))
        rows.append({
            "id": rid, "section": r.get("section"), "requirement": describe(r), "quote": r.get("quote"), "how": how,
            "operations": sorted({s["op"] for s in tagged if s.get("op")}),
            "steps": _runs(numbers), "step_numbers": numbers,
            "script_lines": [f"{a}-{b}" if a != b else f"{a}" for a, b in _line_span(ranges, numbers)],
        })
    ids = {r["id"] for r in protocol.get("requirements") or []}
    untraced = [{"step": s.get("step"), "action": s.get("action"), "labware": s.get("labware"),
                 "description": s.get("description")}
                for s in steps if s.get("action") in LIQUID and not (set(_tags(s)) & ids)]
    return {
        "requirements": rows,
        "unrealized": [r["id"] for r in rows if r["how"] == "not carried out"],
        "untraced_steps": untraced if ids else [],
        "operations": [{"id": o.get("id"), "op": o.get("op"), "ir_steps": o.get("ir_steps"), "sop": o.get("sop")}
                       for o in ops.values()],
        "script": "line numbers of the standalone script (healed/<stem>_plr.py)",
        "checked": bool(ids),
    }


def trace_step(protocol: Dict[str, Any], deck_config: Dict[str, Any], step: int) -> Dict[str, Any]:
    """One IR step: the requirement (with its SOP quote) and operation behind it, and the script lines it became."""
    s = next((x for x in protocol.get("steps", []) if x.get("step") == step), None)
    if s is None:
        raise ValueError(f"step {step} is not in the protocol")
    lines, ranges = script_lines(protocol, deck_config)
    reqs = {r["id"]: r for r in protocol.get("requirements") or []}
    a, b = ranges.get(step, (0, -1))
    op = next((o for o in protocol.get("operations") or [] if o.get("id") == s.get("op")), None)
    return {
        "step": s,
        "requirements": [{"id": t, "quote": reqs[t].get("quote"), "what": reqs[t].get("what")}
                         for t in _tags(s) if t in reqs],
        "operation": op,
        "script_lines": f"{a}-{b}",
        "script": "\n".join(lines[a - 1:b]),
    }


def trace_requirement(protocol: Dict[str, Any], deck_config: Dict[str, Any], rid: str) -> Dict[str, Any]:
    """One requirement: its quote, the steps and operations that carry it out, and the script for those steps."""
    t = trace(protocol, deck_config)
    row = next((r for r in t["requirements"] if r["id"] == rid), None)
    if row is None:
        raise ValueError(f"{rid} is not a requirement of this protocol "
                         f"({', '.join(r['id'] for r in t['requirements']) or 'it has none'})")
    lines, ranges = script_lines(protocol, deck_config)
    code = []
    for a, b in _line_span(ranges, row["step_numbers"]):
        code.append(f"# lines {a}-{b}\n" + "\n".join(lines[a - 1:b]))
    return {**row, "script": "\n\n".join(code)}


def markdown(t: Dict[str, Any]) -> str:
    """The trace as a table to review: one row per SOP requirement."""
    if not t["checked"]:
        return "This protocol has no SOP requirements, so there is nothing to trace it to."
    out = ["| Req | SOP says | How | Operations | IR steps | Script lines |", "|---|---|---|---|---|---|"]
    for r in t["requirements"]:
        quote = " ".join(str(r.get("quote") or "").split()).replace("|", "\\|")
        out.append(f"| {r['id']} | {quote} | {r['how']} | {', '.join(r['operations']) or '-'} | {r['steps'] or '-'} "
                   f"| {', '.join(r['script_lines']) or '-'} |")
    if t["unrealized"]:
        out += ["", f"Not carried out: {', '.join(t['unrealized'])}."]
    if t["untraced_steps"]:
        out += ["", "Steps that move liquid with no SOP requirement behind them:"]
        out += [f"- step {s['step']}: {s['description'] or s['action']}" for s in t["untraced_steps"][:20]]
    return "\n".join(out)
