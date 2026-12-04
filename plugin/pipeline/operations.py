"""The operation library: assay verbs, each a fixed expansion into IR steps and the outcome it must produce.

An SOP says "make a 1:10 serial dilution across six columns" or "add 180 uL Buffer ATL to each sample". Drafted
step by step, a plan has to get tips, chunking, mixing, order and volumes right on every line, and nothing states what
the steps were for. An operation says it once:

- its parameters, with units, checked against the deck before anything is expanded;
- a deterministic expansion into IR steps (the same call always gives the same steps), with tips picked up and
  dropped, volumes split into trips the tips can take, and each step tagged with the operation (`"op": "O2"`) and the
  SOP requirement it carries out (`"sop": "R3"`);
- invariants: what the deck must hold when the operation ends, written as expectations that
  pipeline/outcomes.py checks against the traced liquid ("column 3 holds culture at 1/1000 of the stock").

A plan written as operations (`build`) becomes an ordinary protocol IR: the compiler, the simulator, the repair loop
and the SOP comparison see nothing new. The operations and their expectations are kept in the IR (`"operations"`,
`"expectations"`) so the outcome check and the trace (pipeline/trace.py) can use them.

Volumes are never scaled. A volume larger than a tip takes is split into trips that add up to it.
"""

import copy
import json
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from pipeline.deck import build_deck

ROWS = "ABCDEFGH"
ALL_CHANNELS = list(range(8))
# How full a tip may be filled, as a fraction of its maximal volume: room for the air gap and blowout. A rule of thumb,
# like design_review.SHALLOW_MM; a plan may set "max_tip_ul" instead.
TIP_FILL_FRACTION = 0.8


class OperationError(ValueError):
    """An operation call that cannot be expanded: unknown op, a missing or wrong parameter, labware not on the deck."""


@dataclass
class Param:
    name: str
    kind: str  # "labware", "column", "columns", "volume", "number", "channels", "bool", "text", "object", "sop"
    required: bool = True
    default: Any = None
    doc: str = ""
    labware_kind: Tuple[str, ...] = ()  # for "labware": the deck kinds allowed


@dataclass
class Operation:
    name: str
    summary: str
    params: List[Param]
    invariants: List[str]
    expand: Callable[["Context", Dict[str, Any]], None]
    example: Dict[str, Any] = field(default_factory=dict)
    sop_parts: Tuple[str, ...] = ()  # names a {"part": "R3"} sop tag may use


# --- expansion context -----------------------------------------------------------------------------------------------

