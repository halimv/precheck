"""Automation practices: the advice an automation engineer gives a scientist, offered before drafting, followed by the
drafter, and checked on the drafted protocol.

Two layers, read together:

- the plugin's own, knowledge/practices.json: general practice for the Hamilton STAR(let) (it draws more than it
  dispenses, tips and carryover, mixing, small volumes, viscous and volatile liquids, ...);
- each person's own, ~/.config/precheck/practices.json (PRECHECK_PRACTICES names another file): private to them,
  outside the plugin and the repository, kept when the plugin updates. An entry there with the id of a plugin entry
  replaces it, and {"id": ..., "disabled": true} turns that one off for them.

The flow:

1. Before drafting, once the scientist's questions are answered, `relevant(text)` picks the few practices that matter
   most for this SOP and those answers (each practice's "cue", or "core" for any protocol that moves liquid), most
   important first. The scientist adopts some.
2. The drafter follows the adopted ones (`drafting_text`, pipeline.py --practices), and the person's own practices
   marked "draft": true; the IR keeps them in "practices_adopted".
3. On the drafted, simulated protocol, `assess` runs each practice's check (CHECKS) against the plan itself: for an
   adopted practice, whether the plan follows it, where it does not, and why; for the others, only the few the plan
   clearly does not follow become suggestions (`as_suggestions`, at most MAX_OTHER). A practice the steps cannot show
   (a liquid class, a check on site) is a setup note, listed only when the plan pipettes what it is about.

Matching after drafting looks only at the plan: its steps, the reagents it pipettes, its labware and its manual
instructions, never the SOP's other text, so a practice is about what the protocol does.
"""

import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from pipeline import paths

PLUGIN_FILE = paths.PLUGIN / "knowledge" / "practices.json"
CONDITIONS = ("action", "volume_below_ul", "volume_above_ul", "matches", "operation", "multi_dispense", "device_step",
              "manual_step")
FIELDS = ("id", "title", "advice", "why", "applies_when", "check", "cue", "cue_volume_below_ul", "core", "rank",
          "request", "draft", "source", "disabled", "added")
MAX_OFFER = 4  # practices offered before drafting (one multiple-choice question)
MAX_OTHER = 3  # practices the scientist did not adopt, suggested after drafting because the plan does not follow them
DEAD_UL = 30.0  # what a source keeps at least, beyond 10% of what is drawn (config/precheck_policy.json's dead volume)


class PracticeError(ValueError):
    pass


def personal_file() -> Path:
    env = os.environ.get("PRECHECK_PRACTICES")
    return Path(env).expanduser() if env else paths.CONFIG_FILE.parent / "practices.json"


