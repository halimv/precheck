"""Labware AHC defines itself, built here the way AHC builds it, so a deck PreCheck checks in AHC mode is the deck AHC
loads.

AHC's Hamilton STARlet takes PyLabRobot's labware by factory name, except for the types in AHC's own
src/ahc/devices/hamilton/labware.py (`CARRIERS`). Each definition below is a copy of AHC's, with the AHC version it
was copied from. A new AHC type that PyLabRobot does not have needs an entry here before AHC mode can place it.
"""

from typing import Any, Callable, Dict

from pylabrobot.resources import Coordinate, ResourceHolder
from pylabrobot.resources.carrier import TroughCarrier, create_homogeneous_resources

AHC_VERSION = "0.10.0"  # github.com/xthomaswang/ahc, src/ahc/devices/hamilton/labware.py


def RGT_CAR_5R60_A00(name: str) -> TroughCarrier:
    """Hamilton's reagent carrier for 5 containers of 60 mL (53646-01), one track wide, as AHC defines it: five sites
    96 mm apart, each holding a `hamilton_1_trough_60mL_Vb` (19 x 90 mm) on the centre of Hamilton's site, 63.5 mm up.
    PyLabRobot has no model of it."""
    return TroughCarrier(
        name=name, size_x=22.5, size_y=497.0, size_z=93.0,
        sites=create_homogeneous_resources(
            klass=ResourceHolder, locations=[Coordinate(1.75, 6.45 + 96.0 * n, 63.5) for n in range(5)],
            resource_size_x=19.0, resource_size_y=90.0, name_prefix=name),
        model="RGT_CAR_5R60_A00")


FACTORIES: Dict[str, Callable[[str], Any]] = {"RGT_CAR_5R60_A00": RGT_CAR_5R60_A00}