class Context:
    """What an expansion writes into: the steps so far, a tip allocator shared by the whole plan, and expectations."""

    def __init__(self, deck_config: Dict[str, Any], plan: Dict[str, Any]):
        self.kinds = {lid: spec["kind"] for lid, spec in deck_config["labware"].items()}
        _, self.res = build_deck(deck_config)
        self.reagents = plan.get("reagents") or {}
        self.trash = next((lid for lid, k in self.kinds.items() if k == "trash"), None)
        # Default: the plan's own tip racks first (the ones it names in "labware"), then any other on the deck.
        own = [lid for lid in (plan.get("labware") or {}) if self.kinds.get(lid) == "tip_rack"]
        racks = plan.get("tips") or [{"rack": lid} for lid in own + sorted(
            lid for lid, k in self.kinds.items() if k == "tip_rack" and lid not in own)]
        self.tip_queue: List[Tuple[str, int]] = []
        for r in racks:
            rack = r.get("rack")
            if self.kinds.get(rack) != "tip_rack":
                raise OperationError(f"tips names '{rack}', which is not a tip rack on the deck")
            self.tip_queue += [(rack, c) for c in r.get("columns", range(1, 13))]
        self.max_tip_ul = plan.get("max_tip_ul")
        self.steps: List[Dict[str, Any]] = []
        self.expectations: List[Dict[str, Any]] = []
        self.mounted: Optional[Tuple[str, int]] = None
        self.op_id = ""
        self.sop: Any = None

    # tips
    def tips_on(self, channels: List[int], why: str = "") -> None:
        if self.mounted:
            self.tips_off(channels)
        if not self.tip_queue:
            raise OperationError(f"{self.op_id}: out of tips (every tip column in the plan's 'tips' is used); add a "
                                 "tip rack or list more columns")
        rack, col = self.tip_queue.pop(0)
        self.mounted = (rack, col)
        self.add({"action": "tips_on", "labware": rack, "column": col, "volume_ul": 0, "channels": channels,
                  "description": f"Pick up tips ({rack} column {col})" + (f" for {why}" if why else "")}, part=None)

    def tips_off(self, channels: List[int]) -> None:
        if not self.mounted:
            return
        self.mounted = None
        self.add({"action": "tips_off", "labware": self.trash or "waste", "volume_ul": 0, "channels": channels,
                  "description": "Drop tips to waste"}, part=None)

    def tip_ul(self) -> float:
        if self.max_tip_ul:
            return float(self.max_tip_ul)
        rack = self.mounted[0] if self.mounted else (self.tip_queue[0][0] if self.tip_queue else None)
        if rack is None:
            raise OperationError(f"{self.op_id}: no tips to size the trips by")
        return float(self.res[rack].get_item("A1").get_tip().maximal_volume) * TIP_FILL_FRACTION

    # steps
    def add(self, step: Dict[str, Any], part: Optional[str] = "") -> None:
        step = {**step, "op": self.op_id}
        tag = self._tag(part)
        if tag and step["action"] not in ("tips_on", "tips_off"):
            step["sop"] = tag
        self.steps.append(step)

    def _tag(self, part: Optional[str]) -> Any:
        if part is None or self.sop is None:
            return None
        if isinstance(self.sop, dict):
            return self.sop.get(part) if part else None
        return self.sop

    def move(self, src: str, src_col: Optional[int], dst: str, dst_col: Optional[int], volume: float,
             channels: List[int], what: str, part: str = "") -> None:
        """Aspirate and dispense `volume` per channel, in as many trips as the mounted tips need."""
        trips = max(1, math.ceil(volume / self.tip_ul() - 1e-9))
        share = round(volume / trips, 4)
        for t in range(trips):
            each = share if t < trips - 1 else round(volume - share * (trips - 1), 4)  # the trips add up to it exactly
            of = f" (trip {t + 1} of {trips})" if trips > 1 else ""
            self.add(_pip("aspirate", src, src_col, each, channels, f"Aspirate {each:g} uL {what}{of}"), part)
            self.add(_pip("dispense", dst, dst_col, each, channels,
                          f"Dispense {each:g} uL {what} into {_place(dst, dst_col)}{of}"), part)

    def mix(self, lid: str, col: Optional[int], volume: float, cycles: int, channels: List[int], part: str = "") -> None:
        volume = min(volume, self.tip_ul())
        for c in range(cycles):
            self.add(_pip("aspirate", lid, col, volume, channels, f"Mix {_place(lid, col)}: aspirate {volume:g} uL "
                          f"({c + 1}/{cycles})"), part)
            self.add(_pip("dispense", lid, col, volume, channels, f"Mix {_place(lid, col)}: dispense {volume:g} uL "
                          f"({c + 1}/{cycles})"), part)

    def expect(self, **e: Any) -> None:
        self.expectations.append({"id": f"{self.op_id}.E{sum(x['op'] == self.op_id for x in self.expectations) + 1}",
                                  "op": self.op_id, **e})

    def reagent(self, lid: str) -> str:
        return self.reagents.get(lid, lid)


def _pip(action: str, lid: str, col: Optional[int], volume: float, channels: List[int], desc: str) -> Dict[str, Any]:
    step = {"action": action, "labware": lid, "volume_ul": volume, "channels": list(channels), "description": desc}
    if col is not None:
        step["column"] = col
    return step


def _place(lid: str, col: Optional[int]) -> str:
    return f"{lid} column {col}" if col is not None else lid


def _where(lid: str, col: Optional[int], channels: List[int]) -> str:
    if col is None:
        return lid
    return f"{lid}:{ROWS[min(channels)]}{col}:{ROWS[max(channels)]}{col}"


# --- the operations --------------------------------------------------------------------------------------------------

