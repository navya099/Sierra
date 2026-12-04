
"""REG2-R5-A-2-2: Elevation Pole preset integration tests."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from combined_plan_profile.combined_plan_profile_v1_8a import build
from profile_presets.loader import load_preset, validate_preset
from profile_presets.elevation_pole_style import (
    elevation_pole_style_from_preset,
)
from test_reg2_r5_a2_dxf_audit import audit


@pytest.mark.parametrize(
    "hscale,vscale,width,stripe,interval_m",
    [
        (1000, 400, 2.5, 10.0, 10.0),
        (5000, 1000, 12.5, 50.0, 50.0),
    ],
)
def test_builtin_elevation_pole(
    hscale, vscale, width, stripe, interval_m
):
    preset = load_preset("cad", hscale, vscale)
    style = elevation_pole_style_from_preset(preset)

    assert style is not None
    assert style.enabled is True
    assert style.solid.width == width
    assert style.solid.stripe_height == stripe
    assert style.labels.interval_m == interval_m


@pytest.mark.parametrize(
    "hscale,vscale",
    [(1000, 400), (5000, 1000)],
)
def test_legacy_preset_still_valid(hscale, vscale):
    preset = load_preset("cad", hscale, vscale)
    old_preset = deepcopy(preset)

    del old_preset["layout"]["annotations"]["elevation_pole"]

    assert validate_preset(old_preset) is True
    assert elevation_pole_style_from_preset(old_preset) is None


def test_invalid_elevation_pole_rejected():
    preset = load_preset("cad", 5000, 1000)
    broken = deepcopy(preset)

    pole = broken["layout"]["annotations"]["elevation_pole"]
    pole["solid"]["stripe_height"] = 0

    with pytest.raises(ValueError):
        validate_preset(broken)


def test_unknown_elevation_pole_field_rejected():
    preset = load_preset("cad", 1000, 400)
    broken = deepcopy(preset)

    pole = broken["layout"]["annotations"]["elevation_pole"]
    pole["unexpected"] = 123

    with pytest.raises(ValueError):
        validate_preset(broken)


@pytest.mark.parametrize(
    "hscale,vscale,sheet_length,datums,graph_datum_y",
    [(1000, 400, 700, [210], 220), (5000, 1000, 3500, [180, 230, 280, 330], 1000)],
)
def test_combined_pole_labels_agree_with_profile_coordinates(
    tmp_path, hscale, vscale, sheet_length, datums, graph_datum_y
):
    repo = Path(__file__).resolve().parents[1]
    cad = repo / "assets/test/cad"
    list(build(
        cad / "도각.dxf", cad / "본선평면선형.dxf", cad / "converted_dxf.dxf", tmp_path,
        sheet_length=sheet_length, horizontal_scale=hscale, vertical_scale=vscale,
        start_sta=0, end_sta=sheet_length,
    ))

    preset = repo / "profile_presets/cad" / f"h{hscale}_v{vscale}.json"
    assert audit(tmp_path / "종평면도(1).dxf", preset,
                 pole_datums=datums, graph_datum_y=graph_datum_y) == 0


@pytest.mark.parametrize("hscale,vscale,sheet_length", [(1000, 400, 700), (5000, 1000, 3500)])
def test_combined_drawing_uses_custom_pole_note_height(tmp_path, hscale, vscale, sheet_length):
    preset = load_preset("cad", hscale, vscale)
    preset["layout"]["annotations"]["elevation_pole"]["note"]["text_height"] = 6.5
    preset_path = tmp_path / "custom.json"
    preset_path.write_text(json.dumps(preset), encoding="utf-8")

    cad = Path(__file__).resolve().parents[1] / "assets/test/cad"
    list(build(
        cad / "도각.dxf", cad / "본선평면선형.dxf", cad / "converted_dxf.dxf", tmp_path,
        sheet_length=sheet_length, horizontal_scale=hscale, vertical_scale=vscale,
        start_sta=0, end_sta=sheet_length, structure_label_preset=preset_path,
    ))

    assert audit(tmp_path / "종평면도(1).dxf", preset_path) == 0
