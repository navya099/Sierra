"""Connect Tacoma's calculation and in-memory annotation writer to Sierra."""
from functools import lru_cache
from importlib import import_module
import os
from pathlib import Path
import sys

from alignment_reader import cross_turn
from horizontal_design import HorizontalDesign, HorizontalPlan


@lru_cache(maxsize=1)
def _engine_modules():
    default = Path(__file__).resolve().parent.parent / 'Tacoma-NR'
    checkout = Path(os.environ.get('SIERRA_TACOMA_ROOT') or default).expanduser().resolve()
    package = checkout / 'src' / 'railway_alignment'
    if not (package / 'service' / 'alignment_service.py').is_file():
        raise ValueError(f'Tacoma-NR을 찾을 수 없습니다. SIERRA_TACOMA_ROOT를 확인하세요: {checkout}')

    # This Tacoma revision imports through its checkout's src package.
    root = str(checkout)
    sys.path.insert(0, root)
    try:
        modules = [import_module(f'src.railway_alignment.{name}') for name in (
            'service.alignment_service', 'io.dxf_writer', 'core.math_util',
        )]
        if any(not Path(module.__file__).resolve().is_relative_to(package) for module in modules):
            raise ValueError(f'로드한 Tacoma 모듈이 지정한 체크아웃과 다릅니다: {checkout}')
        return modules
    except ImportError as exc:
        raise ValueError(f'Tacoma-NR의 의존성을 Sierra 실행 환경에 설치하세요: {exc}') from exc
    finally:
        sys.path.remove(root)


def calculate_horizontal_plan(design: HorizontalDesign) -> HorizontalPlan:
    service, writer, math_util = _engine_modules()
    inputs = service.AlignmentInput(
        raw_lines=[[str(value) for value in row] for row in design.ip_rows],
        start_sta=design.start_sta, unit=design.station_interval,
        design_speed=design.design_speed, ballast=design.ballast,
        type_overrides=dict(design.curve_types),
    )
    try:
        result = service.AlignmentService().calculate_only(inputs)
    except service.AlignmentServiceError as exc:
        raise ValueError(str(exc)) from exc
    errors = [f'IP {issue.ip_no} · {issue.message}' for issue in result.issues if issue.severity.value == 'error']
    if errors:
        raise ValueError('\n'.join(errors))
    plan = writer.DxfDocument()
    plan.build(result.polycurve, result.linestring, result.curves, result.station_groups, result.unit)

    vertices = writer.CoordTransform.linestring_to_math(result.linestring)
    ips = []
    for curve in result.curves:
        if curve.curve_type == 'straight':
            continue
        elements = ('SP', 'PC', 'CP', 'PS') if curve.curve_type == 'cubic' else ('BC', 'EC')
        stations = {name: getattr(curve, f'{name.lower()}_sta') for name in elements}
        start, end = stations[elements[0]], stations[elements[-1]]
        i = curve.ip_no
        direction, offset = cross_turn(*vertices[i-1:i+2])
        ips.append({
            'ip_no': i, 'curve_type': curve.curve_type, 'direction': direction,
            'band_offset_mm': offset, 'stations': stations,
            'curve_start_sta_m': start, 'curve_end_sta_m': end,
            'radius_m': curve.radius, 'ia': math_util.degrees_to_dms2(curve.ia_degree),
            'tl_m': curve.tl, 'cl_m': curve.cl,
        })
    return HorizontalPlan(
        plan.doc, {'ips': ips, 'ip_count': len(ips)}, result.start_sta,
        writer.CoordTransform.list_to_math(result.polycurve), plan.config.const_width,
    )