def _distribute(ctx: Context, p: Dict[str, Any]) -> None:
    src, dst, chans = p["source"], p["dest"], p["channels"]
    ctx.tips_on(chans, f"{ctx.reagent(src)}")
    for col in p["columns"]:
        ctx.move(src, p.get("source_column"), dst, col, p["volume_ul"], chans, ctx.reagent(src))
    ctx.tips_off(chans)
    for col in p["columns"]:
        ctx.expect(kind="added", where=_where(dst, col, chans), reagent=ctx.reagent(src), volume_ul=p["volume_ul"],
                   why=f"{p['volume_ul']:g} uL of {ctx.reagent(src)} into each well of column {col}")


def _transfer(ctx: Context, p: Dict[str, Any]) -> None:
    chans = p["channels"]
    if p["new_tips"] or not ctx.mounted:
        ctx.tips_on(chans, "transfer")
    if p.get("mix_before"):
        m = p["mix_before"]
        ctx.mix(p["source"], p.get("source_column"), m.get("volume_ul", p["volume_ul"]), m.get("cycles", 3), chans)
    ctx.move(p["source"], p.get("source_column"), p["dest"], p.get("dest_column"), p["volume_ul"], chans,
             f"from {_place(p['source'], p.get('source_column'))}")
    if p.get("mix_after"):
        m = p["mix_after"]
        ctx.mix(p["dest"], p.get("dest_column"), m.get("volume_ul", p["volume_ul"]), m.get("cycles", 3), chans)
    if p["new_tips"]:
        ctx.tips_off(chans)
    ctx.expect(kind="added", where=_where(p["dest"], p.get("dest_column"), chans), reagent=None,
               volume_ul=p["volume_ul"] * (1 if p.get("dest_column") is not None else len(chans)),
               why=f"{p['volume_ul']:g} uL per channel moved into {_place(p['dest'], p.get('dest_column'))}")


def _mix(ctx: Context, p: Dict[str, Any]) -> None:
    chans = p["channels"]
    own = p["new_tips"] or not ctx.mounted
    if own:
        ctx.tips_on(chans, "mixing")
    ctx.mix(p["labware"], p.get("column"), p["volume_ul"], p["cycles"], chans)
    if own:
        ctx.tips_off(chans)
    ctx.expect(kind="added", where=_where(p["labware"], p.get("column"), chans), reagent=None, volume_ul=0,
               why="mixing in place leaves the volume as it was")


def _serial_dilution(ctx: Context, p: Dict[str, Any]) -> None:
    plate, cols, chans, factor, total = p["plate"], p["columns"], p["channels"], p["factor"], p["well_volume_ul"]
    if factor <= 1:
        raise OperationError(f"{ctx.op_id}: factor must be greater than 1 (1:10 is factor 10), got {factor:g}")
    if len(cols) < 2:
        raise OperationError(f"{ctx.op_id}: a serial dilution needs at least two columns")
    t = round(total / factor, 4)
    d = round(total - t, 4)
    sample, diluent = p["sample"], p["diluent"]
    mix_ul = p.get("mix_volume_ul") or round(total / 2, 2)
    cycles = p["mix_cycles"]

    ctx.tips_on(chans, f"{ctx.reagent(diluent)}")
    for col in cols:
        ctx.move(diluent, None, plate, col, d, chans, ctx.reagent(diluent), part="diluent")
    ctx.tips_off(chans)

    ctx.tips_on(chans, "the sample")
    ctx.move(sample, p.get("sample_column"), plate, cols[0], t, chans, f"sample ({ctx.reagent(sample)})", part="sample")
    ctx.mix(plate, cols[0], mix_ul, cycles, chans, part="transfers")
    ctx.tips_off(chans)
    for a, b in zip(cols, cols[1:]):
        ctx.tips_on(chans, f"column {a} to {b}")
        ctx.move(plate, a, plate, b, t, chans, f"from column {a}", part="transfers")
        ctx.mix(plate, b, mix_ul, cycles, chans, part="transfers")
        ctx.tips_off(chans)
    if p["discard_last"]:
        if not ctx.trash:
            raise OperationError(f"{ctx.op_id}: discard_last needs a waste on the deck")
        ctx.tips_on(chans, f"evening out column {cols[-1]}")
        ctx.move(plate, cols[-1], ctx.trash, None, t, chans, f"from column {cols[-1]} to waste", part="transfers")
        ctx.tips_off(chans)

    what = p.get("reagent") or ctx.reagent(sample)
    for k, col in enumerate(cols, start=1):
        last = col == cols[-1] and not p["discard_last"]
        ctx.expect(kind="fraction", where=_where(plate, col, chans), reagent=what, value=factor ** -k,
                   why=f"column {col} is the sample at 1:{factor ** k:,.6g} (step {k} of 1:{factor:g})")
        ctx.expect(kind="volume", where=_where(plate, col, chans), volume_ul=total if last else d,
                   why=f"column {col} holds {total if last else d:g} uL after its transfer out")


