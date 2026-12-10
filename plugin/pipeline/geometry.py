"""Labware geometry, asked before drafting, and every step checked against it before simulation.

The simulator finds a geometry problem only when a step runs into it, one per round: eight channels into a 17 mm tube,
600 uL loaded for 800 uL of aspirates, a trough that ends as a film too thin to draw from. Each is a fact about the
labware and the plan's numbers, and can be known before anything runs.

- `labware_info` answers "what is this labware": capacity, size, how many channels fit side by side, the tips a rack
  holds, the usable range of a plate well (config/precheck_policy.json), and how deep a volume stands in it.
- `fits` answers one drafting question: will this volume, with these channels, go in this labware?
- `fit_check` walks the whole plan, following every microliter (design_review.trace_mixtures), and lists every
  problem it finds, each with the step, the numbers and a fix. Errors are what the simulator would refuse; warnings
  are what it would let through but a run on the robot may not (liquid too shallow, a well filled past policy).

Facts come from the deck's own resources: PyLabRobot's or VENUS's definitions, built by pipeline/deck.py.
"""

import math
from pathlib import Path
from typing import Any, Dict, List, Optional

import pylabrobot.resources as plr

from pipeline.deck import ROOT, build_deck, factory_of, loaded_wells
from pipeline.design_review import SHALLOW_MM, trace_mixtures
from pipeline.labware_limits import load_policy

ROWS = "ABCDEFGH"
DEFAULT_PITCH_MM = 9.0


def channel_pitch(deck_config: Optional[Dict[str, Any]], root: Path = ROOT) -> float:
    """The instrument's minimum channel spacing (its firmware's), else the Hamilton 1 mL channel's 9 mm."""
    if deck_config and deck_config.get("instrument"):
        from pipeline.instrument import load_instrument
        try:
            return float(load_instrument(deck_config["instrument"], root)["channels"]["min_pitch_mm"])
        except Exception:
            pass
    return DEFAULT_PITCH_MM


def _kind(r: Any) -> str:
    if isinstance(r, plr.TipRack):
        return "tip_rack"
    if isinstance(r, plr.Plate):
        return "plate"
    if isinstance(r, plr.Trash):
        return "trash"
    if isinstance(r, plr.Container):
        return "container"
    return type(r).__name__


def channels_fit(resource: Any, pitch: float) -> int:
    """How many channels go into a container at once: the positions VENUS defines for it, else its width / pitch."""
    ys = getattr(resource, "venus_access_y", None)
    if ys:
        return len(ys)
    return max(1, math.floor(resource.get_size_y() / pitch))


def depth_mm(container: Any, volume_ul: float) -> Optional[float]:
    """How deep `volume_ul` stands in a container or well, from its own volume equation; None if it has none."""
    try:
        return round(float(container.compute_height_from_volume(max(volume_ul, 0.0))), 2)
    except Exception:
        return None


def volume_at_depth(container: Any, mm: float) -> Optional[float]:
    try:
        return round(float(container.compute_volume_from_height(mm)), 1)
    except Exception:
        return None


def _size(r: Any) -> Dict[str, float]:
    return {"x": round(r.get_size_x(), 2), "y": round(r.get_size_y(), 2), "z": round(r.get_size_z(), 2)}


def _resource(name: str, deck_config: Optional[Dict[str, Any]]) -> tuple:
    """(resource, where it came from): labware on the deck by its ID, else a PyLabRobot (or AHC) type by name."""
    if deck_config and name in deck_config.get("labware", {}):
        spec = deck_config["labware"][name]
        if spec["kind"] == "trash":
            return None, "the deck's tip waste"
        _, res = build_deck(deck_config)
        source = f"VENUS {spec['venus']}" if spec.get("build") == "venus" else f"PyLabRobot {spec.get('factory')}"
        return res[name], f"on the deck as {spec.get('venus_type') or spec.get('factory')} ({source})"
    try:
        return factory_of(name)(name=name), f"PyLabRobot type {name} (not on this deck)"
    except Exception as e:
        found = _venus_resource(name)
        if found is not None:
            return found
        raise KeyError(f"'{name}' is neither labware on this deck, a PyLabRobot type, nor in the lab's VENUS labware "
                       f"library: {e}") from None


