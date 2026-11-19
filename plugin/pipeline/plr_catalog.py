"""PyLabRobot's own labware catalog and devices, and the targets a protocol is built for.

Three targets, each a deck to draft on and a catalog to fill it from:

- "plr" (the default): PreCheck alone, not limited by AHC. An empty STAR deck, filled from what PyLabRobot ships for
  the Hamilton STAR: every Hamilton tip rack, 96-well plate, trough and tube PyLabRobot has a model of, on Hamilton
  carriers PyLabRobot can place, and the devices PyLabRobot can run on the STAR's deck in simulation (`DEVICES`: the
  Hamilton Heater Shaker, which incubates, shakes and mixes a plate). A protocol checked this way is checked on a
  real STAR model with real labware geometry, but not on any particular lab's deck, and not yet on AHC's. Nothing
  is placed where it would stand above the height the channels travel at.
- "ahc": AHC mode. The same empty STAR deck, but only the carriers and labware AHC's STARlet accepts in a layout (its
  own list, `ahc_export.load_ahc_types`), under AHC's own names, with AHC's height rule (nothing may stand above the
  height the channels travel at), and no devices: AHC's STARlet has none. A protocol is written only when AHC would
  load its deck (pipeline/flow.py). Use it when the protocol is going to AHC's simulator, or to have every protocol
  meet AHC's constraints from the start.
- "lab": the lab's VENUS library, on the deck that is on its STARlet (pipeline/deck_builder.py).

Entries have the shape deck_builder's VENUS catalog has (`venus_type` is the PyLabRobot factory name, `build` is
"plr"), so the deck builder resolves needs from any of them the same way. Carriers say what their sites hold
(`holds`), since PyLabRobot's tip-carrier sites are smaller than the racks they take. A tube is offered once, on the
tube carrier whose sites fit it best (`carrier_factory`).

Not offered, because PyLabRobot cannot run it from the STAR's deck in simulation: a centrifuge. PyLabRobot models the
Agilent VSpin, but a plate reaches it through the iSWAP, and PyLabRobot's STAR device has no plate transfer for the
iSWAP yet. A spin stays a manual step.
"""

import functools
import inspect
import re
import warnings
from typing import Any, Dict, List, Optional, Tuple

RAIL_MM = 22.5
CARRIER_NAMES = re.compile(r"^(PLT_CAR|TIP_CAR|Trough_CAR|Tube_CAR|hamilton_tube_carrier)", re.IGNORECASE)
TIP_RACKS = re.compile(r"^hamilton_96_tiprack_", re.IGNORECASE)  # the STAR picks up Hamilton CO-RE tips only
CATEGORY = {"tip_rack": "Tip carriers", "plate": "Plate carriers", "reservoir": "Reagent carriers", "tube": "Tube carriers"}
TUBE_FIT_MM = (2.5, 1.5)  # a tube fits a site up to this much narrower, or this much wider (a sprung clip)


def _factories() -> List[Tuple[str, Any]]:
    import pylabrobot.resources as plr

    out = []
    for name in sorted(dir(plr)):
        fn = getattr(plr, name)
        if name.startswith("_") or not inspect.isfunction(fn):
            continue
        try:
            if list(inspect.signature(fn).parameters)[:1] != ["name"]:
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                out.append((name, fn(name="x")))
        except Exception:  # noqa: BLE001  factories that need more than a name are not deck labware
            continue
    return out


def _capacity(name: str, geometric: float) -> float:
    """A well's or container's volume: PyLabRobot's, from its geometry, but never more than the volume the product
    is sold as when its factory name says it ("eppendorf_96_wellplate_500ul_Vb": 500 uL, though the geometry holds
    more)."""
    m = re.search(r"(\d+(?:[._]\d+)?)\s*(ul|ml)(?![a-z])", name, re.IGNORECASE)
    if not m:
        return round(geometric, 1)
    nominal = float(m.group(1).replace("_", ".")) * (1000.0 if m.group(2).lower() == "ml" else 1.0)
    return round(min(geometric, nominal), 1)


def _pipettable(container: Any) -> bool:
    """Whether PyLabRobot can pipette into it: its STAR model places a tip from the cavity's bottom, which needs the
    container's floor thickness (`material_z_thickness`); without it every aspirate and dispense fails."""
    try:
        return container.material_z_thickness is not None
    except NotImplementedError:
        return False