def _wash(ctx: Context, p: Dict[str, Any]) -> None:
    plate, chans = p["plate"], p["channels"]
    waste = p.get("waste") or ctx.trash
    for cycle in range(1, p["cycles"] + 1):
        ctx.tips_on(chans, f"wash {cycle}: {ctx.reagent(p['buffer'])}")
        for col in p["columns"]:
            ctx.move(p["buffer"], None, plate, col, p["volume_ul"], chans, ctx.reagent(p["buffer"]), part="add")
        ctx.tips_off(chans)
        for col in p["columns"]:
            ctx.tips_on(chans, f"wash {cycle}: emptying column {col}")
            ctx.add({"action": "empty", "labware": plate, "column": col, "volume_ul": 0, "channels": chans,
                     "waste": waste, "description": f"Wash {cycle}: empty column {col} into waste"}, part="remove")
            ctx.tips_off(chans)
    for col in p["columns"]:
        ctx.expect(kind="volume", where=_where(plate, col, chans), volume_ul=0,
                   why=f"column {col} is empty after {p['cycles']} wash(es)")


def _device(action: str) -> Callable[[Context, Dict[str, Any]], None]:
    def expand(ctx: Context, p: Dict[str, Any]) -> None:
        step = {"action": action, "labware": p["labware"], "volume_ul": 0, "channels": [0],
                "duration_s": p["duration_s"], "description": p.get("description") or action}
        for k in ("temperature_c", "speed_rpm"):
            if p.get(k) is not None:
                step[k] = p[k]
        ctx.add(step)
    return expand


def _raw_steps(ctx: Context, p: Dict[str, Any]) -> None:
    """IR steps written out, for work no operation covers. They manage their own tips; the tip columns they pick up
    are taken out of the shared allocator so no operation picks them up again."""
    from pipeline.stage2_compiler import CompilationError, translate_step
    if ctx.mounted:
        ctx.tips_off(ALL_CHANNELS)
    for k, s in enumerate(p["steps"], start=1):
        if not isinstance(s, dict):
            raise OperationError(f"{ctx.op_id} (steps): step {k} is not an object")
        step = {key: v for key, v in s.items() if key not in ("step", "op")}
        step.setdefault("volume_ul", 0)
        step.setdefault("channels", [0])
        step.setdefault("description", f"{step.get('action')} {step.get('labware') or ''}".strip())
        try:
            translate_step({**step, "step": f"{ctx.op_id} step {k}"}, ctx.kinds)
        except CompilationError as e:
            raise OperationError(f"{ctx.op_id} (steps): {e}") from None
        if step["action"] == "tips_on":
            spot = (step["labware"], step.get("column"))
            if spot not in ctx.tip_queue:
                raise OperationError(f"{ctx.op_id} (steps): step {k} picks up {spot[0]} column {spot[1]}, which an "
                                     "earlier step already used")
            ctx.tip_queue.remove(spot)
        # A raw step's own "sop" tag is kept; an untagged one takes the operation's.
        own_tag = "sop" in step or step["action"] in ("tips_on", "tips_off")
        ctx.add(step, part=None if own_tag else "")


def _manual(ctx: Context, p: Dict[str, Any]) -> None:
    if ctx.mounted:
        ctx.tips_off(ALL_CHANNELS)
    step = {"action": "manual", "labware": p.get("labware"), "volume_ul": 0, "channels": [0],
            "instruction": p["instruction"], "description": p.get("description") or p["instruction"][:60]}
    for k in ("duration_min", "empties"):
        if p.get(k) is not None:
            step[k] = p[k]
    ctx.add(step)


