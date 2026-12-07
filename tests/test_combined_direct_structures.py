import json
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
from profile_presets.loader import load_preset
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


@pytest.mark.parametrize('project_plan, horizontal_scale, vertical_scale',
                         [(False, 1000, 400), (False, 5000, 1000), (True, 5000, 1000)])
def test_combined_station_markers_follow_sheet_boundaries(tmp_path, project_plan, horizontal_scale, vertical_scale):
    cad = Path(__file__).resolve().parents[1] / 'assets/test/cad'
    source = cad / '본선평면선형.dxf'
    plan = None
    start = 2400
    custom = None
    prefix = None
    preset = load_preset('cad', horizontal_scale, vertical_scale)
    dimensions = preset['layout']['annotations']['station_marker']
    if project_plan:
        plan = HorizontalPlan(ezdxf.new(), {'ips': []}, 100.0, [(0, 0), (350, 30), (870, -20), (1800, 0)], 1.0)
        source = None
        start = 100
    if horizontal_scale == 5000:
        prefix = '서기(현)'
        dimensions.update(radius=17, line_before=55, line_after=170, name_height=21, station_height=12,
                          text_offset=30, name_offset=10, station_offset=20)
        custom = tmp_path / 'custom.json'
        custom.write_text(json.dumps(preset), encoding='utf-8')

    outputs = build(
        cad / '도각.dxf', source, cad / 'converted_dxf.dxf', tmp_path,
        sheet_length=700, horizontal_scale=horizontal_scale, vertical_scale=vertical_scale,
        start_sta=start, end_sta=start + 1400, horizontal_plan=plan,
        structure_label_preset=custom, station_marker_prefix=prefix,
        station_markers=tuple(StationMarker(name, sta) for name, sta in (
            ('시점', start), ('중간정거장', start + 350.125), ('경계', start + 700),
            ('종점', start + 1400), ('범위밖', start + 1401),
        )),
    )

    expected = [
        [('시점정거장', '0km100.00'), ('중간정거장', '0km450.13')],
        [('경계정거장', '0km800.00'), ('종점정거장', '1km500.00')],
    ] if project_plan else [
        [('시점정거장', '2km400.00'), ('중간정거장', '2km750.13')],
        [('경계정거장', '3km100.00'), ('종점정거장', '3km800.00')],
    ]
    assert len(outputs) == len(expected)
    for (output, *_), labels in zip(outputs, expected):
        doc = ezdxf.readfile(output)
        msp = doc.modelspace()
        assert not doc.audit().has_errors
        for layer, alignment_layer in (('PLAN_STATION_MARKER', 'ZPP_PLAN_CENTER'),
                                       ('PROFILE_STATION_MARKER', 'PLAN_PROFILE')):
            texts = msp.query(f'TEXT[layer=="{layer}"]')
            assert [decode_dxf_unicode(ent.dxf.text) for ent in texts] == [
                text for name, station in labels for text in (name, f'{prefix or "STA."} {station}')
            ]
            circles = msp.query(f'CIRCLE[layer=="{layer}"]')
            lines = msp.query(f'LINE[layer=="{layer}"]')
            hatches = msp.query(f'HATCH[layer=="{layer}"]')
            assert len(circles) == len(lines) == len(hatches) == len(labels)
            polylines = msp.query(f'LWPOLYLINE[layer=="{alignment_layer}"]')
            segments = []
            for line in polylines:
                vertices = [Vec2(xy) for xy in line.get_points('xy')]
                segments.extend(zip(vertices, vertices[1:]))
            for i, (circle, axis, fill) in enumerate(zip(circles, lines, hatches)):
                point = Vec2(circle.dxf.center)
                start, end = Vec2(axis.dxf.start), Vec2(axis.dxf.end)
                direction = (end - start).normalize()
                side = Vec2(-direction.y, direction.x)
                assert circle.dxf.radius == pytest.approx(dimensions['radius'])
                assert tuple(point) == pytest.approx(tuple(start + direction * dimensions['line_before']))
                assert start.distance(end) == pytest.approx(dimensions['line_before'] + dimensions['line_after'])
                assert direction.y > 0
                assert fill.dxf.color == 1 and fill.dxf.solid_fill
                boundary, = fill.paths
                assert boundary.is_closed
                assert boundary.vertices[0] == pytest.approx((*tuple(point - direction * circle.dxf.radius), 1))
                assert boundary.vertices[1] == pytest.approx((*tuple(point + direction * circle.dxf.radius), 0))
                name, station = texts[2*i:2*i+2]
                assert name.dxf.height == pytest.approx(dimensions['name_height'])
                assert station.dxf.height == pytest.approx(dimensions['station_height'])
                for label, offset in ((name, dimensions['name_offset']), (station, -dimensions['station_offset'])):
                    assert label.dxf.rotation == pytest.approx(direction.angle_deg)
                    shift = Vec2(label.get_placement()[1]) - point
                    assert shift.dot(direction) == pytest.approx(dimensions['text_offset'])
                    assert shift.dot(side) == pytest.approx(offset)
                touches = [(a, b) for a, b in segments if is_point_on_line_2d(start, a, b, ray=False, abs_tol=1e-7)]
                assert touches
                if layer == 'PLAN_STATION_MARKER':
                    assert any(abs(direction.dot((b - a).normalize())) < 1e-7 for a, b in touches)
                else:
                    assert direction.angle_deg == pytest.approx(90)
            if project_plan and layer == 'PLAN_STATION_MARKER' and labels[0][0] == '시점정거장':
                assert texts[2].dxf.rotation != pytest.approx(90)
