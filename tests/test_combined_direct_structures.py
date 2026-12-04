from pathlib import Path

import ezdxf
from ezdxf.lldxf.encoding import decode_dxf_unicode
from ezdxf.math import Vec2, is_point_on_line_2d
import pytest

from bridge_girder import GirderSettings
from bridge_plan import BridgePlanSection
from bridge_plan_pier import PlanPierSettings
from combined_plan_profile.combined_plan_profile_v1_8a import build
from combined_plan_profile.plan_structure_renderer_b9 import PlanStructureSettings
from horizontal_design import HorizontalPlan
from station_markers import StationMarker
from structure_engine import StructureSegment
from structure_label import LabelSettings
from tunnel_profile import TunnelSettings


def test_combined_build_draws_in_memory_structures_and_curves(tmp_path, monkeypatch):
    def reject_file_bridge(*args, **kwargs):
        raise AssertionError('In-memory inputs must skip structure and curve file loaders')

    core = 'combined_plan_profile.combined_plan_profile_v1_8a'
    for loader in ('load_structures', 'load_drawing_settings', 'load_simple_vertical_curves'):
        monkeypatch.setattr(f'{core}.{loader}', reject_file_bridge)
    monkeypatch.setattr('combined_plan_profile.plan_structure_renderer_b9._load_plan_settings', reject_file_bridge)

    cad = Path(__file__).resolve().parents[1] / 'assets/test/cad'
    segments = (
        StructureSegment('BRIDGE', 100, 180, 15, 140, name='GUI Bridge'),
        StructureSegment('TUNNEL', 300, 450, 30, 375, name='GUI Tunnel'),
    )
    girder = GirderSettings(girder_length=50)
    tunnel = TunnelSettings(portal=None)
    plan_settings = PlanStructureSettings(
        bridge_nominal_span=girder.girder_length, bridge_section=BridgePlanSection(),
        pier=PlanPierSettings(), abutment_template=cad / '교대일반도.dxf',
        tunnel=tunnel, plan_label=None, label=LabelSettings(),
    )
    (output, start, end, _), = build(
        cad / '도각.dxf', cad / '본선평면선형.dxf', cad / 'converted_dxf.dxf', tmp_path,
        sheet_length=700, start_sta=0, end_sta=700, structures=segments,
        profile_structure_settings={
            'girder_settings': girder, 'tunnel_settings': tunnel, 'bridge_layer_colors': {'BRIDGE_GIRDER': 6},
        },
        plan_structure_settings=plan_settings, vertical_curve_station_lengths={207.0: 60.0},
    )

    assert (start, end) == (0, 700)
    doc = ezdxf.readfile(output)
    model = doc.modelspace()
    assert not doc.audit().has_errors
    assert len(model.query('LWPOLYLINE[layer=="BRIDGE_GIRDER"]')) == 2
    assert doc.layers.get('BRIDGE_GIRDER').dxf.color == 6
    layers = {entity.dxf.layer for entity in model}
    assert {'BRIDGE_GIRDER_PLAN', 'TUNNEL_BODY', 'TUNNEL_OUTER_PLAN', 'VERTICAL_CURVE_ORDINATE_TEXT'} <= layers
    assert not {'TUNNEL_PORTAL', 'TUNNEL_PORTAL_PLAN', 'STRUCTURE_LABEL_PLAN'} & layers
    assert list(tmp_path.iterdir()) == [output]


def test_combined_build_uses_in_memory_horizontal_plan(tmp_path, monkeypatch):
    cad = Path(__file__).resolve().parents[1] / 'assets/test/cad'
    plan_doc = ezdxf.new()
    curve = {
        'ip_no': 1, 'curve_type': 'simplecurve', 'direction': 'LEFT', 'band_offset_mm': 6.0,
        'stations': {'BC': 500.0, 'EC': 700.0}, 'curve_start_sta_m': 500.0, 'curve_end_sta_m': 700.0,
        'radius_m': 2000.0, 'ia': '5°', 'tl_m': 100.0, 'cl_m': 200.0,
    }
    plan = HorizontalPlan(plan_doc, {'ips': [curve], 'ip_count': 1}, 50.0, [(0, 0), (600, 0), (1200, 100)], 1.0)

    def reject_file_loader(*args, **kwargs):
        raise AssertionError('The drawing should receive curve data from the horizontal design')

    core = 'combined_plan_profile.combined_plan_profile_v1_8a'
    monkeypatch.setattr(f'{core}.extract_with_stations', reject_file_loader)
    monkeypatch.setattr(f'{core}.read_fl', reject_file_loader)
    (output, start, end, _), = build(
        cad / '도각.dxf', None, cad / 'converted_dxf.dxf', tmp_path,
        sheet_length=700, end_sta=750, horizontal_plan=plan,
    )

    assert (start, end) == (50, 750)
    doc = ezdxf.readfile(output)
    assert not doc.audit().has_errors
    assert doc.modelspace().query('LWPOLYLINE[layer=="ZPP_PLAN_CENTER"]')
    assert doc.modelspace().query('*[layer=="ALIGNMENT_CURVE"]')
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize('project_plan, horizontal_scale, vertical_scale', [(False, 1000, 400), (True, 5000, 1000)])
def test_combined_station_markers_follow_sheet_boundaries(tmp_path, project_plan, horizontal_scale, vertical_scale):
    cad = Path(__file__).resolve().parents[1] / 'assets/test/cad'
    source = cad / '본선평면선형.dxf'
    plan = None
    if project_plan:
        plan = HorizontalPlan(ezdxf.new(), {'ips': []}, 100.0, [(0, 0), (1800, 0)], 1.0)
        source = None

    outputs = build(
        cad / '도각.dxf', source, cad / 'converted_dxf.dxf', tmp_path,
        sheet_length=700, horizontal_scale=horizontal_scale, vertical_scale=vertical_scale,
        start_sta=100, end_sta=1500, horizontal_plan=plan,
        station_markers=tuple(StationMarker(name, sta) for name, sta in (
            ('시점역', 100), ('중간역', 450.125), ('경계역', 800), ('종점역', 1500), ('범위밖', 1501),
        )),
    )

    expected = [
        ['시점역  0km100.00', '중간역  0km450.13'],
        ['경계역  0km800.00', '종점역  1km500.00'],
    ]
    assert len(outputs) == len(expected)
    for (output, *_), labels in zip(outputs, expected):
        doc = ezdxf.readfile(output)
        msp = doc.modelspace()
        assert not doc.audit().has_errors
        for layer, alignment_layer in (('PLAN_STATION_MARKER', 'ZPP_PLAN_CENTER'),
                                       ('PROFILE_STATION_MARKER', 'PLAN_PROFILE')):
            texts = msp.query(f'TEXT[layer=="{layer}"]')
            assert [decode_dxf_unicode(ent.dxf.text) for ent in texts] == labels
            assert all(ent.dxf.height == 2.5 * horizontal_scale / 1000 for ent in texts)
            circles = msp.query(f'CIRCLE[layer=="{layer}"]')
            assert len(circles) == len(labels)
            polylines = msp.query(f'LWPOLYLINE[layer=="{alignment_layer}"]')
            segments = []
            for line in polylines:
                vertices = [Vec2(xy) for xy in line.get_points('xy')]
                segments.extend(zip(vertices, vertices[1:]))
            for circle in circles:
                point = Vec2(circle.dxf.center)
                assert any(is_point_on_line_2d(point, a, b, ray=False, abs_tol=1e-7) for a, b in segments)
