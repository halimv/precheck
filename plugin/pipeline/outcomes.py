"""Outcome check: does the protocol, run, leave on the deck what the experiment needs?

The simulator answers "can the robot do these steps"; the SOP comparison (pipeline/fidelity.py) answers "does each
SOP addition put the SOP's volume into each sample". Neither answers "what is in the wells at the end": a plan can pass both
and make 1:11 where the SOP meant 1:10, carry a reagent over on a reused tip, or leave a column at the wrong volume
after a transfer out.

This module follows every microliter through the plan (design_review.trace_mixtures: each well's contents, reagent
by reagent) and holds the result to expectations. An expectation is a fact about the deck at a point in the run:

    {"id": "E1", "kind": "fraction", "where": "dilution_plate:A3:H3", "reagent": "culture", "value": 0.001,
     "at": {"after_step": 40}, "why": "column 3 is 1:1000"}

kinds:
- "volume":   each place holds `volume_ul`.
- "added":    each place gained `volume_ul` between `since` and `at` (of `reagent`, when given).
- "fraction": `reagent` is `value` of each place's contents (a dilution, a mix ratio).
- "absent":   `reagent` is not in the place (no carryover).
`where` is a container ID, plate wells as "plate:A1", "plate:A1:H1" or "plate:col3", or a list of those.
`at` and `since` are {"after_step": n}, {"before_step": n} or "end" (the default `at`); `reagent` is a reagent's
name or the ID of the labware it is loaded in (looked up in the IR's "reagents").

Expectations come from three places: the IR's own "expectations" (written by the operation library,
pipeline/operations.py, or by hand), ones derived from the SOP's additions (each tagged addition delivers the SOP's
volume of that reagent to every well it targets), and ones passed in.

With `physical=True` the plan is also run step by step on the simulated STAR (pipeline/step_sim.py), and PyLabRobot's
final well volumes are compared with the trace: a difference means the trace and the simulator disagree (a tip that
drew air, say), and is reported.
"""

from typing import Any, Dict, List, Optional, Tuple

from pipeline.deck import loaded_wells
from pipeline.design_review import trace_mixtures

ROWS = "ABCDEFGH"
KINDS = ("volume", "added", "fraction", "absent")
ABS_TOL_UL = 0.05
REL_TOL = 0.005  # volumes: 0.5 %
FRACTION_TOL = 0.01  # fractions: 1 % of the expected value
MISMATCH_UL = 0.5


class ExpectationError(ValueError):
    pass


def _places(where: Any, kinds: Dict[str, str]) -> List[Any]:
    if isinstance(where, list):
        return [p for w in where for p in _places(w, kinds)]
    if not isinstance(where, str):
        raise ExpectationError(f"'where' must be a container ID or plate wells, got {where!r}")
    wells = loaded_wells(where)
    if wells is not None:
        lid, spots = wells
        if kinds.get(lid) != "plate":
            raise ExpectationError(f"'{where}' names wells of '{lid}', which is not a plate on the deck")
        return [(lid, col, row) for col, row in spots]
    if kinds.get(where) == "plate":
        raise ExpectationError(f"'{where}' is a plate: name its wells (\"{where}:col1\", \"{where}:A1:H1\")")
    if kinds.get(where) != "container":
        raise ExpectationError(f"'{where}' is not a container or plate on the deck")
    return [where]


def _place_name(p: Any) -> str:
    return p if isinstance(p, str) else f"{p[0]}:{ROWS[p[2]]}{p[1]}"


def _index(protocol: Dict[str, Any], point: Any, default_end: bool = True) -> int:
    """How many steps have run at `point`: {"after_step": n} -> through step n, {"before_step": n} -> up to it."""
    steps = protocol.get("steps", [])
    if point in (None, "end"):
        return len(steps) if default_end else 0
    if point == "start":
        return 0
    numbers = [s.get("step", i + 1) for i, s in enumerate(steps)]
    if isinstance(point, dict):
        for key, offset in (("after_step", 1), ("before_step", 0)):
            if key in point:
                n = point[key]
                if n is None:
                    return 0
                if n not in numbers:
                    raise ExpectationError(f"{key} {n} is not a step of the protocol")
                return numbers.index(n) + offset
    raise ExpectationError(f"a point in the run is \"end\", {{\"after_step\": n}} or {{\"before_step\": n}}, got {point!r}")