def _entry(name: str, kind: str, resource: Any, **extra: Any) -> Dict[str, Any]:
    return {"venus_type": name, "venus_file": None, "category": extra.pop("category", ""), "kind": kind,
            "description": extra.pop("description", ""), "barcode": "", "part_number": None, "checked": True,
            "size": [round(resource.get_size_x(), 2), round(resource.get_size_y(), 2), round(resource.get_size_z(), 2)],
            "factory": name, "build": "plr", **extra}


@functools.lru_cache(maxsize=1)
def _catalog() -> Tuple[Dict[str, Any], ...]:
    from pylabrobot.resources import Plate, TipRack, Trough, Tube
    from pylabrobot.resources.carrier import PlateCarrier, TipCarrier, TroughCarrier, TubeCarrier

    from pipeline.setup_guide import nominal_tip_ul

    made = _factories()
    entries: List[Dict[str, Any]] = []
    tube_carriers = []
    for name, r in made:
        holds = next((k for cls, k in ((TipCarrier, "tip_rack"), (PlateCarrier, "plate"), (TroughCarrier, "reservoir"),
                                       (TubeCarrier, "tube")) if isinstance(r, cls)), None)
        if holds and CARRIER_NAMES.match(name):
            sites = [{"position": len(r.sites) - i, "dx": round(r.sites[i].get_size_x(), 2),
                      "dy": round(r.sites[i].get_size_y(), 2), "holds": holds} for i in sorted(r.sites)]  # front first
            entries.append(_entry(name, "carrier", r, category=CATEGORY[holds], sites=sites, holds=holds,
                                  tracks=max(1, round(r.get_size_x() / RAIL_MM)), label=None,
                                  description=f"PyLabRobot {CATEGORY[holds][:-1].lower()}, {len(sites)} sites"))
            if holds == "tube":
                tube_carriers.append(entries[-1])
        elif isinstance(r, TipRack) and TIP_RACKS.match(name):
            tip = r.get_item("A1").get_tip()
            entries.append(_entry(name, "tip_rack", r, tip_volume_ul=nominal_tip_ul(name, tip.maximal_volume),
                                  filter=bool(tip.has_filter), description="PyLabRobot Hamilton tip rack"))
        elif isinstance(r, Plate) and r.num_items == 96 and "lid" not in name.lower() and _pipettable(r.get_item("A1")):
            entries.append(_entry(name, "plate", r, capacity_ul=_capacity(name, r.get_item("A1").max_volume), rows=8,
                                  columns=12, description="PyLabRobot 96-well plate"))
        elif isinstance(r, Trough) and _pipettable(r):
            entries.append(_entry(name, "reservoir", r, capacity_ul=_capacity(name, r.max_volume), rows=1, columns=1,
                                  channels_at_once=max(1, min(8, int(r.get_size_y() // 9))),
                                  description="PyLabRobot trough"))
    for name, r in made:  # a tube, on the tube carrier whose sites fit it best
        if not isinstance(r, Tube) or not _pipettable(r):
            continue
        best: Optional[Tuple[float, Dict[str, Any]]] = None
        for c in tube_carriers:
            site = c["sites"][0]["dx"]
            if site - TUBE_FIT_MM[0] <= r.get_size_x() <= site + TUBE_FIT_MM[1]:
                gap = abs(site - r.get_size_x())
                if best is None or gap < best[0]:
                    best = (gap, c)
        if best:
            c = best[1]
            entries.append(_entry(name, "tube_rack", r, capacity_ul=_capacity(name, r.max_volume), rows=1, columns=1,
                                  carrier_factory=c["venus_type"], positions=len(c["sites"]), tracks=c["tracks"],
                                  description=f"PyLabRobot tube, in a {c['venus_type']}"))
    return tuple(entries)


def catalog() -> List[Dict[str, Any]]:
    """Every Hamilton carrier, tip rack, 96-well plate, trough and tube PyLabRobot has a model of."""
    return list(_catalog())


# --- devices: what PyLabRobot can run on the STAR's deck in simulation (target "plr") ---

# The Hamilton Heater Shaker as PyLabRobot documents it (resources/hamilton/mfx_carriers.py, MFX_CAR_P3_SHAKER:
# "Tested with hamilton heated shaker"), in landscape on the 7-track MFX_CAR_L4_SHAKER, four to a carrier. Its limits
# are the ones PyLabRobot's Hamilton backend asserts (legacy/heating_shaking/hamilton_backend.py).
HEATER_SHAKER = {"kind": "heater_shaker", "model": "Hamilton Heater Shaker", "size_mm": [146.2, 103.6, 74.11],
                 "child_location_mm": [10.0, 13.0, 74.24], "speed_rpm": [20, 2000], "max_temperature_c": 105}
DEVICE_CARRIER = {"factory": "MFX_CAR_L4_SHAKER", "tracks": 7, "sites": 4}
DEVICES = {"heater_shaker": HEATER_SHAKER}


# --- AHC mode: what AHC's STARlet accepts in a layout ---

def _too_tall(carrier_factory: str, slot: int, labware_factory: str) -> bool:
    """Whether labware on this carrier site stands above the height the channels travel at: AHC refuses it
    (`labware_too_high`, src/ahc/devices/hamilton/brand.py), where PyLabRobot only warns."""
    return _top_z(carrier_factory, slot, labware_factory) > _safe_height()


@functools.lru_cache(maxsize=None)
def _safe_height() -> float:
    import pylabrobot.resources as plr
    return float(plr.STARLetDeck().safe_deck_height)


@functools.lru_cache(maxsize=None)
def _top_z(carrier_factory: str, slot: int, labware_factory: str) -> float:
    import pylabrobot.resources as plr

    from pipeline.deck import factory_of
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        deck = plr.STARLetDeck()
        carrier = factory_of(carrier_factory)(name="c")
        labware = factory_of(labware_factory)(name="l")
        carrier[slot] = labware
        deck.assign_child_resource(carrier, rails=5)
        return float(labware.get_location_wrt(deck, z="top").z)


def too_tall(carrier: Dict[str, Any], slot: int, entry: Dict[str, Any]) -> bool:
    return _too_tall(carrier.get("factory") or carrier["venus_type"], slot, entry["factory"])


@functools.lru_cache(maxsize=None)
def too_tall_on_heater_shaker(labware_factory: str) -> bool:
    """Whether a plate on a Hamilton Heater Shaker (on its MFX carrier) stands above the channels' travel height."""
    import pylabrobot.resources as plr

    from pipeline.deck import _build_machine, factory_of
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        deck = plr.STARLetDeck()
        hs = _build_machine("hs", HEATER_SHAKER)
        carrier = factory_of(DEVICE_CARRIER["factory"])(name="c", modules={DEVICE_CARRIER["sites"] - 1: hs})
        plate = factory_of(labware_factory)(name="p")
        hs.assign_child_resource(plate)
        deck.assign_child_resource(carrier, rails=5)
        return float(plate.get_location_wrt(deck, z="top").z) > _safe_height()


def _ahc_carrier(name: str, factory: Any) -> Dict[str, Any]:
    from pylabrobot.resources.carrier import PlateCarrier, TipCarrier, TroughCarrier, TubeCarrier

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = factory(name="x")
    holds = next(k for cls, k in ((TipCarrier, "tip_rack"), (PlateCarrier, "plate"), (TroughCarrier, "reservoir"),
                                  (TubeCarrier, "tube")) if isinstance(r, cls))
    sites = [{"position": len(r.sites) - i, "dx": round(r.sites[i].get_size_x(), 2),
              "dy": round(r.sites[i].get_size_y(), 2), "holds": holds} for i in sorted(r.sites)]
    return _entry(name, "carrier", r, category=CATEGORY[holds], sites=sites, holds=holds,
                  tracks=max(1, round(r.get_size_x() / RAIL_MM)), label=None,
                  description=f"AHC {CATEGORY[holds][:-1].lower()}, {len(sites)} sites")


def ahc_catalog(ahc: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """What AHC's STARlet accepts in a layout (its carriers and labware lists), as catalog entries under AHC's own
    names (`venus_type`), built by PyLabRobot's factory of that name or, for the types AHC defines itself, by
    pipeline/ahc_labware.py. AHC matches names exactly, so the layout uses its spelling."""
    import pylabrobot.resources as plr

    from pipeline import ahc_labware
    from pipeline.ahc_export import load_ahc_types
    from pipeline.deck import ROOT

    ahc = ahc or load_ahc_types(ROOT)
    by_lower = {e["venus_type"].lower(): e for e in _catalog()}
    out: List[Dict[str, Any]] = []
    for name in ahc["carriers"]:
        if name in ahc_labware.FACTORIES:
            out.append({**_ahc_carrier(name, ahc_labware.FACTORIES[name]), "factory": name, "ahc": True})
        elif name.lower() in by_lower:
            out.append({**by_lower[name.lower()], "venus_type": name,
                        "factory": name if hasattr(plr, name) else by_lower[name.lower()]["factory"], "ahc": True})
    for name in ahc["labware"]:
        if name.lower() in by_lower:
            out.append({**by_lower[name.lower()], "venus_type": name,
                        "factory": name if hasattr(plr, name) else by_lower[name.lower()]["factory"], "ahc": True})
    return out


def site_fits(site: Dict[str, Any], entry: Dict[str, Any]) -> bool:
    """A PyLabRobot carrier's site takes labware of the kind it holds; a plate or trough must also match its
    footprint (tip racks sit over a smaller holder)."""
    want = {"tip_rack": "tip_rack", "plate": "plate", "reservoir": "reservoir"}.get(entry["kind"])
    if site.get("holds") != want:
        return False
    if want == "tip_rack":
        return True
    return abs(site["dx"] - entry["size"][0]) <= 2.0 and abs(site["dy"] - entry["size"][1]) <= 2.0


def base_deck(lab_deck: Dict[str, Any], target: str = "plr") -> Dict[str, Any]:
    """An empty STAR deck of the lab's instrument (its rails and tip waste, nothing on it). For "plr" (PreCheck
    alone) it is filled from PyLabRobot's catalog and devices; for "ahc" from what AHC accepts, on AHC's tracks. The
    deck config names its catalog, so revisions build from the same one."""
    trash = {lid: spec for lid, spec in lab_deck["labware"].items() if spec["kind"] == "trash"}
    deck = {"deck": lab_deck["deck"], "instrument": lab_deck.get("instrument"), "carriers": [], "labware": trash,
            "catalog": target}
    if target == "ahc":
        from pipeline.ahc_export import load_ahc_types
        from pipeline.deck import ROOT
        ahc = load_ahc_types(ROOT)
        return {**deck, "description": "An empty STAR deck in AHC mode: only the carriers and labware AHC's STARlet "
                                       "accepts, on its tracks, with no devices.",
                "source": {"catalog": "ahc", "accepted_types_from": ahc.get("source")}, "tracks": ahc["tracks"]}
    return {**deck, "description": "An empty STAR deck: PreCheck alone builds the protocol's deck from PyLabRobot's "
                                   "catalog and devices.",
            "source": {"catalog": "pylabrobot"}, "devices": sorted(DEVICES)}


# "plr": PreCheck alone, PyLabRobot's labware and devices (the default); "ahc": only what AHC accepts, written only when
# AHC would load it; "lab": the lab's VENUS labware on its STARlet.
TARGETS = ("plr", "ahc", "lab")
DEFAULT_TARGET = "plr"

# The change a protocol is revised with when it moves to AHC (`pipeline.py --to-ahc`, the demo's "Move it to AHC"):
# onto the AHC deck, with devices' work handed to the operator and nothing the SOP fixes changed.
TO_AHC = ("Move this protocol onto AHC's STARlet, ready for AHC's simulator. Use only the labware this deck offers (AHC's "
          "own list). Every step a device does here (incubate or shake on a heater-shaker) becomes a manual step that "
          "says the same temperature, speed and time, in the same place in the order. A tube becomes a well of a "
          "deep-well plate or a trough that holds the same volume. Keep every volume, every requirement and the order "
          "of the steps; change only the labware and what the labware forces. List each change in \"assumptions\".")


def starting_deck(deck_file: str, target: str = DEFAULT_TARGET, previous: Optional[Dict[str, Any]] = None,
                  keep_target: bool = True) -> Dict[str, Any]:
    """The deck a draft is built on: an empty STAR deck for "plr" and "ahc", or the lab's (the instrument's .lay,
    `deck_file`) for "lab". A revision keeps the target of the protocol it revises (`previous`), unless `keep_target`
    is False: moving a protocol to AHC (`--to-ahc`) revises it onto the AHC deck."""
    from pipeline.deck import ROOT, deck_config_for, load_deck_config

    if previous is not None and keep_target:
        try:
            target = target_of(deck_config_for(previous, ROOT))
        except Exception:  # noqa: BLE001  its deck file is gone: keep the target asked for
            pass
    if target not in TARGETS:
        raise ValueError(f"target must be one of {', '.join(TARGETS)}")
    lab = load_deck_config(str(ROOT / deck_file))
    return lab if target == "lab" else base_deck(lab, target)


def target_of(deck_config: Dict[str, Any]) -> str:
    return deck_config.get("catalog") if deck_config.get("catalog") in ("plr", "ahc") else "lab"
