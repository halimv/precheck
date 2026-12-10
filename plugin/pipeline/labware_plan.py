"""Labware before drafting: find real labware for the containers a protocol needs, agree it with the scientist, and
hold the draft to it.

Two halves:

1. `find(items, lab)`, the `labware_plan` tool. The agent lists what the experiment needs, in the scientist's words
   where they named a product ("blood": a tube, "Streck Cell-Free DNA BCT 10 mL"). For each, this looks in the lab
   (the labware on its STARlet's deck now, then VENUS's library) and in PyLabRobot's catalog, and says whether the
   product the scientist named is there (`named`), or only labware that would hold the same (`substitute`). It
   recommends where to draft: on the lab's deck when the scientist confirmed it and every item is in the lab, else
   PreCheck alone on PyLabRobot's catalog, which shows what the same instrument could do. The simulator is chosen by
   the labware there is.

2. A labware plan (`--labware-plan FILE`): what the scientist agreed to, each item with the type chosen and their
   words. The drafter must use those names with those types; the deck builder places exactly that type
   (pipeline/deck_builder.py); a draft that leaves one out or changes its kind goes back to Claude. Each choice is
   recorded as a decision the scientist approved, bound to the type, so no repair or revision changes it silently.
   Labware the drafter adds that nobody chose (a container, not tips or waste) is listed in the draft's assumptions
   ("Labware chosen by PreCheck: ..."), so the scientist sees every container they did not pick.
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from pipeline import deck_builder
from pipeline.deck import INSTRUMENT_DECK, ROOT, load_deck_config

KINDS = ("tip_rack", "plate", "reservoir", "tube")
WANT = {"tip_rack": "tip_rack", "plate": "plate", "reservoir": "reservoir", "tube": "tube_rack"}
# words that say what a thing is rather than which product it is
GENERIC = set("""a an the of with and or for in on to tube tubes plate plates well wells deep deepwell microplate rack
racks reservoir reservoirs trough troughs tip tips filter filtered sterile ml ul l round bottom flat conical v u
collection blood sample samples cap caps screw snap lid plastic polypropylene pp ps clear 96 384 tip_rack
container containers bottle mm x""".split())
CHOSEN_PREFIX = "Labware chosen by PreCheck, not by the scientist:"
SOURCE = "labware chosen before drafting"  # the sign-off items this records


class LabwarePlanError(ValueError):
    pass


# --- matching what the scientist named ---

def _words(text: str) -> List[str]:
    text = re.sub(r"([a-z]{2})([A-Z][a-z])", r"\1 \2", text or "")  # LoBind -> Lo Bind; never mL -> m L
    return re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.lower().replace("_", " "))


def size_ul(named: str) -> Optional[float]:
    """The size a name gives ("10 mL", "1.5ml", "200 uL"), in uL."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(ml|µl|ul|l)\b", (named or "").lower())
    if not m:
        return None
    value = float(m.group(1).replace(",", "."))
    return value * {"ml": 1000, "µl": 1, "ul": 1, "l": 1e6}[m.group(2)]


def _distinctive(named: str) -> List[str]:
    return [w for w in _words(named) if w not in GENERIC and not re.fullmatch(r"\d+(\.\d+)?(ml|ul)?", w)]


def _entry_words(entry: Dict[str, Any]) -> List[str]:
    return _words(" ".join(str(entry.get(k) or "") for k in ("venus_type", "description", "category", "part_number")))


def _capacity(entry: Dict[str, Any]) -> float:
    return float(entry.get("tip_volume_ul") or entry.get("capacity_ul") or 0)


def names_it(named: str, entry: Dict[str, Any]) -> bool:
    """Whether `entry` is the product `named`: every distinctive word of the name (brand, model, part number) is in
    the entry's type, description or part number, and its size is the named one (within 5% under, 15% over). A name
    with no such word ("a 15 mL tube") names a size only."""
    words = _distinctive(named)
    size = size_ul(named)
    have = _entry_words(entry)
    if words and not all(any(h == w or (len(w) > 3 and h.startswith(w)) for h in have) for w in words):
        return False
    if size:
        cap = _capacity(entry)
        return 0.95 * size <= cap <= 1.15 * size
    return bool(words)


def _describe(entry: Dict[str, Any]) -> Dict[str, Any]:
    cap = _capacity(entry)
    size = (f"{entry['tip_volume_ul']:g} uL tips{' with filter' if entry.get('filter') else ''}"
            if entry["kind"] == "tip_rack" else f"{cap / 1000:g} mL" if cap >= 1000 else f"{cap:g} uL")
    out = {"type": entry["venus_type"], "size": size, "capacity_ul": cap}
    if entry.get("description"):
        out["description"] = entry["description"][:120]
    if entry.get("part_number"):
        out["part_number"] = entry["part_number"]
    return out


