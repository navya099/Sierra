import math
from pathlib import Path

import ezdxf
import pytest

from alignment_reader import extract_with_stations
from combined_plan_profile.combined_plan_profile_v1_8a import build
from horizontal_alignment.cant import calculate_parameters
from horizontal_alignment.curve import calculate_curve
from horizontal_alignment.math_util import calculate_angles
from horizontal_design import HorizontalDesign
from horizontal_plan import calculate_horizontal_plan
from plan_geometry import measure_centerline, position_at, read_fl


def test_internal_alignment_reproduces_existing_mainline(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv('SIERRA_TACOMA_ROOT', str(tmp_path / 'missing'))

    cad = root / 'assets/test/cad'
    source = cad / '본선평면선형.dxf'
    original = ezdxf.readfile(source)
    ip_line, = original.modelspace().query('LWPOLYLINE[layer=="IP라인"]')
    vertices = [tuple(map(float, xy)) for xy in ip_line.get_points('xy')]
    rows = tuple((east, north, 8000.0 if 0 < i < len(vertices) - 1 else 0.0)
                 for i, (east, north) in enumerate(vertices))
    design = HorizontalDesign(rows, design_speed=250, ballast='자갈도상', curve_types=((1, 'simplecurve'),))
    plan = calculate_horizontal_plan(design)
    civil = [(north, east) for east, north in vertices]
    radii = [radius for _, _, radius in rows[1:-1]]
    _, curves, _ = calculate_curve(civil, radii, calculate_angles(civil), calculate_parameters(radii),
                                   type_overrides=dict(design.curve_types))
    for curve in curves:
        if curve.curve_type != 'cubic':
            continue
        sign = math.copysign(1, math.remainder(curve.h2 - curve.h1, 360))
        turn = sign * math.degrees(curve.theta_pc)
        for element, bearing in (
            ('sp', curve.h1), ('pc', curve.h1 + turn),
            ('cp', curve.h2 - turn), ('ps', curve.h2),
        ):
            sta = getattr(curve, f'{element}_sta')
            point = plan.axis.point_at(sta)
            assert (point.x, point.y) == pytest.approx(getattr(curve, f'{element}_xy')[::-1], abs=1e-6, rel=0)
            angle = plan.axis.tangent_at(sta)
            assert math.remainder(angle - math.radians(90 - bearing), math.tau) == pytest.approx(0, abs=1e-8)

    legacy_points, legacy_stations = read_fl(original)
    points, stations = measure_centerline(plan.centerline)
    assert stations[-1] == pytest.approx(legacy_stations[-1], rel=0, abs=0.001)
    limit = min(legacy_stations[-1], stations[-1])
    for sta in set(legacy_stations) | set(stations):
        assert position_at(min(sta, limit), points, stations) == pytest.approx(
            position_at(min(sta, limit), legacy_points, legacy_stations), rel=0, abs=0.001,
        )
    legacy_curves = extract_with_stations(source)['ips']
    assert len(plan.alignment_data['ips']) == len(legacy_curves) == 6
    for calculated, legacy in zip(plan.alignment_data['ips'], legacy_curves):
        for key in ('ip_no', 'curve_type', 'direction', 'radius_m'):
            assert calculated[key] == legacy[key]
        assert calculated['stations'] == pytest.approx(legacy['stations'], rel=0, abs=0.005)

    (output, start, end, _), = build(
        cad / '도각.dxf', None, cad / 'converted_dxf.dxf', tmp_path,
        sheet_length=700, start_sta=2450, end_sta=3150, horizontal_plan=plan,
    )
    assert (start, end) == (2450, 3150)
    doc = ezdxf.readfile(output)
    assert not doc.audit().has_errors
    assert doc.modelspace().query('*[layer=="ALIGNMENT_CURVE"]')
    assert list(tmp_path.iterdir()) == [output]
