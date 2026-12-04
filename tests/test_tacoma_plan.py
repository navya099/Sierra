import os
from pathlib import Path

import ezdxf
import pytest

from alignment_reader import extract_with_stations
from combined_plan_profile.combined_plan_profile_v1_8a import build
from horizontal_design import HorizontalDesign
from plan_geometry import read_fl
from tacoma_plan import calculate_horizontal_plan


def test_tacoma_reproduces_existing_mainline(tmp_path):
    root = Path(__file__).resolve().parents[1]
    checkout = Path(os.environ.get('SIERRA_TACOMA_ROOT') or root.parent / 'Tacoma-NR').expanduser()
    if not checkout.is_dir():
        pytest.skip('Tacoma-NR checkout required')
    geometry = pytest.importorskip('shapely.geometry')
    pytest.importorskip('openpyxl')
    pytest.importorskip('xlwt')

    cad = root / 'assets/test/cad'
    source = cad / '본선평면선형.dxf'
    original = ezdxf.readfile(source)
    ip_line, = original.modelspace().query('LWPOLYLINE[layer=="IP라인"]')
    vertices = [tuple(map(float, xy)) for xy in ip_line.get_points('xy')]
    rows = tuple((east, north, 8000.0 if 0 < i < len(vertices) - 1 else 0.0)
                 for i, (east, north) in enumerate(vertices))
    design = HorizontalDesign(rows, design_speed=250, ballast='자갈도상', curve_types=((1, 'simplecurve'),))
    plan = calculate_horizontal_plan(design)

    legacy_line = geometry.LineString(read_fl(original)[0])
    calculated_line = geometry.LineString(plan.centerline)
    assert calculated_line.length == pytest.approx(legacy_line.length, rel=0, abs=0.001)
    assert calculated_line.hausdorff_distance(legacy_line) < 0.001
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