def _venus_resource(name: str) -> Optional[tuple]:
    """A labware name from the lab's VENUS library (Car24_Cup17x75, ML_STAR/Car24_Cup17x75.rck, any case), built from
    its definition file: a rack (.rck) as a plate whose wells are its positions, a carrier (.tml) as a carrier."""
    from pipeline import venus_labware
    try:
        index = venus_labware._index(str(ROOT))
    except OSError:
        return None
    key = name.replace("\\", "/").lower().removeprefix("labware/")
    hits = [rel for rel in index if rel == key] or [
        rel for rel in index if Path(rel).stem == Path(key).stem and Path(rel).suffix in (".rck", ".tml")
        and (not Path(key).suffix or Path(rel).suffix == Path(key).suffix)]
    if not hits:
        return None
    rel = sorted(hits, key=lambda r: (not r.startswith("ml_star/"), not r.endswith(".rck"), r))[0]
    path = index[rel]
    shown = str(path.relative_to(Path(ROOT) / venus_labware.LIBRARY))
    try:
        if path.suffix.lower() == ".tml":
            return venus_labware.make_carrier(path, name), f"VENUS {shown} (the lab's labware library, a carrier)"
        return venus_labware.make_plate(path, name, ROOT), (f"VENUS {shown} (the lab's labware library; a rack, "
                                                            "each well one of its positions)")
    except Exception:  # a definition this reader does not build: say it is not found rather than guess
        return None


def labware_info(name: str, deck_config: Optional[Dict[str, Any]] = None, root: Path = ROOT) -> Dict[str, Any]:
    """What a piece of labware is, in the numbers a plan needs. `name` is a labware ID on the deck or a type name."""
    r, source = _resource(name, deck_config)
    if r is None:
        return {"name": name, "kind": "trash", "source": source}
    pitch = channel_pitch(deck_config, root)
    kind = _kind(r)
    out: Dict[str, Any] = {"name": name, "kind": kind, "source": source, "size_mm": _size(r)}
    if kind == "tip_rack":
        tip = r.get_item("A1").get_tip()
        out.update(tips=r.num_items, columns=r.num_items_x, tip_max_volume_ul=float(tip.maximal_volume),
                   filter=bool(getattr(tip, "has_filter", False)))
    elif kind == "plate":
        well = r.get_item("A1")
        policy = load_policy(root)["plates"]
        rule = {**policy, **policy.get("by_type", {}).get(getattr(r, "model", None) or "", {})}
        cap = float(well.max_volume)
        out.update(rows=r.num_items_y, columns=r.num_items_x, wells=r.num_items, well_capacity_ul=round(cap, 1),
                   well_size_mm=_size(well),
                   usable_ul={"min": rule["dead_volume_ul"], "max": round(cap * rule["max_fill_fraction"], 1),
                              "from": "config/precheck_policy.json"},
                   channels_per_column=min(r.num_items_y, 8),
                   depth_mm_at={str(v): depth_mm(well, v) for v in (10, 50, 100, round(cap / 2), round(cap))})
    elif kind == "container":
        cap = float(r.max_volume)
        out.update(capacity_ul=round(cap, 1), channels_fit=channels_fit(r, pitch), channel_pitch_mm=pitch,
                   min_depth_mm=SHALLOW_MM, volume_for_min_depth_ul=volume_at_depth(r, SHALLOW_MM),
                   depth_mm_at={str(v): depth_mm(r, v) for v in (100, 500, 1000, round(cap / 2), round(cap))})
        if getattr(r, "venus_access_y", None):
            out["channel_positions_from"] = "VENUS's container definition"
    return out


def fits(deck_config: Dict[str, Any], labware: str, volume_ul: float, channels: int = 1,
         tip_volume_ul: Optional[float] = None, root: Path = ROOT) -> Dict[str, Any]:
    """Will `volume_ul` per channel, with `channels` channels, go into `labware`? Returns {"ok", "problems",
    "info"}; for a plate the volume is per well, for a container it is the total the channels add."""
    info = labware_info(labware, deck_config, root)
    problems = []
    if info["kind"] == "plate":
        if volume_ul > info["well_capacity_ul"]:
            problems.append(f"{volume_ul:g} uL is more than a well holds ({info['well_capacity_ul']:g} uL): use a "
                            "deeper plate, or split the volume over several wells")
        elif volume_ul > info["usable_ul"]["max"]:
            problems.append(f"{volume_ul:g} uL is past the fill limit ({info['usable_ul']['max']:g} uL, "
                            f"{info['usable_ul']['from']})")
        if channels > info["channels_per_column"]:
            problems.append(f"a column has {info['channels_per_column']} wells, not {channels}")
    elif info["kind"] == "container":
        total = volume_ul * channels
        if total > info["capacity_ul"]:
            problems.append(f"{total:g} uL is more than it holds ({info['capacity_ul']:g} uL)")
        if channels > info["channels_fit"]:
            problems.append(f"only {info['channels_fit']} channel(s) fit in it at once "
                            f"({info['size_mm']['y']:g} mm wide, channels {info['channel_pitch_mm']:g} mm apart)")
    if tip_volume_ul is not None and volume_ul > tip_volume_ul:
        problems.append(f"{volume_ul:g} uL per channel is more than a {tip_volume_ul:g} uL tip takes: split it into "
                        f"{math.ceil(volume_ul / tip_volume_ul)} trips")
    return {"ok": not problems, "problems": problems, "info": info}


