"""Sign-off: the choices the scientist owns, as items with a status, that nothing else may change once approved.

Drafting a protocol means making choices the SOP leaves open: how many dilution steps, whether "1 mL into 10 mL" is
1:10 or 1:11, which plate, how much to load. The drafter records them as free-text "assumptions", which a scientist
may or may not read, and which nothing enforces: a later repair round can quietly change a volume the scientist
already agreed to.

Here each such choice is an item in the IR's "signoff" list:

    {"id": "D2", "question": "Is '1 ml in 10 ml' a 1:10 or a 1:11 dilution?", "options": ["1:10", "1:11"],
     "status": "open" | "approved", "choice": "1:11", "words": "<the scientist's own words>",
     "binds": ["initial_volumes_ul/culture", "operations/O1/factor"], "approved_values": {...}, "source": "asked"}

- `from_assumptions` turns the drafter's assumptions into open items, guessing what each binds (the labware and loaded
  volumes it names; the guess is marked for review);
- `ask` adds a question for the scientist;
- `approve` records the scientist's answer in their words and the bound values at that moment;
- `guard` lists every approved item whose bound values have since changed: a repair, a revision or a hand edit that
  undoes the scientist's decision. The repair loop refuses such an edit (pipeline/self_heal.py) and nothing is
  written to healed/ while one stands (pipeline/flow.py).

A bind is a path into the IR, "/"-separated: "initial_volumes_ul/culture", "labware/dilution_plate",
"requirements/R2/volume_ul", "operations/O1/factor". In a list, a segment matches an item's "id" (or a step's number).
"""

import copy
import re
from typing import Any, Dict, List, Optional, Tuple

MISSING = "<missing>"


class SignoffError(ValueError):
    pass


def _get(protocol: Dict[str, Any], path: str) -> Any:
    node: Any = protocol
    for seg in path.split("/"):
        if isinstance(node, dict):
            if seg not in node:
                return MISSING
            node = node[seg]
        elif isinstance(node, list):
            match = [x for x in node if isinstance(x, dict) and (str(x.get("id")) == seg or str(x.get("step")) == seg)]
            if not match:
                return MISSING
            node = match[0]
        else:
            return MISSING
    return copy.deepcopy(node)