CHANNELS = Param("channels", "channels", False, ALL_CHANNELS, "channels to use, 0-7 (rows A-H)")
OPERATIONS: Dict[str, Operation] = {op.name: op for op in [
    Operation(
        "distribute", "One reagent from a container into each well of several plate columns, one tip set.",
        [Param("source", "labware", doc="the reagent's container", labware_kind=("container", "plate")),
         Param("source_column", "column", False, doc="when the source is a plate"),
         Param("dest", "labware", doc="the plate", labware_kind=("plate",)),
         Param("columns", "columns", doc="plate columns, 1-12"),
         Param("volume_ul", "volume", doc="uL into each well (the SOP's volume: never scaled)"),
         CHANNELS, Param("sop", "sop", False)],
        ["every well of every column gains volume_ul of the source reagent"], _distribute,
        {"op": "distribute", "source": "buffer_atl", "dest": "sample_plate", "columns": [1], "volume_ul": 180,
         "sop": "R2"}),
    Operation(
        "transfer", "Move a volume from one place to another (a well column, a container), optionally mixing.",
        [Param("source", "labware", labware_kind=("container", "plate")), Param("source_column", "column", False),
         Param("dest", "labware", labware_kind=("container", "plate", "trash")), Param("dest_column", "column", False),
         Param("volume_ul", "volume", doc="uL per channel"), CHANNELS,
         Param("new_tips", "bool", False, True, "fresh tips for this transfer (else the mounted ones)"),
         Param("mix_before", "object", False, None, "{cycles, volume_ul}: mix the source first"),
         Param("mix_after", "object", False, None, "{cycles, volume_ul}: mix the destination after"),
         Param("sop", "sop", False)],
        ["the destination gains volume_ul per channel"], _transfer,
        {"op": "transfer", "source": "lysate_plate", "source_column": 1, "dest": "column_plate", "dest_column": 1,
         "volume_ul": 200, "mix_after": {"cycles": 3, "volume_ul": 100}}),
    Operation(
        "mix", "Mix a plate column (or container) by aspirating and dispensing in place.",
        [Param("labware", "labware", labware_kind=("plate", "container")), Param("column", "column", False),
         Param("volume_ul", "volume"), Param("cycles", "number", False, 3), CHANNELS,
         Param("new_tips", "bool", False, False, "fresh tips (else the mounted ones; fresh if none are)"),
         Param("sop", "sop", False)],
        ["the volume in each well is unchanged"], _mix,
        {"op": "mix", "labware": "sample_plate", "column": 1, "volume_ul": 100, "cycles": 5, "sop": "R4"}),
    Operation(
        "serial_dilution",
        "A serial dilution down plate columns: diluent into every column, the sample into the first, then a fresh-tip "
        "transfer and mix from each column into the next. factor is total/transfer: '1 mL into 10 mL' is factor 11, "
        "'1:10' is factor 10 (ask the scientist which the SOP means).",
        [Param("sample", "labware", labware_kind=("container", "plate")), Param("sample_column", "column", False),
         Param("diluent", "labware", labware_kind=("container",)), Param("plate", "labware", labware_kind=("plate",)),
         Param("columns", "columns", doc="the series, in order"),
         Param("factor", "number", doc="dilution factor per step (total volume / transfer volume)"),
         Param("well_volume_ul", "volume", doc="uL in a well once the transfer is added (diluent + transfer)"),
         Param("mix_cycles", "number", False, 3), Param("mix_volume_ul", "volume", False, None,
                                                        "default half the well volume"),
         Param("discard_last", "bool", False, True, "take the transfer volume out of the last column so every column "
                                                    "ends with the same volume"),
         Param("reagent", "text", False, None, "the reagent name the fractions are of (default: the sample's)"),
         CHANNELS, Param("sop", "sop", False)],
        ["column k holds the sample at factor^-k of the stock",
         "every column ends with well_volume_ul - transfer (the last too, unless discard_last is false)"],
        _serial_dilution,
        {"op": "serial_dilution", "sample": "culture", "diluent": "saline", "plate": "dilution_plate",
         "columns": [1, 2, 3, 4, 5, 6], "factor": 10, "well_volume_ul": 100,
         "sop": {"diluent": "R1", "sample": "R2", "transfers": "R3"}},
        sop_parts=("diluent", "sample", "transfers")),
    Operation(
        "wash", "Add a wash buffer to plate columns, then empty them into waste; repeated `cycles` times.",
        [Param("plate", "labware", labware_kind=("plate",)), Param("columns", "columns"),
         Param("buffer", "labware", labware_kind=("container",)), Param("volume_ul", "volume"),
         Param("cycles", "number", False, 1), Param("waste", "labware", False, None, labware_kind=("trash", "container")),
         CHANNELS, Param("sop", "sop", False)],
        ["every washed column is empty at the end"], _wash,
        {"op": "wash", "plate": "bead_plate", "columns": [1], "buffer": "wash_buffer", "volume_ul": 200, "cycles": 2},
        sop_parts=("add", "remove")),
    Operation(
        "incubate", "Hold a plate on a heater-shaker at a temperature (or room temperature) for a time.",
        [Param("labware", "labware", labware_kind=("plate",)), Param("duration_s", "number"),
         Param("temperature_c", "number", False), Param("description", "text", False), Param("sop", "sop", False)],
        ["the device holds the SOP's temperature for the SOP's time (compared with the SOP for review)"],
        _device("incubate"), {"op": "incubate", "labware": "sample_plate", "duration_s": 1800, "temperature_c": 56}),
    Operation(
        "shake", "Shake a plate on a heater-shaker at a speed for a time.",
        [Param("labware", "labware", labware_kind=("plate",)), Param("duration_s", "number"),
         Param("speed_rpm", "number"), Param("temperature_c", "number", False), Param("description", "text", False),
         Param("sop", "sop", False)],
        ["the device shakes at the SOP's speed for the SOP's time (compared with the SOP for review)"],
        _device("shake"), {"op": "shake", "labware": "sample_plate", "duration_s": 15, "speed_rpm": 1000}),
    Operation(
        "manual", "A step the operator does by hand (centrifuge, vortex, move labware); the robot waits.",
        [Param("instruction", "text", doc="what the operator does, with the SOP's numbers"),
         Param("labware", "labware", doc="the labware the operator handles (every step names one)"),
         Param("duration_min", "number", False),
         Param("empties", "object", False, None, "[{labware, column, channels}] wells it leaves empty"),
         Param("description", "text", False), Param("sop", "sop", False)],
        ["the instruction carries the SOP's numbers (compared with the SOP for review)"], _manual,
        {"op": "manual", "instruction": "Centrifuge the column plate at 6000 x g for 1 min", "sop": "R7"}),
    Operation(
        "steps", "IR steps written out, for work no other operation covers. They handle their own tips (a tip column "
        "an operation already used cannot be picked up again).",
        [Param("steps", "object", doc="IR steps: {action, labware, column, volume_ul, channels, description, sop}"),
         Param("sop", "sop", False, None, "a tag for the steps that carry none of their own")],
        ["none beyond what the steps' own tags say (compared with the SOP for review)"], _raw_steps,
        {"op": "steps", "steps": [{"action": "aspirate", "labware": "lysate_plate", "column": 1, "volume_ul": 50,
                                   "channels": [0, 1, 2, 3, 4, 5, 6, 7], "description": "..."}]}),
]}