# --- the whole plan -------------------------------------------------------------------------------------------------

def _issue(severity: str, code: str, step: Optional[Dict[str, Any]], message: str, fix: str,
           **numbers: Any) -> Dict[str, Any]:
    return {"severity": severity, "code": code, "step": (step or {}).get("step"), "labware": (step or {}).get("labware"),
            "message": message, "fix": fix, **({"numbers": numbers} if numbers else {})}


def fit_check(protocol: Dict[str, Any], deck_config: Dict[str, Any], root: Path = ROOT) -> Dict[str, Any]:
    """Every geometry problem in the plan, before it is simulated. Returns {"ok" (no errors), "errors", "warnings"},
    each a list of {"severity", "code", "step", "labware", "message", "fix", "numbers"}."""
    kinds = {lid: spec["kind"] for lid, spec in deck_config["labware"].items()}
    _, res = build_deck(deck_config)
    pitch = channel_pitch(deck_config, root)
    policy = load_policy(root)["plates"]
    issues: List[Dict[str, Any]] = []

    for key, vol in (protocol.get("initial_volumes_ul") or {}).items():
        wells = loaded_wells(key)
        lid = wells[0] if wells else key
        r = res.get(lid)
        if r is None:
            issues.append(_issue("error", "UNKNOWN_LABWARE", None, f"initial_volumes_ul names '{key}', which is not on "
                                 "the deck", "load the reagent into labware on the deck"))
            continue
        cap = float(r.get_item("A1").max_volume if wells else getattr(r, "max_volume", math.inf))
        if vol > cap + 1e-6:
            issues.append(_issue("error", "LOAD_OVER_CAPACITY", {"labware": key}, f"'{key}' is loaded with {vol:g} uL "
                                 f"but holds {cap:g} uL", "use a larger container, or split the reagent over two",
                                 loaded_ul=vol, capacity_ul=round(cap, 1)))

    steps = protocol.get("steps", [])
    tip_of: Dict[int, Optional[float]] = {}  # channel -> the mounted tip's maximal volume
    in_tip: Dict[int, float] = {}  # channel -> uL the tip holds
    shallow: set = set()
    for i, s in enumerate(steps):
        action, lid, chans = s.get("action"), s.get("labware"), s.get("channels", [0])
        vol = float(s.get("volume_ul") or 0)
        if action == "tips_on":
            try:
                tv = float(res[lid].get_item(f"A{s.get('column', 1)}").get_tip().maximal_volume)
            except Exception:
                tv = None
            for ch in chans:
                tip_of[ch], in_tip[ch] = tv, 0.0
            continue
        if action == "tips_off":
            for ch in chans:
                tip_of.pop(ch, None)
                in_tip.pop(ch, None)
            continue
        if action not in ("aspirate", "dispense") or lid not in kinds:
            continue
        if action == "dispense":
            short = [ch for ch in chans if ch in in_tip and vol > in_tip[ch] + 1e-6]
            if short:
                issues.append(_issue("error", "DISPENSE_MORE_THAN_TIP_HOLDS", s, f"{vol:g} uL is dispensed, but the "
                                     f"tip on channel {short[0]} holds {in_tip[short[0]]:g} uL (the rest would be air)",
                                     "dispense what was aspirated, or aspirate more first",
                                     volume_ul=vol, in_tip_ul=round(in_tip[short[0]], 2)))
        for ch in chans:
            if ch in in_tip:
                in_tip[ch] = max(0.0, in_tip[ch] + (vol if action == "aspirate" else -vol))
        r = res.get(lid)
        kind = kinds[lid]
        before, _ = trace_mixtures({**protocol, "steps": steps[:i]}, kinds)

        missing = [ch for ch in chans if ch not in tip_of]
        if missing:
            issues.append(_issue("error", "NO_TIP", s, f"channel(s) {missing} {action} with no tip mounted",
                                 "pick up tips (tips_on) before this step"))
        big = sorted({tip_of[ch] for ch in chans if tip_of.get(ch) is not None and vol > tip_of[ch] + 1e-6})
        if big:
            issues.append(_issue("error", "OVER_TIP_VOLUME", s, f"{vol:g} uL per channel is more than the mounted "
                                 f"{big[0]:g} uL tip takes", f"split it into {math.ceil(vol / big[0])} trips of "
                                 f"{vol / math.ceil(vol / big[0]):g} uL, or use larger tips", volume_ul=vol,
                                 tip_ul=big[0]))

        if kind == "container":
            fit = channels_fit(r, pitch)
            if len(chans) > fit:
                issues.append(_issue("error", "CHANNELS_DO_NOT_FIT", s, f"{len(chans)} channels go into '{lid}' at "
                                     f"once, but only {fit} fit ({r.get_size_y():g} mm wide, channels {pitch:g} mm "
                                     "apart)", f"use at most {fit} channel(s) per step on '{lid}' (several steps), "
                                     "or a wider container (a trough)", channels=len(chans), fit=fit))
            held = sum(before.get(lid, {}).values())
            if action == "aspirate":
                need = vol * len(chans)
                if need > held + 1e-6:
                    issues.append(_issue("error", "TOO_LITTLE_LIQUID", s, f"{len(chans)} x {vol:g} = {need:g} uL is "
                                         f"drawn from '{lid}', which holds {held:g} uL at this point",
                                         f"load more into '{lid}': the plan draws "
                                         f"{_total_drawn(steps, lid):g} uL from it in all",
                                         needed_ul=need, held_ul=round(held, 2)))
                elif lid not in shallow:
                    left_mm = depth_mm(r, held - need)
                    if left_mm is not None and left_mm < SHALLOW_MM and held - need > 0:
                        shallow.add(lid)  # once per container: the first step that leaves it too shallow
                        keep = volume_at_depth(r, SHALLOW_MM)
                        load = f"load about {_total_drawn(steps, lid) + keep:g} uL (what the plan draws plus " \
                               f"{keep:g} uL to keep {SHALLOW_MM:g} mm)" if keep else "load more"
                        issues.append(_issue("warning", "LIQUID_TOO_SHALLOW", s, f"'{lid}' is left {left_mm:g} mm deep "
                                             f"({held - need:g} uL) after this step; below about {SHALLOW_MM:g} mm a "
                                             "tip draws air. The simulator counts volume, not depth",
                                             f"{load}, or move this reagent to a narrower container",
                                             depth_mm=left_mm, left_ul=round(held - need, 2)))
            elif action == "dispense":
                cap = float(getattr(r, "max_volume", math.inf))
                if held + vol * len(chans) > cap + 1e-6:
                    issues.append(_issue("error", "OVERFLOW", s, f"'{lid}' would hold {held + vol * len(chans):g} uL "
                                         f"of {cap:g} uL", "use a larger container", capacity_ul=round(cap, 1)))
        elif kind == "plate":
            if s.get("column") is None:
                continue
            well = r.get_item(f"A{s['column']}")
            cap = float(well.max_volume)
            limit = cap * policy.get("max_fill_fraction", 1.0)
            for ch in chans:
                held = sum(before.get((lid, s["column"], ch), {}).values())
                name = f"{lid}:{ROWS[ch]}{s['column']}"
                if action == "aspirate" and vol > held + 1e-6:
                    issues.append(_issue("error", "TOO_LITTLE_LIQUID", s, f"{vol:g} uL is drawn from {name}, which "
                                         f"holds {held:g} uL at this point (the rest would be air)",
                                         "draw at most what the well holds; a mix draws about half of it",
                                         needed_ul=vol, held_ul=round(held, 2)))
                    break
                if action == "dispense":
                    after = held + vol
                    if after > cap + 1e-6:
                        issues.append(_issue("error", "OVERFLOW", s, f"{name} would hold {after:g} uL; a well holds "
                                             f"{cap:g} uL", "use a deep-well plate, or split the volume over wells",
                                             after_ul=round(after, 2), capacity_ul=round(cap, 1)))
                        break
                    if after > limit + 1e-6:
                        issues.append(_issue("warning", "OVER_FILL_LIMIT", s, f"{name} would hold {after:g} uL, past "
                                             f"the {limit:g} uL fill limit (config/precheck_policy.json)",
                                             "use a deeper plate, or less volume per well",
                                             after_ul=round(after, 2), limit_ul=round(limit, 1)))
                        break

    errors = [x for x in issues if x["severity"] == "error"]
    return {"ok": not errors, "errors": errors, "warnings": [x for x in issues if x["severity"] == "warning"]}


def _total_drawn(steps: List[Dict[str, Any]], lid: str) -> float:
    return sum(float(s.get("volume_ul") or 0) * len(s.get("channels", [0]))
               for s in steps if s.get("action") == "aspirate" and s.get("labware") == lid)
