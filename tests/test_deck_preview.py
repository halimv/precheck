"""Deck pictures for the chat (pipeline/deck_preview.py), and the guide opened on a folder's first setup."""

import json
import shutil
import struct
from pathlib import Path

import pytest

from pipeline import paths, tools, workfolder
from pipeline.deck import INSTRUMENT_DECK, ROOT, load_deck_config
from pipeline.deck_preview import deck_svg, find_chrome, svg_to_png, viewer_png

FIXTURES = Path(__file__).resolve().parent / "fixtures"
MAC = shutil.which("qlmanage") is not None and shutil.which("sips") is not None


def _png_size(path: Path):
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", head[16:24])


@pytest.fixture
def work(tmp_path, monkeypatch):
    """A working folder of its own, so the pictures are not written into the repo."""
    monkeypatch.setattr(paths, "WORK", tmp_path)
    monkeypatch.setattr(paths, "BUILD", tmp_path / "build")
    (tmp_path / "build").mkdir()
    return tmp_path


def test_the_lab_deck_is_drawn_with_every_labware_where_venus_has_it():
    svg, key = deck_svg(load_deck_config(str(ROOT / INSTRUMENT_DECK)), title="The lab's deck")
    where = {k["id"]: (k["carrier"], k["rails"], k["position"]) for k in key}
    # ahc_deck.lay: the plates at sites 3 and 4 of the plate carrier on rail 1, the tips at 1 and 2 on rail 7
    assert where == {"Cos_96_PCR_0001": ("PLT_CAR_L5_DWP", 1, 3), "Cos_96_PCR_0002": ("PLT_CAR_L5_DWP", 1, 4),
                     "STF_L_0001": ("TIP_CAR_480_A00", 7, 1), "STF_L_0002": ("TIP_CAR_480_A00", 7, 2)}
    assert all(k["status"] == "lab" for k in key)
    for text in ("PLT_CAR_L5_DWP", "TIP_CAR_480_A00", "waste", "The lab&#x27;s deck", "front of the instrument"):
        assert text in svg


def test_a_protocols_deck_says_what_the_protocol_does_with_each_labware():
    protocol = json.loads((FIXTURES / "serial_passing.json").read_text())
    deck = load_deck_config(str(FIXTURES / "serial_deck.json"))
    svg, key = deck_svg(deck, protocol)
    used = {s.get("labware") for s in protocol["steps"]}
    assert [k["n"] for k in key] == list(range(1, len(key) + 1))
    for k in key:  # an unused one can still be yellow: an assumption may be about it (deck_view)
        assert k["status"] != ("idle" if k["id"] in used else "used"), k
    assert any(k["status"] == "used" for k in key) and any(k["status"] == "idle" for k in key)
    assert "used by the protocol" in svg


@pytest.mark.skipif(not MAC, reason="qlmanage and sips are macOS's")
def test_the_png_keeps_the_drawings_shape(tmp_path):
    svg = tmp_path / "wide.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="500" viewBox="0 0 1000 500">'
                   '<rect width="1000" height="500" fill="#123456"/></svg>')
    png = svg_to_png(svg, tmp_path / "wide.png", width_px=800)
    assert png is not None and _png_size(png) == (800, 400)


@pytest.mark.skipif(not find_chrome(), reason="needs Chrome for the 3D viewer's picture")
def test_the_3d_viewer_is_pictured_in_headless_chrome(tmp_path):
    protocol = json.loads((FIXTURES / "serial_passing.json").read_text())
    deck = load_deck_config(str(FIXTURES / "serial_deck.json"))
    shot = viewer_png(protocol, deck, tmp_path / "viewer.png", width=800, height=500)
    assert _png_size(shot) == (1600, 1000)  # drawn at twice the pixels, like a retina screen


def test_the_tool_draws_the_lab_deck_when_given_no_protocol(work):
    answer = tools.call("deck_preview", {})
    assert answer["drawing_svg"] == "build/previews/lab_deck.svg"
    assert (work / answer["drawing_svg"]).exists()
    assert "viewer_png" not in answer  # the lab's deck before a draft is the drawing only
    assert "empty STAR deck" in answer["note"]
    assert all(Path(p).is_absolute() and Path(p).exists() for p in answer["show"])
    assert len(answer["key"]) == 4


def test_the_guide_opens_on_a_folders_first_setup_and_not_again(work, monkeypatch):
    monkeypatch.delenv("PRECHECK_NO_GUIDE", raising=False)
    opened = []
    first = workfolder.open_guide_once(opener=lambda url: opened.append(url) or True)
    assert opened == [workfolder.GUIDE_URL] and first.startswith("Opened")
    assert workfolder.open_guide_once(opener=lambda url: opened.append(url) or True) is None
    assert len(opened) == 1


def test_the_guide_is_not_opened_when_turned_off(work, monkeypatch):
    monkeypatch.setenv("PRECHECK_NO_GUIDE", "1")
    assert workfolder.open_guide_once(opener=lambda url: pytest.fail("opened")) is None