# Operations that need a device on the deck (a heater-shaker), or the `empty` action that comes with one.
NEEDS_DEVICES = ("incubate", "shake", "wash")


# --- public API ------------------------------------------------------------------------------------------------------

def list_operations() -> List[Dict[str, str]]:
    return [{"op": op.name, "summary": op.summary} for op in OPERATIONS.values()]


def describe_operation(name: str) -> Dict[str, Any]:
    op = OPERATIONS.get(name)
    if op is None:
        raise OperationError(f"unknown operation '{name}'; known: {', '.join(OPERATIONS)}")
    params = []
    for p in op.params:
        d = {"name": p.name, "type": p.kind, "required": p.required, "doc": p.doc}
        if not p.required and p.default is not None:
            d["default"] = p.default
        if p.labware_kind:
            d["labware_kind"] = list(p.labware_kind)
        params.append(d)
    out = {"op": op.name, "summary": op.summary, "params": params, "invariants": op.invariants, "example": op.example}
    if op.sop_parts:
        out["sop_parts"] = (f"sop may be one requirement for every step, or {{part: requirement}} with parts "
                            f"{', '.join(op.sop_parts)}")
    return out


def _check(op: Operation, call: Dict[str, Any], kinds: Dict[str, str], oid: str) -> Dict[str, Any]:
    # Every operation may carry a "description" (a drafter writes one as it would on a step); operations that make
    # one step use it as that step's description, the others keep it in the IR's "operations" for review.
    known = {p.name for p in op.params} | {"op", "id", "description"}
    if unknown := sorted(set(call) - known):
        raise OperationError(f"{oid} ({op.name}): unknown parameter(s) {unknown}; it takes "
                             f"{', '.join(p.name for p in op.params)}")
    out: Dict[str, Any] = {}
    for p in op.params:
        v = call.get(p.name, copy.deepcopy(p.default))
        if v is None:
            if p.required:
                raise OperationError(f"{oid} ({op.name}): '{p.name}' is required ({p.doc or p.kind})")
            out[p.name] = None
            continue
        bad = f"{oid} ({op.name}): '{p.name}'"
        if p.kind == "labware":
            if v not in kinds:
                raise OperationError(f"{bad} names '{v}', which is not on the deck")
            if p.labware_kind and kinds[v] not in p.labware_kind:
                raise OperationError(f"{bad} must be a {' or '.join(p.labware_kind)}; '{v}' is a {kinds[v]}")
        elif p.kind == "column":
            if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 12:
                raise OperationError(f"{bad} must be a plate column 1-12, got {v!r}")
        elif p.kind == "columns":
            if not isinstance(v, list) or not v or any(not isinstance(c, int) or not 1 <= c <= 12 for c in v):
                raise OperationError(f"{bad} must be a list of plate columns 1-12, got {v!r}")
        elif p.kind in ("volume", "number"):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0 or (p.kind == "volume" and v == 0):
                raise OperationError(f"{bad} must be a {'positive ' if p.kind == 'volume' else ''}number, got {v!r}")
        elif p.kind == "channels":
            if not isinstance(v, list) or not v or len(set(v)) != len(v) or any(
                    not isinstance(c, int) or not 0 <= c <= 7 for c in v):
                raise OperationError(f"{bad} must be distinct channels 0-7, got {v!r}")
        elif p.kind == "bool" and not isinstance(v, bool):
            raise OperationError(f"{bad} must be true or false, got {v!r}")
        elif p.kind == "sop":
            # As on a step: one requirement id, or a list of them when the work carries out several.
            def is_tag(x: Any) -> bool:
                return isinstance(x, str) or (isinstance(x, list) and bool(x) and all(isinstance(t, str) for t in x))
            if isinstance(v, dict):
                if bad_parts := sorted(set(v) - set(op.sop_parts)):
                    raise OperationError(f"{bad} names part(s) {bad_parts}; {op.name} has "
                                         f"{', '.join(op.sop_parts) or 'no parts: give one requirement'}")
                if not all(is_tag(t) for t in v.values()):
                    raise OperationError(f"{bad}: each part's tag is a requirement id or a list of them")
            elif not is_tag(v):
                raise OperationError(f"{bad} must be a requirement id (\"R3\"), a list of them (\"R1\", \"R2\"), "
                                     "or {part: id}")
        out[p.name] = v
    return out