def _reagent(protocol: Dict[str, Any], name: Optional[str]) -> Optional[str]:
    if name is None:
        return None
    return (protocol.get("reagents") or {}).get(name, name)


def _close(actual: float, expected: float, rel: float = REL_TOL) -> bool:
    return abs(actual - expected) <= max(ABS_TOL_UL, rel * abs(expected))


def _fmt(x: float) -> float:
    return round(x, 4) if abs(x) >= 1e-3 else float(f"{x:.4g}")


def evaluate(protocol: Dict[str, Any], kinds: Dict[str, str], e: Dict[str, Any],
             cache: Optional[Dict[int, Dict[Any, Dict[str, float]]]] = None) -> Dict[str, Any]:
    """One expectation against the traced liquid. Returns {"id", "kind", "status": "pass"|"fail"|"error", ...}."""
    cache = {} if cache is None else cache

    def state(n: int) -> Dict[Any, Dict[str, float]]:
        if n not in cache:
            cache[n], _ = trace_mixtures({**protocol, "steps": protocol.get("steps", [])[:n]}, kinds)
        return cache[n]

    out = {k: e[k] for k in ("id", "kind", "where", "reagent", "why", "sop", "op") if e.get(k) is not None}
    try:
        kind = e.get("kind")
        if kind not in KINDS:
            raise ExpectationError(f"kind must be one of {', '.join(KINDS)}, got {kind!r}")
        places = _places(e.get("where"), kinds)
        at = state(_index(protocol, e.get("at", "end")))
        reagent = _reagent(protocol, e.get("reagent"))
        if kind in ("fraction", "absent") and not reagent:
            raise ExpectationError(f"a {kind} expectation names a 'reagent'")
        wrong, actual = [], []
        for p in places:
            mix = at.get(p, {})
            total = sum(mix.values())
            if kind == "volume":
                want, got = float(e["volume_ul"]), total
                ok = _close(got, want)
            elif kind == "added":
                before = state(_index(protocol, e.get("since", "start"), default_end=False)).get(p, {})
                got = (mix.get(reagent, 0.0) - before.get(reagent, 0.0)) if reagent else total - sum(before.values())
                want = float(e["volume_ul"])
                ok = _close(got, want)
            elif kind == "fraction":
                got = mix.get(reagent, 0.0) / total if total > 0 else 0.0
                want = float(e["value"])
                ok = abs(got - want) <= float(e.get("tol", FRACTION_TOL)) * abs(want)
            else:  # absent
                got, want = mix.get(reagent, 0.0), 0.0
                ok = got <= ABS_TOL_UL
            actual.append(got)
            if not ok:
                wrong.append({"where": _place_name(p), "actual": _fmt(got)})
        out["expected"] = want
        out["actual"] = _fmt(actual[0]) if actual and max(actual) - min(actual) < 1e-9 else \
            [_fmt(min(actual)), _fmt(max(actual))]
        out["places"] = len(places)
        out["status"] = "fail" if wrong else "pass"
        if wrong:
            out["wrong"] = wrong[:4]
            out["wrong_count"] = len(wrong)
    except (ExpectationError, KeyError, TypeError, ValueError) as err:
        out.update(status="error", error=str(err) if not isinstance(err, KeyError) else f"missing field {err}")
    return out