def _read(path: Path) -> List[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    except ValueError as e:
        raise PracticeError(f"{path} is not valid JSON: {e}")
    items = data.get("practices", []) if isinstance(data, dict) else data
    return [p for p in items if isinstance(p, dict) and p.get("id")]


def load() -> List[Dict[str, Any]]:
    """Every practice in force for this person: the plugin's, with theirs replacing, adding or turning off."""
    merged: Dict[str, Dict[str, Any]] = {}
    for p in _read(PLUGIN_FILE):
        merged[p["id"]] = {**p, "origin": "plugin"}
    for p in _read(personal_file()):
        if p.get("disabled"):
            merged.pop(p["id"], None)
        else:
            merged[p["id"]] = {**p, "origin": "yours"}
    return list(merged.values())


def _rank(p: Dict[str, Any]) -> Tuple[int, str]:
    return (int(p.get("rank") or 99), p["id"])


def _public(p: Dict[str, Any]) -> Dict[str, Any]:
    return {k: p[k] for k in ("id", "title", "advice", "why", "check", "request", "draft", "source", "origin") if k in p}


# --- before drafting: what to offer -----------------------------------------------------------------------------------

_VOLUME = re.compile(r"(\d+(?:[.,]\d+)?)\s*(nl|µl|ul|μl)\b", re.I)


def relevant(text: str, limit: int = MAX_OFFER) -> Dict[str, Any]:
    """The practices to offer for an SOP and the scientist's answers (`text`), before drafting: those the plan can
    follow (a check or a change to request), whose cue the text hits or that are core, most important first, one per
    check. Also the person's own practices the drafter always follows."""
    small = [float(v.replace(",", ".")) * (0.001 if unit.lower() == "nl" else 1.0) for v, unit in _VOLUME.findall(text)]
    scored = []
    for p in load():
        if p.get("draft") or not (p.get("check") or p.get("request")):
            continue
        hits = len(re.findall(p["cue"], text, re.I)) if p.get("cue") else 0
        if p.get("cue_volume_below_ul") and any(0 < v < p["cue_volume_below_ul"] for v in small):
            hits += 1
        if hits or p.get("core"):
            scored.append((p, hits))
    scored.sort(key=lambda x: (_rank(x[0]), -x[1]))
    offer, checks = [], set()
    for p, hits in scored:
        if p.get("check") and p["check"] in checks:
            continue  # one practice per check: the more specific one comes first by rank
        checks.add(p.get("check"))
        offer.append({**_public(p), "why_offered": "for any protocol that moves liquid" if not hits else
                      "the protocol mentions what it is about"})
    return {"offer": offer[:limit], "more": [o["id"] for o in offer[limit:]],
            "always": [_public(p) for p in load() if p.get("draft")]}


def adopt(ids: List[str]) -> List[Dict[str, Any]]:
    """The practices the scientist adopted, as the IR keeps them ("practices_adopted")."""
    known = {p["id"]: p for p in load()}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise PracticeError(f"no practice {', '.join(unknown)} (see `precheck tool practices`)")
    return [{k: known[i][k] for k in ("id", "title", "advice", "check", "request") if k in known[i]} for i in ids]


def drafting_text(adopted: Optional[List[Dict[str, Any]]] = None) -> str:
    """For the drafter: the practices the scientist adopted, and the person's own marked "draft": true."""
    chosen = list(adopted or [])
    have = {p["id"] for p in chosen}
    chosen += [p for p in load() if p.get("draft") and p["id"] not in have]
    if not chosen:
        return ""
    return ("\n\n# Automation practices to follow\nThe scientist chose these. Follow each unless the protocol's text says "
            "otherwise; when one cannot be followed, say why in \"assumptions\".\n"
            + "\n".join(f"- {p['title']}: {p.get('advice', '')}" + (f" ({p['request']})" if p.get("request") else "")
                        for p in chosen) + "\n")


# --- after drafting: the plan, as the checks see it -------------------------------------------------------------------

def _kinds(protocol: Dict[str, Any], deck_config: Optional[Dict[str, Any]]) -> Dict[str, str]:
    if deck_config:
        return {lid: spec["kind"] for lid, spec in deck_config["labware"].items()}
    out = {}
    for lid, need in (protocol.get("labware") or {}).items():
        k = need.get("kind")
        out[lid] = "plate" if k == "plate" else "tip_rack" if k == "tip_rack" else "trash" if k == "trash" else "container"
    return out


def _used(protocol: Dict[str, Any]) -> set:
    return {s.get("labware") for s in protocol.get("steps", []) if s.get("action") in ("aspirate", "dispense")}


def _plan_text(protocol: Dict[str, Any]) -> str:
    """What the plan itself handles: the reagents in the labware its liquid steps use, its labware, and its manual
    instructions; not the SOP's other text."""
    used = _used(protocol)
    names = protocol.get("reagents") or {}
    parts = [str(protocol.get("protocol_name") or "")]
    parts += [f"{k} {v}" for k, v in names.items() if k.split(":")[0] in used]
    parts += sorted(x for x in used if x)
    parts += [str(s.get("instruction") or "") for s in protocol.get("steps", []) if s.get("action") == "manual"]
    return "\n".join(parts)


def _multi_dispense_steps(steps: List[Dict[str, Any]]) -> List[Tuple[int, List[int]]]:
    """(index of an aspirate, indexes of the 2+ dispenses it feeds before the next aspirate or tip change)."""
    out, i = [], 0
    while i < len(steps):
        if steps[i].get("action") == "aspirate":
            j, feeds = i + 1, []
            while j < len(steps) and steps[j].get("action") not in ("aspirate", "tips_off", "tips_on"):
                if steps[j].get("action") == "dispense":
                    feeds.append(j)
                j += 1
            if len(feeds) >= 2:
                out.append((i, feeds))
            i = j
        else:
            i += 1
    return out


def _check_scope(cond: Dict[str, Any], protocol: Dict[str, Any], text: str) -> bool:
    steps = protocol.get("steps", [])
    for key, want in cond.items():
        if key == "action":
            wanted = [want] if isinstance(want, str) else list(want)
            ok = any(s.get("action") in wanted for s in steps)
        elif key in ("volume_below_ul", "volume_above_ul"):
            vols = [s["volume_ul"] for s in steps if s.get("action") in ("aspirate", "dispense")
                    and isinstance(s.get("volume_ul"), (int, float)) and s["volume_ul"] > 0]
            ok = any(v < want for v in vols) if key == "volume_below_ul" else any(v > want for v in vols)
        elif key == "matches":
            ok = bool(re.search(want, text, re.I))
        elif key == "operation":
            ok = any(o.get("op") == want for o in protocol.get("operations") or [])
        elif key == "multi_dispense":
            ok = bool(_multi_dispense_steps(steps)) == bool(want)
        elif key in ("device_step", "manual_step"):
            actions = ("incubate", "shake") if key == "device_step" else ("manual",)
            ok = any(s.get("action") in actions for s in steps) == bool(want)
        else:
            raise PracticeError(f"unknown condition {key!r} (conditions: {', '.join(CONDITIONS)})")
        if not ok:
            return False
    return True


def in_scope(p: Dict[str, Any], protocol: Dict[str, Any], text: Optional[str] = None) -> bool:
    when = p.get("applies_when")
    if not when:
        return bool(p.get("check"))  # a check decides for itself whether there is anything to look at
    text = _plan_text(protocol) if text is None else text
    return any(_check_scope(c, protocol, text) for c in (when if isinstance(when, list) else [when]))


# A check returns None when the plan has nothing it is about, else {"followed": bool, "evidence": [...], "steps": [...]}
Check = Callable[[Dict[str, Any], Dict[str, str]], Optional[Dict[str, Any]]]


def _verdict(problems: List[Tuple[Any, str]], looked_at: int) -> Optional[Dict[str, Any]]:
    if not looked_at:
        return None
    steps = sorted({s for s, _ in problems if s is not None}, key=lambda x: (str(type(x)), x))
    evidence = []
    for _, e in problems:
        if e not in evidence:
            evidence.append(e)
    return {"followed": not problems, "evidence": evidence[:6] + ([f"and {len(evidence) - 6} more"] if len(evidence) > 6 else []),
            "steps": steps}


def _spot(kinds: Dict[str, str], labware: str, column: Any, ch: int) -> Any:
    return (labware, column, ch) if kinds.get(labware) == "plate" else labware


def _name(spot: Any) -> str:
    if isinstance(spot, tuple):
        return f"{spot[0]} col {spot[1]} row {'ABCDEFGH'[spot[2]] if isinstance(spot[2], int) and spot[2] < 8 else spot[2]}"
    return str(spot)


def _loaded_spots(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Dict[Any, str]:
    """Every spot loaded before the run, with the key its load is under."""
    from pipeline.deck import loaded_wells
    out = {}
    for key in protocol.get("initial_volumes_ul") or {}:
        wells = loaded_wells(key)
        if wells is None:
            out[key] = key
        else:
            lid, spots = wells
            for col, row in spots:
                out[(lid, col, row)] = key
    return out


_MIXES = re.compile(r"\bmix|vortex|invert|shak|resuspend|pipett\w* up and down|flick", re.I)


def _walk(protocol: Dict[str, Any], kinds: Dict[str, str]):
    """Yield (index, step, kind, channels) for every step that matters to the checks. kind is "mix" for an aspirate
    and the dispense that puts it back in the same place (pipette mixing), "aspirate", "dispense", "tips", "empty",
    or "mixed" for a manual or device step that mixes a whole labware (a vortex, a shake)."""
    steps = protocol.get("steps", [])
    i = 0
    while i < len(steps):
        s = steps[i]
        a = s.get("action")
        if a == "aspirate" and i + 1 < len(steps):
            n = steps[i + 1]
            if (n.get("action") == "dispense" and all(n.get(k) == s.get(k) for k in ("labware", "column", "channels"))
                    and n.get("volume_ul") == s.get("volume_ul")):
                yield i, s, "mix", s.get("channels", [0])
                i += 2
                continue
        if a in ("aspirate", "dispense"):
            yield i, s, a, s.get("channels", [0])
        elif a in ("tips_on", "tips_off"):
            yield i, s, "tips", s.get("channels", [0])
        elif a == "empty":
            yield i, s, "empty", s.get("channels", [0])
        elif a == "shake" or (a == "incubate" and s.get("speed_rpm")) or (a == "manual" and _MIXES.search(str(s.get("instruction") or ""))):
            yield i, s, "mixed", []
        i += 1


def _origins_at_start(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Dict[Any, set]:
    """What each spot holds before the run, as origins: a container's load is one liquid; each pre-filled well is its
    own (eight sample wells are eight samples)."""
    out = {}
    for spot, key in _loaded_spots(protocol, kinds).items():
        out[spot] = {key if not isinstance(spot, tuple) else (key, spot)}
    return out


def _identity(origins: set, spot: Any) -> Any:
    """A liquid made of one origin is that origin (saline, wherever it was put); a mixture is its own liquid."""
    return next(iter(origins)) if len(origins) == 1 else ("mixture", spot)


def _source_margin(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Optional[Dict[str, Any]]:
    from pipeline.design_review import trace_mixtures
    from pipeline.deck import loaded_wells
    _, drawn = trace_mixtures(protocol, kinds)
    problems, looked = [], 0
    for key, per in (protocol.get("initial_volumes_ul") or {}).items():
        wells = loaded_wells(key)
        lid, n = (wells[0], len(wells[1])) if wells else (key, 1)
        took = drawn.get(lid, 0.0)
        if took <= 0:
            continue
        looked += 1
        loaded = float(per) * n
        need = max(0.1 * took, DEAD_UL * n)
        if loaded - took < need - 1e-6:
            steps = [s.get("step") for s in protocol.get("steps", []) if s.get("action") == "aspirate" and s.get("labware") == lid]
            problems.append((steps[-1] if steps else None,
                             f"'{key}': loaded {loaded:g} uL, the plan draws {took:g} uL, {loaded - took:g} uL left; keep "
                             f"at least {need:g} uL (10% of what is drawn, and {DEAD_UL:g} uL per well or container)"))
    return _verdict(problems, looked)


def _tip_reuse(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """A tip draws from a source while it carries a different liquid: one it drew before, or one it was in when it
    dispensed. Saline put into an empty tube is still saline, so going back to the saline trough with that tip is fine;
    a dilution stage is its own mixture, so drawing from the next stage with the tip that drew from the last is not."""
    origins = _origins_at_start(protocol, kinds)
    carries: Dict[int, Dict[Any, str]] = {}  # channel -> {identity of a liquid this tip has been in: "drew" or "dispensed"}
    carried: Dict[int, set] = {}  # channel -> origins it holds, to follow into the wells it dispenses into
    problems, looked = [], 0
    for i, s, kind, chans in _walk(protocol, kinds):
        for ch in chans:
            if kind == "tips":
                carries.pop(ch, None)
                carried.pop(ch, None)
                continue
            if kind not in ("aspirate", "dispense"):
                continue
            spot = _spot(kinds, s.get("labware"), s.get("column"), ch)
            here = origins.get(spot, set())
            if kind == "aspirate":
                looked += 1
                me = _identity(here, spot) if here else None
                other = {k: how for k, how in carries.get(ch, {}).items() if k != me}
                if other:
                    k, how = next(iter(other.items()))
                    problems.append((s.get("step"), f"step {s.get('step')}: draws from {_name(spot)} with the tip that "
                                     + (f"drew from {_label(k)}" if how == "drew" else
                                        f"dispensed into {_label(k)}, which already held liquid (unless it dispensed "
                                        "from above without touching it)")))
                carries.setdefault(ch, {}).setdefault(me, "drew")
                carried.setdefault(ch, set()).update(here)
            else:
                if here and _identity(here, spot) not in carries.get(ch, {}):
                    carries.setdefault(ch, {})[_identity(here, spot)] = "dispensed"  # in a well with another liquid
                origins[spot] = here | carried.get(ch, set())
    return _verdict(problems, looked)


def _label(identity: Any) -> str:
    if isinstance(identity, tuple) and identity and identity[0] == "mixture":
        return _name(identity[1])
    if isinstance(identity, tuple):
        return _name(identity[1])
    return str(identity)


def _mix_before_transfer(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """A well that received liquid while it held some is drawn from without being mixed in between."""
    holding = set(_loaded_spots(protocol, kinds))
    unmixed: Dict[Any, Any] = {}  # spot -> the step that added to it
    problems, looked = [], 0
    for i, s, kind, chans in _walk(protocol, kinds):
        if kind == "mixed":  # vortexed or shaken: every spot of that labware
            for spot in [x for x in unmixed if (x[0] if isinstance(x, tuple) else x) == s.get("labware")]:
                unmixed.pop(spot)
            continue
        for ch in chans:
            if kind == "tips":
                continue
            if kind == "empty":
                spot = _spot(kinds, s.get("labware"), s.get("column"), ch)
                holding.discard(spot)
                unmixed.pop(spot, None)
                continue
            spot = _spot(kinds, s.get("labware"), s.get("column"), ch)
            if kind == "mix":
                unmixed.pop(spot, None)
            elif kind == "dispense":
                if spot in holding:
                    unmixed[spot] = s.get("step")
                holding.add(spot)
            elif kind == "aspirate" and spot in unmixed:
                looked += 1
                problems.append((s.get("step"), f"step {s.get('step')}: draws from {_name(spot)}, which was added to at "
                                                f"step {unmixed[spot]} and not mixed since"))
                unmixed.pop(spot)
            elif kind == "aspirate":
                looked += any(d.get("action") == "dispense" for d in protocol.get("steps", [])[:i]
                              if d.get("labware") == s.get("labware"))
    return _verdict(problems, looked)


def _tip_volumes(protocol: Dict[str, Any]) -> Dict[int, float]:
    """Index of each step -> the volume of the tips on channel 0 then (from the tip rack's declared size)."""
    racks = protocol.get("labware") or {}
    out, now = {}, None
    for i, s in enumerate(protocol.get("steps", [])):
        if s.get("action") == "tips_on":
            now = (racks.get(s.get("labware")) or {}).get("tip_volume_ul")
        elif s.get("action") == "tips_off":
            now = None
        out[i] = now
    return out


def _small_volume_tips(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Optional[Dict[str, Any]]:
    sizes = _tip_volumes(protocol)
    problems, looked = [], 0
    for i, s in enumerate(protocol.get("steps", [])):
        v = s.get("volume_ul")
        if s.get("action") in ("aspirate", "dispense") and isinstance(v, (int, float)) and 0 < v < 5:
            looked += 1
            tip = sizes.get(i)
            if isinstance(tip, (int, float)) and tip > 50:
                problems.append((s.get("step"), f"step {s.get('step')}: {v:g} uL with {tip:g} uL tips; use 10 or 50 uL tips"))
    return _verdict(problems, looked)


def _filter_tips(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Optional[Dict[str, Any]]:
    racks = protocol.get("labware") or {}
    used = [s for s in protocol.get("steps", []) if s.get("action") == "tips_on"]
    if not used:
        return None
    plain = sorted({s.get("labware") for s in used if (racks.get(s.get("labware")) or {}).get("filter") is False})
    unknown = [s for s in used if (racks.get(s.get("labware")) or {}).get("filter") is None]
    if not plain and unknown:
        return None  # the plan does not say which tips filter: nothing to tell
    steps = [s.get("step") for s in used if s.get("labware") in plain]
    return _verdict([(steps[0] if steps else None, f"'{r}' is a rack without filters") for r in plain], len(used))


def _multi_dispense_samples(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """One aspirate feeding several dispenses is fine from a reagent container; not from a sample well."""
    steps = protocol.get("steps", [])
    found = _multi_dispense_steps(steps)
    if not found:
        return None
    problems = [(steps[i].get("step"), f"step {steps[i].get('step')}: one aspirate from {steps[i].get('labware')} feeds "
                                       f"{len(feeds)} dispenses") for i, feeds in found
                if kinds.get(steps[i].get("labware")) == "plate"]
    return _verdict(problems, len(found))


def _suspension_mixed(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """Each draw from a cell or bead suspension comes right after mixing it."""
    names = protocol.get("reagents") or {}
    settles = {k.split(":")[0] for k, v in names.items() if re.search(r"\bcells?\b|culture|bead|suspension", f"{k} {v}", re.I)}
    if not settles:
        return None
    last_mixed = None
    problems, looked = [], 0
    for i, s, kind, chans in _walk(protocol, kinds):
        if kind in ("mix", "mixed"):
            last_mixed = s.get("labware")
        elif kind == "aspirate":
            if s.get("labware") in settles:
                looked += 1
                if last_mixed != s.get("labware"):
                    problems.append((s.get("step"), f"step {s.get('step')}: draws from {s.get('labware')} without mixing "
                                                    "it just before"))
            last_mixed = None
        elif kind == "dispense":
            last_mixed = None
    return _verdict(problems, looked)


def _manual_grouping(protocol: Dict[str, Any], kinds: Dict[str, str]) -> Optional[Dict[str, Any]]:
    steps = protocol.get("steps", [])
    manual = [i for i, s in enumerate(steps) if s.get("action") == "manual"]
    if not manual:
        return None
    pauses, prev = [], None
    for i in manual:
        if prev is None or any(steps[j].get("action") in ("aspirate", "dispense") for j in range(prev + 1, i)):
            pauses.append(steps[i].get("step"))
        prev = i
    if len(pauses) < 3:
        return _verdict([], 1)
    return _verdict([(n, f"the robot stops for the operator {len(pauses)} times (steps {', '.join(str(p) for p in pauses)})")
                     for n in pauses], 1)


CHECKS: Dict[str, Check] = {
    "source_margin": _source_margin,
    "tip_reuse": _tip_reuse,
    "mix_before_transfer": _mix_before_transfer,
    "small_volume_tips": _small_volume_tips,
    "filter_tips": _filter_tips,
    "multi_dispense_samples": _multi_dispense_samples,
    "suspension_mixed": _suspension_mixed,
    "manual_grouping": _manual_grouping,
}


def assess(protocol: Dict[str, Any], deck_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The drafted protocol against the practices: {"adopted": [each practice the scientist chose: followed, not
    followed (with evidence and steps) or not checkable], "suggested": [at most MAX_OTHER others the plan does not
    follow], "setup_notes": [practices about what the plan pipettes that the steps cannot show], "also_followed":
    [ids of other practices it follows]}."""
    kinds = _kinds(protocol, deck_config)
    text = _plan_text(protocol)
    adopted_ids = [a["id"] for a in protocol.get("practices_adopted") or []]
    everything = {p["id"]: p for p in load()}
    results: Dict[str, Optional[Dict[str, Any]]] = {}
    cache: Dict[str, Optional[Dict[str, Any]]] = {}

    def run(p: Dict[str, Any], chosen: bool = False) -> Optional[Dict[str, Any]]:
        if p.get("check") not in CHECKS:
            return None
        if not chosen and not in_scope(p, protocol, text):  # one the scientist chose is checked whenever it can be
            return None
        if p["check"] not in cache:
            cache[p["check"]] = CHECKS[p["check"]](protocol, kinds)
        return cache[p["check"]]

    adopted = []
    for pid in adopted_ids:
        p = everything.get(pid) or next(a for a in protocol["practices_adopted"] if a["id"] == pid)
        r = run(p, chosen=True) if p.get("check") else None
        status = ("not checkable" if not p.get("check") else "nothing to check" if r is None
                  else "followed" if r["followed"] else "not followed")
        adopted.append({"id": pid, "title": p.get("title"), "status": status, "request": p.get("request"),
                        **({"evidence": r["evidence"], "steps": r["steps"]} if r and not r["followed"] else {})})

    others = [p for p in everything.values() if p["id"] not in adopted_ids]
    seen_checks = {everything.get(i, {}).get("check") for i in adopted_ids}
    suggested, followed, notes = [], [], []
    for p in sorted(others, key=_rank):
        if p.get("check"):
            r = run(p)
            if r is None:
                continue
            if r["followed"]:
                followed.append(p["id"])
            elif p["check"] not in seen_checks:
                seen_checks.add(p["check"])
                suggested.append({**_public(p), "evidence": r["evidence"], "steps": r["steps"]})
        elif p.get("applies_when") and in_scope(p, protocol, text):
            notes.append({"id": p["id"], "title": p["title"], "advice": p.get("advice"), "origin": p["origin"]})
    return {"adopted": adopted, "suggested": suggested[:MAX_OTHER], "more_not_followed": [s["id"] for s in suggested[MAX_OTHER:]],
            "setup_notes": notes, "also_followed": followed}


def as_suggestions(protocol: Dict[str, Any], deck_config: Optional[Dict[str, Any]] = None,
                   assessed: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Report suggestions ({"id", "title", "detail", "steps", "request"} like the design's own), "kind": "practice":
    first each adopted practice the plan does not follow, then the few others it does not."""
    a = assessed or assess(protocol, deck_config)
    out = []
    for x in a["adopted"]:
        if x["status"] == "not followed":
            out.append({"id": f"practice:{x['id']}", "kind": "practice", "origin": "adopted", "title": x["title"],
                        "detail": "You chose this practice, and the plan does not follow it: " + "; ".join(x["evidence"]),
                        "steps": x["steps"], "request": x.get("request")})
    for p in a["suggested"]:
        out.append({"id": f"practice:{p['id']}", "kind": "practice", "origin": p["origin"], "title": p["title"],
                    "detail": f"{p.get('advice', '')} Here: {'; '.join(p['evidence'])}."
                              + (f" Why: {p['why']}" if p.get("why") else ""),
                    "steps": p["steps"], "request": p.get("request")})
    return out


def search(query: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every practice (general ones too), or those whose words match `query` (any of its words)."""
    items = sorted(load(), key=_rank)
    if query:
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
        items = [p for p in items if any(w in " ".join(str(p.get(k, "")) for k in
                                                        ("id", "title", "advice", "why", "applies_when", "cue")).lower()
                                         for w in words)]
    return [_public(p) for p in items]


def general() -> List[Dict[str, Any]]:
    """Advice for the hand-off: practices with neither conditions nor a check (a water run first, measuring volumes)."""
    return [_public(p) for p in sorted(load(), key=_rank) if not p.get("applies_when") and not p.get("check")]


# --- the person's own -------------------------------------------------------------------------------------------------

def _validate(entry: Dict[str, Any]) -> None:
    if not re.fullmatch(r"[a-z0-9_]+", str(entry.get("id") or "")):
        raise PracticeError("a practice needs an id of lowercase letters, digits and _")
    if entry.get("disabled"):
        return
    for key in ("title", "advice"):
        if not str(entry.get(key) or "").strip():
            raise PracticeError(f"a practice needs its {key}")
    if entry.get("check") and entry["check"] not in CHECKS:
        raise PracticeError(f"no check {entry['check']!r}; checks: {', '.join(CHECKS)}")
    for key in ("cue",):
        if entry.get(key):
            try:
                re.compile(entry[key])
            except re.error as e:
                raise PracticeError(f"{key} is not a valid regular expression: {e}")
    when = entry.get("applies_when")
    if when:
        for cond in when if isinstance(when, list) else [when]:
            if not isinstance(cond, dict):
                raise PracticeError("applies_when is a condition object or a list of them")
            unknown = set(cond) - set(CONDITIONS)
            if unknown:
                raise PracticeError(f"unknown condition(s) {sorted(unknown)}; conditions: {', '.join(CONDITIONS)}")
            if "matches" in cond:
                try:
                    re.compile(cond["matches"])
                except re.error as e:
                    raise PracticeError(f"matches is not a valid regular expression: {e}")


def _write_personal(items: List[Dict[str, Any]]) -> Path:
    path = personal_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"about": "Your own automation practices for precheck (private to you). An entry with "
                                         "the id of one of the plugin's replaces it; {\"id\": ..., \"disabled\": true} "
                                         "turns it off.", "practices": items}, indent=2))
    return path


def add(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Add or replace one of the person's own practices. Returns {"saved": path, "practice": entry, "replaces": ...}."""
    import datetime
    entry = {k: v for k, v in entry.items() if k in FIELDS and v not in (None, "")}
    entry.setdefault("added", datetime.date.today().isoformat())
    _validate(entry)
    mine = _read(personal_file())
    replaced = next((p for p in mine if p["id"] == entry["id"]), None)
    plugin_has = any(p["id"] == entry["id"] for p in _read(PLUGIN_FILE))
    mine = [p for p in mine if p["id"] != entry["id"]] + [entry]
    path = _write_personal(mine)
    return {"saved": str(path), "practice": entry,
            "replaces": "your earlier entry" if replaced else "the plugin's entry" if plugin_has else None}


def remove(practice_id: str) -> Dict[str, Any]:
    """Remove one of the person's own practices (a plugin practice is turned off with add(id, disabled=true))."""
    mine = _read(personal_file())
    if not any(p["id"] == practice_id for p in mine):
        raise PracticeError(f"{practice_id!r} is not one of your practices"
                            + (" (it is the plugin's: turn it off with disabled: true)"
                               if any(p["id"] == practice_id for p in _read(PLUGIN_FILE)) else ""))
    return {"saved": str(_write_personal([p for p in mine if p["id"] != practice_id])), "removed": practice_id}