def prompt_text(names: Optional[List[str]] = None) -> str:
    """The operations as a drafter reads them: one block each, its parameters (required first) and what it
    guarantees."""
    out = []
    for name in names or list(OPERATIONS):
        op = OPERATIONS[name]
        params = []
        for p in sorted(op.params, key=lambda p: not p.required):
            if p.name == "sop":
                continue
            bits = [p.kind] + (["optional"] if not p.required else []) + (
                [f"default {json.dumps(p.default)}"] if not p.required and p.default not in (None, ALL_CHANNELS) else [])
            params.append(f"{p.name} ({', '.join(bits)}{': ' + p.doc if p.doc else ''})")
        sop = (f"; \"sop\": a requirement id, or {{{', '.join(repr(x) for x in op.sop_parts)}: id}} per part"
               if op.sop_parts else "; \"sop\": the requirement id it carries out (a list if several)")
        out.append(f"- {op.name}: {op.summary}\n  params: {'; '.join(params)}{sop}\n"
                   f"  guarantees: {'; '.join(op.invariants)}")
    return "\n".join(out)


def is_operations_plan(plan: Dict[str, Any]) -> bool:
    return isinstance(plan.get("operations"), list) and not plan.get("steps")


def check_calls(plan: Dict[str, Any], kinds: Dict[str, str], allowed: Optional[Tuple[str, ...]] = None) -> List[str]:
    """Problems with a plan's operation calls that need no deck: unknown operations, and parameters that are missing,
    of the wrong type, or name labware the plan does not list or of the wrong kind. `kinds` maps each labware name to
    its deck kind (plate, container, tip_rack, trash)."""
    calls = plan.get("operations")
    if not isinstance(calls, list) or not calls:
        return ["'operations' must be a non-empty list of {\"op\": name, ...}"]
    errors = []
    for i, call in enumerate(calls, start=1):
        if not isinstance(call, dict) or call.get("op") not in OPERATIONS:
            errors.append(f"operation {i}: 'op' must be one of {', '.join(allowed or OPERATIONS)}, got "
                          f"{(call or {}).get('op') if isinstance(call, dict) else call!r}")
            continue
        if allowed is not None and call["op"] not in allowed:
            errors.append(f"operation {i}: '{call['op']}' needs a device this deck does not have; use "
                          f"{', '.join(allowed)}")
            continue
        try:
            _check(OPERATIONS[call["op"]], call, kinds, str(call.get("id") or f"O{i}"))
        except OperationError as e:
            errors.append(str(e))
    return errors[:10]