def derive_from_requirements(protocol: Dict[str, Any], kinds: Dict[str, str]) -> List[Dict[str, Any]]:
    """One expectation per SOP addition the robot carries out: every well its tagged dispenses reach gains the SOP's
    volume of the reagent it was dispensed from, between the first and last steps tagged with it."""
    from pipeline.fidelity import _realization, _tags

    reqs = {r["id"]: r for r in protocol.get("requirements") or [] if r.get("kind") == "addition"}
    steps = protocol.get("steps", [])
    by_req, liquid, _ = _realization(protocol, kinds)
    names = protocol.get("reagents") or {}
    out = []
    for rid, r in reqs.items():
        vol = r.get("volume_ul")
        idx = [i for i in by_req.get(rid, []) if steps[i].get("action") != "manual"]
        wells = liquid["added"].get(rid, {})
        sources = sorted(s for s in liquid["sources"].get(rid, set()) if kinds.get(s) == "container")
        if not isinstance(vol, (int, float)) or not idx or not wells or len(sources) != 1:
            continue  # all of something, by hand, or from several sources: the fidelity gate's rules cover it
        where = [f"{w[0]}:{ROWS[w[2]]}{w[1]}" if len(w) == 3 else w[0] for w in wells]
        src = sources[0]
        # Only a source loaded before the run and never filled on the deck holds just its reagent; one made on the
        # deck (a master mix) holds its ingredients, so only the volume added is checked.
        pure = src in (protocol.get("initial_volumes_ul") or {}) and not any(
            s.get("action") == "dispense" and s.get("labware") == src for s in steps)
        out.append({"id": f"{rid}.added", "sop": rid, "kind": "added", "where": where,
                    "reagent": names.get(src, src) if pure else None, "volume_ul": float(vol),
                    "since": {"before_step": steps[min(idx)].get("step", min(idx) + 1)},
                    "at": {"after_step": steps[max(idx)].get("step", max(idx) + 1)},
                    "why": f"{r.get('what')}: {vol:g} uL into each sample ({rid}, SOP: \"{r.get('quote', '')}\")"})
    return out


def _mismatches(final: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for name, w in list(final.get("wells", {}).items()) + list(final.get("containers", {}).items()):
        traced = sum((w.get("contents") or {}).values())
        if w.get("ul") is not None and abs(w["ul"] - traced) > MISMATCH_UL:
            out.append({"where": name, "simulator_ul": w["ul"], "traced_ul": round(traced, 3)})
    return out


def check_outcomes(protocol: Dict[str, Any], deck_config: Dict[str, Any],
                   expectations: Optional[List[Dict[str, Any]]] = None, physical: bool = True,
                   derive: bool = True) -> Dict[str, Any]:
    """Hold the plan's outcome to its expectations (the IR's, ones derived from its SOP additions, and `expectations`).
    Returns {"passed", "results", "errors" (one line per failure, ready to send back to a drafter), "counts",
    "physical" (when run)}."""
    kinds = {lid: spec["kind"] for lid, spec in deck_config["labware"].items()}
    exps = list(protocol.get("expectations") or []) + list(expectations or [])
    if derive:
        have = {e.get("id") for e in exps}
        exps += [e for e in derive_from_requirements(protocol, kinds) if e["id"] not in have]
    cache: Dict[int, Dict[Any, Dict[str, float]]] = {}
    results = [evaluate(protocol, kinds, e, cache) for e in exps]
    errors = []
    for r in results:
        if r["status"] == "fail":
            shown = ", ".join(f"{w['where']} {w['actual']:g}" for w in r["wrong"])
            more = f" (and {r['wrong_count'] - len(r['wrong'])} more)" if r["wrong_count"] > len(r["wrong"]) else ""
            errors.append(f"{r.get('id', '?')}: expected {r['kind']} {r['expected']:g}"
                          + (f" of {r['reagent']}" if r.get("reagent") else "") + f"; got {shown}{more}"
                          + (f". Why: {r['why']}" if r.get("why") else ""))
        elif r["status"] == "error":
            errors.append(f"{r.get('id', '?')}: the expectation cannot be checked: {r['error']}")
    out: Dict[str, Any] = {
        "results": results, "errors": errors,
        "counts": {s: sum(r["status"] == s for r in results) for s in ("pass", "fail", "error")},
    }
    passed = not errors
    if physical:
        from pipeline.step_sim import simulate
        sim = simulate(protocol, deck_config, include_steps=False)
        mism = _mismatches(sim["final_state"])
        out["physical"] = {"status": sim["status"], "violations": sim["violations"], "trace_vs_simulator": mism}
        passed = passed and sim["status"] == "PASSED"
    out["passed"] = passed
    return out