def items(protocol: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [i for i in protocol.get("signoff") or [] if isinstance(i, dict)]


def open_items(protocol: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [i for i in items(protocol) if i.get("status") != "approved"]


def _next_id(protocol: Dict[str, Any]) -> str:
    nums = [int(m.group(1)) for i in items(protocol) if (m := re.fullmatch(r"D(\d+)", str(i.get("id"))))]
    return f"D{max(nums, default=0) + 1}"


def guess_binds(protocol: Dict[str, Any], text: str) -> List[str]:
    """What an assumption's words point at: labware IDs it names, and the loaded volume of one it names."""
    binds = []
    low = text.lower()
    for lid in protocol.get("labware") or {}:
        if re.search(rf"(?<![\w]){re.escape(lid.lower())}(?![\w])", low):
            binds.append(f"labware/{lid}")
    for key, vol in (protocol.get("initial_volumes_ul") or {}).items():
        name = key.split(":")[0].lower()
        reagent = str((protocol.get("reagents") or {}).get(key, "")).lower()
        named = re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", low) or (reagent and reagent.split()[0] in low)
        if named and re.search(rf"(?<![\d.]){vol:g}(?![\d])", text):
            binds.append(f"initial_volumes_ul/{key}")
    return binds


def from_assumptions(protocol: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of the IR with an open item for every assumption that has none yet."""
    new = copy.deepcopy(protocol)
    have = {i.get("question") for i in items(new)}
    for a in new.get("assumptions") or []:
        if not isinstance(a, str) or a in have:
            continue
        new.setdefault("signoff", []).append({
            "id": _next_id(new), "question": a, "status": "open", "source": "assumption",
            "binds": guess_binds(new, a), "binds_guessed": True})
    return new


def ask(protocol: Dict[str, Any], question: str, options: Optional[List[str]] = None,
        binds: Optional[List[str]] = None) -> Tuple[Dict[str, Any], str]:
    """A copy of the IR with a new open question for the scientist, and its id."""
    if not isinstance(question, str) or not question.strip():
        raise SignoffError("a question needs its text")
    new = copy.deepcopy(protocol)
    for b in binds or []:
        if _get(new, b) is MISSING:
            raise SignoffError(f"bind '{b}' names nothing in the protocol")
    iid = _next_id(new)
    item = {"id": iid, "question": question.strip(), "status": "open", "source": "asked", "binds": list(binds or [])}
    if options:
        item["options"] = list(options)
    new.setdefault("signoff", []).append(item)
    return new, iid


def approve(protocol: Dict[str, Any], item_id: str, words: str, choice: Optional[str] = None,
            binds: Optional[List[str]] = None) -> Dict[str, Any]:
    """A copy of the IR with the item approved in the scientist's `words` (required, kept verbatim), its `choice`, and
    the values its binds hold now: from here on, `guard` holds the protocol to them. `binds` replaces the item's."""
    if not isinstance(words, str) or not words.strip():
        raise SignoffError("an approval records the scientist's own words")
    new = copy.deepcopy(protocol)
    item = next((i for i in items(new) if i.get("id") == item_id), None)
    if item is None:
        raise SignoffError(f"no sign-off item {item_id!r} (there are {', '.join(i['id'] for i in items(new)) or 'none'})")
    if binds is not None:
        item["binds"] = list(binds)
        item.pop("binds_guessed", None)
    if item.get("options") and choice is not None and choice not in item["options"]:
        raise SignoffError(f"{item_id}: choice {choice!r} is not one of {item['options']}")
    missing = [b for b in item.get("binds", []) if _get(new, b) is MISSING]
    if missing:
        raise SignoffError(f"{item_id}: bind(s) {missing} name nothing in the protocol; correct them with binds=[...]")
    item.update(status="approved", words=words.strip(),
                approved_values={b: _get(new, b) for b in item.get("binds", [])})
    if choice is not None:
        item["choice"] = choice
    return new


def reopen(protocol: Dict[str, Any], item_id: str, words: str) -> Dict[str, Any]:
    """The scientist takes an approval back (their words are kept): the item is open again, and nothing holds it."""
    if not isinstance(words, str) or not words.strip():
        raise SignoffError("reopening records the scientist's own words")
    new = copy.deepcopy(protocol)
    item = next((i for i in items(new) if i.get("id") == item_id), None)
    if item is None:
        raise SignoffError(f"no sign-off item {item_id!r}")
    item.setdefault("history", []).append({"words": item.get("words"), "values": item.get("approved_values")})
    item.update(status="open", reopened=words.strip())
    item.pop("approved_values", None)
    return new


def guard(protocol: Dict[str, Any], against: Optional[Dict[str, Any]] = None) -> List[str]:
    """Every approved decision the protocol no longer keeps. The approvals are read from `against` (the version
    before an edit) when given, so an edit that drops the signoff list does not escape it."""
    errors = []
    for item in items(against if against is not None else protocol):
        if item.get("status") != "approved":
            continue
        for b, value in (item.get("approved_values") or {}).items():
            now = _get(protocol, b)
            if now != value:
                shown = "removed" if now is MISSING else f"{now!r}"
                errors.append(f"{b} is {shown}, but the scientist approved {value!r} ({item['id']}: "
                              f"\"{item.get('words')}\"). Only the scientist may change it: ask them, and reopen "
                              f"{item['id']} if they agree")
    return errors


def summary(protocol: Dict[str, Any]) -> Dict[str, Any]:
    all_items = items(protocol)
    return {"open": [{"id": i["id"], "question": i.get("question"), "options": i.get("options"),
                      "binds": i.get("binds"), "binds_guessed": i.get("binds_guessed", False)}
                     for i in all_items if i.get("status") != "approved"],
            "approved": [{"id": i["id"], "question": i.get("question"), "choice": i.get("choice"),
                          "words": i.get("words"), "binds": i.get("binds")}
                         for i in all_items if i.get("status") == "approved"],
            "broken": guard(protocol)}