def _unique(options: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One of each type: PyLabRobot lists some under an old and a new spelling (Cor_Falcon_..., cor_falcon_...)."""
    seen, out = set(), []
    for o in options:
        if o["type"].lower() not in seen:
            seen.add(o["type"].lower())
            out.append(o)
    return out


def _need(item: Dict[str, Any]) -> Dict[str, Any]:
    need = {k: item[k] for k in ("kind", "min_capacity_ul", "wells", "tip_volume_ul", "filter") if k in item}
    if "min_capacity_ul" not in need and item["kind"] in ("tube", "reservoir", "plate"):
        size = size_ul(item.get("named") or "")
        if size:  # the named container's size is what it must hold, at most
            need["min_capacity_ul"] = 0.9 * size
    return need


def _search(item: Dict[str, Any], entries: List[Dict[str, Any]], on_deck: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    need = _need(item)
    fitting = sorted((e for e in entries if deck_builder.fits(need, e)), key=deck_builder._rank)
    size = size_ul(item.get("named") or "")
    named = sorted((e for e in fitting if item.get("named") and names_it(item["named"], e)),
                   key=lambda e: abs(_capacity(e) - size) if size else 0)  # stable: the deck builder's order otherwise
    deck_hits = [e for e in fitting if on_deck and e["venus_type"].lower() in on_deck]
    best = (named or [e for e in deck_hits] or fitting or [None])[0]
    out: Dict[str, Any] = {
        "named_found": bool(named),
        "choice": _describe(best) if best else None,
        "match": ("named" if named else "substitute" if best and item.get("named") else "fits" if best else "none"),
        "options": _unique([_describe(e) for e in (named + [e for e in fitting if e not in named])])[:5],
    }
    if on_deck is not None:
        out["on_deck"] = [dict(_describe(e), id=on_deck[e["venus_type"].lower()]) for e in deck_hits][:3]
    if not best:
        out["closest"] = deck_builder.closest(need, entries)
    return out


def find(items: List[Dict[str, Any]], lab: Optional[bool] = True, deck_file: str = INSTRUMENT_DECK,
         root: Path = ROOT) -> Dict[str, Any]:
    """For each item the protocol needs, the labware the lab has and the labware PyLabRobot has, and where to draft.
    `lab`: whether the scientist wants to use their lab's system and confirmed (or does not know) that the deck
    picture is right; False drafts on PyLabRobot's catalog only."""
    if not isinstance(items, list) or not items:
        raise LabwarePlanError("'items' is a list of what the protocol needs: {name, kind, named?, min_capacity_ul?, "
                               "wells?, tip_volume_ul?, filter?}")
    for i in items:
        if not isinstance(i, dict) or not i.get("name") or i.get("kind") not in KINDS:
            raise LabwarePlanError(f"each item needs a name and a kind ({', '.join(KINDS)}): {i}")
    lab_entries = deck_builder.catalog(root, "venus") if lab is not False else []
    plr_entries = deck_builder.catalog(root, "plr")
    on_deck: Dict[str, str] = {}
    if lab is not False:
        deck = load_deck_config(str(root / deck_file))
        on_deck = {str(s.get("venus_type") or s.get("factory")).lower(): lid for lid, s in deck["labware"].items()
                   if s.get("carrier")}
    out = []
    for item in items:
        row: Dict[str, Any] = {"name": item["name"], "kind": item["kind"], "named": item.get("named")}
        if lab is not False:
            row["lab"] = _search(item, lab_entries, on_deck)
        row["plr"] = _search(item, plr_entries)
        out.append(row)
    missing = [r["name"] for r in out if lab is not False and not r["lab"]["choice"]]
    # what the scientist named that the lab has only a stand-in for, and PyLabRobot has itself
    named_elsewhere = [r["name"] for r in out if lab is not False and r["lab"]["match"] in ("substitute", "none")
                       and r["plr"]["match"] == "named"]
    in_lab = lab is not False and not missing and not named_elsewhere
    target = "lab" if in_lab else "plr"
    chosen = [r[target] for r in out]
    ask = [r["name"] for r, c in zip(out, chosen) if c["match"] in ("substitute", "none") or not r.get("named")]
    if lab is False:
        why = "the scientist chose any labware, or the lab's deck picture is wrong"
    elif missing:
        why = (f"the lab has nothing for {', '.join(missing)}: PreCheck alone shows what the same STARlet could do "
               "with PyLabRobot's labware")
    elif named_elsewhere:
        why = (f"the lab has only a stand-in for {', '.join(named_elsewhere)}, which PyLabRobot has as named: "
               "PreCheck alone drafts with it. Drafting on the lab's deck instead needs the stand-in agreed")
    else:
        why = "every item is in the lab (on its deck now or in its VENUS library)"
    return {
        "items": out,
        "target": target,
        "why": why,
        "alternative": ("lab" if target == "plr" and lab is not False and not missing else None),
        "missing_in_lab": missing,
        "ask_about": ask,
        "next": ("Show the scientist each item's choice for the target, and ask about every item in ask_about: a "
                 "substitute for what they named, or a choice they did not make. Never pick a substitute for them. "
                 "Then write their decisions to briefs/<trial>.labware.json ({\"target\", \"items\": [{\"name\", "
                 "\"kind\", \"type\", \"named\", \"approved\": \"<their words>\"}]}) and pass it with "
                 "--labware-plan."),
    }


def sketches(found: Dict[str, Any]) -> Dict[str, Any]:
    """Each item's choice for the target, drawn from the model the simulator would use (pipeline/labware_sketch.py),
    on one sheet for the chat: what the scientist is asked to agree to."""
    from pipeline import labware_sketch
    target = found["target"]
    source = "venus" if target == "lab" else target
    drawn, missing = [], []
    for row in found["items"]:
        choice = (row.get(target) or {}).get("choice")
        if not choice:
            continue
        match = row[target]["match"]
        sub = ({"named": f"is what was named: {row['named']}", "substitute": f"stands in for {row['named']}"}
               .get(match, "chosen by size: nothing was named"))
        try:
            drawn.append(labware_sketch.sketch_type(choice["type"], row["kind"], source,
                                                    f"{row['name']}: {choice['type']}", sub))
        except Exception as e:  # noqa: BLE001
            missing.append(f"{row['name']}: {type(e).__name__}: {e}")
    if not drawn:
        return {"sketch_note": "nothing to draw"}
    where = {"lab": "the lab's labware", "plr": "PyLabRobot's labware (PreCheck alone)", "ahc": "AHC's labware"}[target]
    answer = labware_sketch.write(labware_sketch.sheet(drawn, f"The labware for this protocol, from {where}, as the "
                                                              "simulator models it"),
                                  f"labware_plan_{target}", width_px=1800)
    if missing:
        answer["sketch_missing"] = missing
    return answer


# --- the plan the scientist agreed to ---

def load(path: str, root: Path = ROOT) -> Dict[str, Any]:
    """The labware plan file: {"target": "plr"|"lab"|"ahc", "items": [{"name", "kind", "type", "named"?,
    "approved"}]}. Every item's type must be in the target's catalog, and every item carries the scientist's words."""
    try:
        plan = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise LabwarePlanError(f"{path}: {e}") from e
    return check(plan, root, where=str(path))


def check(plan: Any, root: Path = ROOT, where: str = "the labware plan") -> Dict[str, Any]:
    if not isinstance(plan, dict) or not isinstance(plan.get("items"), list) or not plan["items"]:
        raise LabwarePlanError(f"{where}: a labware plan is {{\"target\", \"items\": [...]}}")
    target = plan.get("target", "plr")
    source = {"lab": "venus", "plr": "plr", "ahc": "ahc"}.get(target)
    if source is None:
        raise LabwarePlanError(f"{where}: target must be lab, plr or ahc")
    entries = deck_builder.catalog(root, source)
    exact = {e["venus_type"]: e for e in entries}
    by_type = {e["venus_type"].lower(): e for e in reversed(entries)}  # a spelling that differs only in case
    items, seen = [], set()
    for i in plan["items"]:
        if not isinstance(i, dict) or not i.get("name") or i.get("kind") not in KINDS or not i.get("type"):
            raise LabwarePlanError(f"{where}: each item needs name, kind ({', '.join(KINDS)}) and type: {i}")
        if not str(i.get("approved") or "").strip():
            raise LabwarePlanError(f"{where}: '{i['name']}' has no 'approved': the scientist's words agreeing to "
                                   f"{i['type']}. Ask them; never write their words yourself")
        if i["name"] in seen:
            raise LabwarePlanError(f"{where}: '{i['name']}' is listed twice")
        seen.add(i["name"])
        entry = exact.get(str(i["type"])) or by_type.get(str(i["type"]).lower())
        if entry is None:
            raise LabwarePlanError(f"{where}: '{i['name']}': {i['type']} is not in the {target} catalog (labware_plan "
                                   "lists what is)")
        if entry["kind"] != WANT[i["kind"]]:
            raise LabwarePlanError(f"{where}: '{i['name']}': {i['type']} is a {entry['kind'].replace('_', ' ')}, not a "
                                   f"{i['kind'].replace('_', ' ')}")
        item = {k: str(i[k]).strip() for k in ("name", "kind", "named", "approved") if i.get(k)}
        item["type"] = entry["venus_type"]
        item["capacity_ul"] = _capacity(entry)
        items.append(item)
    return {"target": target, "items": items}


def prompt_text(plan: Optional[Dict[str, Any]]) -> str:
    """The drafter's instructions for the agreed labware."""
    if not plan:
        return ""
    lines = []
    for i in plan["items"]:
        stands = f"; it stands in for {i['named']}" if i.get("named") else ""
        size = (f"{i['capacity_ul']:g} uL tips" if i["kind"] == "tip_rack" else
                f"holds {i['capacity_ul']:g} uL" + (" per well" if i["kind"] == "plate" else ""))
        lines.append(f"- {i['name']}: {i['kind']}, type {i['type']} ({size}){stands}")
    return ("\n\n# Labware the scientist chose\nThe scientist agreed to this labware before drafting. Name each in "
            "\"labware\" under exactly this name and kind, with \"type\" exactly as given; the steps use these names. "
            "Keep each volume within what its labware holds. Add other labware only for what none of these holds "
            "(tips, waste, a reservoir for a reagent, a plate for intermediate work), never another container in "
            "place of one of these.\n" + "\n".join(lines) + "\n")


def errors(draft: Dict[str, Any], plan: Optional[Dict[str, Any]]) -> List[str]:
    """What a draft does against the agreed labware: an item left out, or given another kind."""
    if not plan:
        return []
    needs = draft.get("labware") if isinstance(draft.get("labware"), dict) else {}
    out = []
    for i in plan["items"]:
        need = needs.get(i["name"])
        if not isinstance(need, dict):
            out.append(f"the scientist chose {i['type']} for '{i['name']}', but the plan has no labware named "
                       f"'{i['name']}': name it exactly so")
        elif need.get("kind") != i["kind"]:
            out.append(f"'{i['name']}' must stay a {i['kind'].replace('_', ' ')} ({i['type']}, the scientist's choice), "
                       f"not a {str(need.get('kind')).replace('_', ' ')}")
    return out


def pin(draft: Dict[str, Any], plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Set each agreed item's type on the draft's need, whatever the drafter wrote: the deck builder places that
    type and no other."""
    if plan and isinstance(draft.get("labware"), dict):
        for i in plan["items"]:
            need = draft["labware"].get(i["name"])
            if isinstance(need, dict):
                need["type"] = i["type"]
    return draft


def chosen_by_precheck(draft: Dict[str, Any], mapping: Dict[str, Any]) -> List[str]:
    """One assumption per container the deck builder chose that the scientist did not (tips and waste aside)."""
    out = []
    for name, m in (mapping.get("labware") or {}).items():
        need = m.get("need") or {}
        if need.get("type") or need.get("kind") in ("tip_rack", "waste") or not m.get("venus_type"):
            continue
        cap = m.get("capacity_ul")
        size = f", {cap / 1000:g} mL" if cap and cap >= 1000 else f", {cap:g} uL" if cap else ""
        out.append(f"{CHOSEN_PREFIX} '{name}' is {m['venus_type']}{size} (the plan asked for "
                   f"{deck_builder._need_text(need)}). Check it is the container meant.")
    return out


def record(draft: Dict[str, Any], plan: Optional[Dict[str, Any]], mapping: Dict[str, Any]) -> Dict[str, Any]:
    """Keep the agreed plan in the IR, record each choice as the scientist's approved decision bound to its type,
    and list the containers PreCheck chose on its own as assumptions."""
    from pipeline import signoff
    kept = [a for a in draft.get("assumptions") or [] if not str(a).startswith(CHOSEN_PREFIX)]
    draft["assumptions"] = kept + chosen_by_precheck(draft, mapping)
    if not plan:
        return draft
    draft["labware_plan"] = plan
    asked = {i.get("question") for i in signoff.items(draft)}
    for i in plan["items"]:
        question = f"Which labware is '{i['name']}'?" + (f" (named: {i['named']})" if i.get("named") else "")
        if question in asked:
            continue
        draft, iid = signoff.ask(draft, question, [i["type"]], [f"labware/{i['name']}/type"])
        draft = signoff.approve(draft, iid, i["approved"], i["type"])
        for item in draft["signoff"]:
            if item["id"] == iid:
                item["source"] = SOURCE
    return draft
