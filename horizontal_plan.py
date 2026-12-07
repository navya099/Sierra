"""Calculate and prepare the project’s horizontal plan for Sierra’s drawing engine."""

from dataclasses import replace

from myalignment.alignment import AlignmentBuilder
from myalignment.enum.spiraltype import SpiralType

from alignment_reader import cross_turn
from horizontal_alignment.cant import calculate_parameters
from horizontal_alignment.curve import calculate_curve
from horizontal_alignment.dxf_writer import CoordTransform, DxfDocument
from horizontal_alignment.math_util import calculate_angles, degrees_to_dms2
from horizontal_alignment.validator import Severity, validate_curves
from horizontal_design import HorizontalDesign, HorizontalPlan


def calculate_horizontal_plan(design: HorizontalDesign) -> HorizontalPlan:
    if len(design.ip_rows) < 3:
        raise ValueError('BP·EP를 포함해 평면선형에 좌표 3개 이상이 필요합니다.')

    # The engineering equations use northing/easting order. CAD uses easting/northing.
    ip_coords = [(north, east) for east, north, _ in design.ip_rows]
    radii = [row[2] for row in design.ip_rows[1:-1]]
    try:
        parameters = calculate_parameters(radii, design.design_speed, design.ballast)
        station_groups, curves, _ = calculate_curve(
            ip_coords, radii, calculate_angles(ip_coords), parameters,
            design.station_interval, design.start_sta, type_overrides=dict(design.curve_types),
        )
    except (ValueError, ArithmeticError) as exc:
        raise ValueError(f'평면선형 계산 실패: {exc}') from exc
    errors = [f'IP {issue.ip_no} · {issue.message}' for issue in validate_curves(curves)
              if issue.severity is Severity.ERROR]
    if errors:
        raise ValueError('\n'.join(errors))
    vertices = CoordTransform.list_to_math(ip_coords)
    # Preserve Sierra's cant-derived lengths and curve type selection at each IP.
    spiral_lengths = [0.0, *(curve.ps_sta - curve.cp_sta if curve.curve_type == 'cubic' else 0.0
                            for curve in curves), 0.0]
    axis = (AlignmentBuilder().with_pi_coords(vertices)
            .with_radii([None, *(radius or None for radius in radii), None])
            .with_spiral_lengths(entry=spiral_lengths, spiral_type=SpiralType.KoreanCubicLegacy)
            .with_start_station(design.start_sta).build())
    centerline = []
    for (rows,) in station_groups:
        for index, row in enumerate(rows):
            sta = row.sta
            if not axis.start_station - 1e-7 <= sta <= axis.end_station + 1e-7:
                raise ValueError(f'평면선형 계산 측점이 범위를 벗어났습니다: {sta:.3f}m')
            point = axis.point_at(min(axis.end_station, max(axis.start_station, sta)))
            coord = (point.y, point.x)
            rows[index] = replace(row, coord=coord)
            centerline.append(coord)
    plan = DxfDocument()
    plan.build(centerline, ip_coords, curves, station_groups)

    ips = []
    for curve in curves:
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
            'radius_m': curve.radius, 'ia': degrees_to_dms2(curve.ia_degree),
            'tl_m': curve.tl, 'cl_m': curve.cl,
        })
    return HorizontalPlan(
        plan.doc, {'ips': ips, 'ip_count': len(ips)}, design.start_sta,
        CoordTransform.list_to_math(centerline), plan.config.const_width, axis=axis,
    )