def build(plan: Dict[str, Any], deck_config: Dict[str, Any]) -> Dict[str, Any]:
    """A plan written as operations -> a protocol IR. The plan is an IR without "steps" and with "operations": a list
    of {"op": name, ...params} (an "id" is given if missing: O1, O2, ...), and optionally "tips" ([{"rack", "columns"}],
    default every tip rack on the deck, column 1 first) and "max_tip_ul". The IR gets the steps (each tagged with its
    "op"), "operations" (each call with "ir_steps": the first and last step it became) and "expectations" (what
    pipeline/outcomes.py checks: the operations' own, plus any written by hand, which carry no "op").

    An IR built here can be built again from its own "operations" (a revision does): "ir_steps" is ignored on the way
    in, and the operations' old expectations are replaced."""
    calls = plan.get("operations")
    if not isinstance(calls, list) or not calls:
        raise OperationError("'operations' must be a non-empty list of {\"op\": name, ...}")
    ctx = Context(deck_config, plan)
    done = []
    for i, call in enumerate(calls, start=1):
        if not isinstance(call, dict) or call.get("op") not in OPERATIONS:
            raise OperationError(f"operation {i}: 'op' must be one of {', '.join(OPERATIONS)}, got "
                                 f"{(call or {}).get('op')!r}")
        call = {k: v for k, v in call.items() if k != "ir_steps"}
        op = OPERATIONS[call["op"]]
        oid = str(call.get("id") or f"O{i}")
        params = _check(op, call, ctx.kinds, oid)
        ctx.op_id, ctx.sop = oid, params.get("sop")
        first = len(ctx.steps)
        op.expand(ctx, params)
        done.append({"id": oid, "op": op.name, **{k: v for k, v in call.items() if k not in ("op", "id")},
                     "_first": first, "_last": len(ctx.steps) - 1})
    if ctx.mounted:
        ctx.tips_off(ALL_CHANNELS)
        done[-1]["_last"] = len(ctx.steps) - 1
    steps = ctx.steps
    for n, s in enumerate(steps, start=1):
        s["step"] = n
    operations = []
    for d in done:
        first, last = d.pop("_first"), d.pop("_last")
        d["ir_steps"] = [first + 1, last + 1] if last >= first else []
        operations.append(d)
    last_of = {o["id"]: (o["ir_steps"][-1] if o["ir_steps"] else None) for o in operations}
    first_of = {o["id"]: (o["ir_steps"][0] if o["ir_steps"] else None) for o in operations}
    expectations = [{**e, "at": {"after_step": last_of[e["op"]]}} for e in ctx.expectations]
    for e in expectations:
        if e["kind"] == "added":
            e["since"] = {"before_step": first_of[e["op"]]}
    by_hand = [e for e in plan.get("expectations") or [] if isinstance(e, dict) and not e.get("op")]
    protocol = {k: v for k, v in plan.items() if k not in ("operations", "steps")}
    protocol.update(steps=steps, operations=operations, expectations=expectations + by_hand)
    return protocol
