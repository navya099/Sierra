"""Generate a separate 1:1 railway longitudinal-profile drawing.

Source DXF is strictly read-only. No sheet scaling or sheet splitting here.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from pathlib import Path
import math
import os

import ezdxf
from ezdxf.enums import TextEntityAlignment

from dxf_reader import extract_profile
from profile_calculator import PiecewiseLinear, read_ground_points, calculate_stations
from profile_layout import ProfileLayout
from profile_presets.loader import load_preset, load_preset_file, validate_preset
from profile_presets.runtime import to_drawing_preset
from profile_transform import ProfileTransform, DrawingMode
from profile_datum import DatumConfig, DatumSegment, plan_datum_segments
from alignment_band import draw_alignment_band
from station_marker_drawing import draw_station_marker
from combined_plan_profile.combined_plan_profile_v1_7_core import clip
from profile_presets.station_marker_style import station_marker_style_from_preset
from bridge_girder import GirderSettings, draw_bridge_girders
from bridge_abutment import draw_profile_abutments
from bridge_pier import PierSettings, draw_profile_piers
from structure_label import LabelSettings, ProfileLabelStyle, draw_structure_labels
from tunnel_profile import TunnelSettings, draw_tunnel_bodies
from tunnel_portal import draw_profile_portals
from tunnel_portal_custom import draw_custom_profile_portals
from profile_presets.elevation_pole_style import (
    DEFAULT_ELEVATION_POLE_NOTE_TEXT_HEIGHT,
    elevation_pole_style_from_preset,
)

@dataclass(frozen=True)
class DrawingOptions:
    station_interval: float = 20.0
    major_interval: float = 200.0
    band_interval: float = 20.0
    alignment_station_interval: float = 200.0  # 평면선형 밴드 측점 표기 간격(m)
    graph_bottom: float | None = None
    bottom_margin: float = 12.0
    band_row_height: float = 6.0
    label_column_width: float = 22.0
    text_height: float = 2.0
    include_alignment_placeholder: bool = True
    annotation_row_height: float = 6.0
    grade_decimals: int = 1
    distance_decimals: int = 2
    vip_circle_radius: float = 8.0
    vip_elevation_decimals: int = 2
    vertical_scale: float = 400.0  # 1:V, reference horizontal scale 1:1000
    horizontal_scale: float = 1000.0
    drawing_mode: DrawingMode = DrawingMode.REPORT  # legacy output remains default
    vertical_exaggeration_enabled: bool = True
    origin_x: float = 0.0
    origin_y: float = 0.0
    start_margin: float = 10.0  # output drawing units (mm)
    end_margin: float = 10.0    # output drawing units (mm)
    auto_datum: bool = True
    horizontal_alignment_dxf: str | None = None
    elevation_window_m: float = 60.0  # legacy compatibility; actual window derives from Y limits
    plot_lower_y: float = 150.0
    plot_upper_y: float = 250.0
    datum_step_m: float = 10.0
    datum_safety_margin_m: float = 5.0
    sheet_start_sta: float | None = None
    sheet_end_sta: float | None = None
    layout_preset: dict | None = None  # S3-D2: explicit opt-in; legacy output unchanged
    custom_preset_path: str | None = None  # S3-D9: explicit user JSON file
    elevation_pole_at_datum_breaks: bool = False
    elevation_pole_labels: bool = False
    elevation_pole_solid: bool = False

def _multiples(start: float, end: float, step: float) -> list[float]:
    if not math.isfinite(step) or step <= 0:
        raise ValueError('간격은 0보다 큰 유한한 수여야 합니다.')
    i0 = math.ceil((start - 1e-8) / step)
    i1 = math.floor((end + 1e-8) / step)
    return [i * step for i in range(i0, i1 + 1)]



def _layer(doc, name, color, lineweight):
    # R2-5C: Reuse an existing layer instead of recreating it.
    if name in doc.layers:
        return doc.layers.get(name)

    return doc.layers.new(
        name,
        dxfattribs={
            'color': color,
            'lineweight': lineweight,
        },
    )



def _text(msp, text, x, y, height, layer, rotation=0, align=TextEntityAlignment.MIDDLE_CENTER):
    entity = msp.add_text(str(text), dxfattribs={
        'layer': layer, 'height': height, 'rotation': rotation, 'style': 'KOREAN'
    })
    entity.set_placement((x, y), align=align)
    return entity


def _line(msp, x1, y1, x2, y2, layer):
    return msp.add_line((x1, y1), (x2, y2), dxfattribs={'layer': layer})


def _fmt_grade(value, decimals=1):
    # Conventional longitudinal-profile grade: 3.0 (unit: permille)
    return f'{value:.{decimals}f}' if value is not None else '—'


def _fmt_distance(metres: float) -> str:
    negative = metres < 0
    metres = abs(metres)
    # Round before dividing to avoid 1km1000.00 near a kilometre boundary.
    hundredths = int(round(metres * 100))
    km, remainder = divmod(hundredths, 100000)
    result = f'{km}km{remainder / 100:06.2f}'
    return '-' + result if negative else result


def create_profile_drawing(source_dxf: str | Path, output_dxf: str | Path,
                           options: DrawingOptions | None = None,
                           vertical_curve_lengths: dict[int, float] | None = None,
                           structures=None, girder_settings: GirderSettings | None = None,
                           pier_settings: PierSettings | None = None, bridge_layer_colors=None, label_settings: LabelSettings | None = None,
                           tunnel_settings: TunnelSettings | None = None,
                           target_doc=None,
                           structure_label_style: ProfileLabelStyle | None = None,
                           alignment_data: dict | None = None,
                           profile_ground_points=None,
                           profile_vip=None,
                           station_markers=(),
                           station_marker_prefix=None) -> dict:

    """Build final_result.dxf without ever modifying the source drawing."""
    options = options or DrawingOptions()
    preset = options.layout_preset
    marker_style = station_marker_style_from_preset(preset, options.horizontal_scale) if station_markers else None

    # REG2-R5-A-2-3: Read the v2 style before legacy translation.
    elevation_pole_style = (
        elevation_pole_style_from_preset(preset)
        if preset is not None
        else None
    )

    alignment_settings = None
    if preset is not None:
        validate_preset(preset, expected_mode=(options.drawing_mode.value if isinstance(options.drawing_mode, DrawingMode) else options.drawing_mode),
                        expected_scales=(options.horizontal_scale, options.vertical_scale))
        # S3-D6: one validated translation boundary for nested v2 presets.
        # All existing drawing code receives its established internal contract.
        preset = to_drawing_preset(preset)
        alignment_settings = preset.get('_s3d7_alignment')
        if structure_label_style is None:
            structure_label_style = ProfileLabelStyle.from_preset(preset.get('_s3d8_structure_label'))
        p = preset['layout']
        options = replace(options,
            origin_x=p['sheet']['origin_x'], origin_y=p['sheet']['origin_y'],
            start_margin=p['sheet']['start_margin'], end_margin=p['sheet']['end_margin'],
            plot_lower_y=p['profile']['plot_lower_y'], plot_upper_y=p['profile']['plot_upper_y'],
            datum_step_m=p['profile']['datum_step_m'],
            datum_safety_margin_m=p['profile']['datum_safety_margin_m'],
            vip_circle_radius=p['symbols']['vip_circle_radius'],
            annotation_row_height=p['text']['annotation_row_height'],
            station_interval=p['stations']['station_interval'],
            major_interval=p['stations']['major_interval'],
            band_interval=p['stations']['band_interval'],
            alignment_station_interval=p['stations']['alignment_station_interval'])

    # S3-D5.2: explicit absolute dimensions take precedence over legacy factors.
    # No scaling of engineering geometry or S3-C coordinate transforms.
    absolute = preset['layout'].get('absolute_dimensions') if preset else None
    if absolute and absolute['enabled']:
        from copy import deepcopy
        preset = deepcopy(preset)
        layout_cfg = preset['layout']
        for group in ('sheet', 'band', 'text'):
            layout_cfg[group].update(absolute[group])
        options = replace(options, annotation_row_height=layout_cfg['text']['annotation_row_height'])
        graph = absolute['profile']
        band_top = sum(layout_cfg['band'][k] for k in
                       ('alignment_height', 'ground_height', 'design_height', 'fill_height', 'cut_height'))
        lower = graph['plot_lower_y']
        if graph['use_placement_clearance']:
            lower = max(lower, band_top + graph['band_to_profile_gap']
                        + graph['reserved_structure_depth'] + graph['structure_clearance'])
        options = replace(options, plot_lower_y=lower,
                          plot_upper_y=lower + graph['plot_height'])
        layout_cfg['placement']['enabled'] = False
        layout_cfg['expansion']['enabled'] = False

    # S3-D5.3: annotation-only absolute dimensions, opt-in and isolated.
    # These are drawing-space offsets/heights, never station/elevation transforms.
    annotation_defaults = {
        'datum_label_dx': 11.0, 'datum_label_dy': 12.0,
        'datum_break_kink_dy': 3.0,
        'alignment_station_top_inset': 3.0,
        'vip_elevation_text_height': 2.4,
        'vip_caption_text_height': 2.4,
        'vip_caption_gap_factor': 0.6,
        'curve_ordinate_offset': 20.0,
        'curve_endpoint_text_offset': 10.0,
        'curve_endpoint_line_height': 26.0,
        'curve_text_height': 2.4,
        'vip_distance_text_offset': 2.0,
        'vip_distance_text_height': 2.4,
        'vip_arrow_half_height': 0.75,
        'vip_arrow_length': 1.25,
        'grade_text_height': 10.0,
        'distance_text_height': 5.0,
    }
    annotation_cfg = (preset or {}).get('layout', {}).get('annotations', {})
    annotation_dims = dict(annotation_defaults)
    if annotation_cfg.get('enabled', False):
        annotation_dims.update({k: v for k, v in annotation_cfg.items() if k != 'enabled'})

    # S3-D5: optional whole-layout expansion. Values are drawing-space dimensions,
    # independent of engineering station/elevation coordinate transforms.
    expansion = preset['layout'].get('expansion') if preset else None
    if expansion and expansion['enabled']:
        from copy import deepcopy
        preset = deepcopy(preset)  # never mutate the caller's preset
        layout_cfg = preset['layout']
        band_cfg = layout_cfg['band']
        text_cfg = layout_cfg['text']
        band_factor = expansion['band_height_factor']
        for key in ('alignment_height', 'ground_height', 'design_height',
                    'fill_height', 'cut_height', 'distance_rule_offset', 'grade_rule_offset'):
            band_cfg[key] *= band_factor
        layout_cfg['sheet']['label_column_width'] = expansion['label_column_width']
        for key in ('data_text_height', 'label_text_height', 'datum_text_height',
                    'vip_text_height', 'annotation_row_height'):
            text_cfg[key] *= expansion['text_height_factor']
        options = replace(options, annotation_row_height=text_cfg['annotation_row_height'])
        # Expansion drives graph height and upper limit together; it never scales
        # the actual profile ordinates (those belong to ProfileTransform).
        profile_cfg = layout_cfg['profile']
        lower = profile_cfg['plot_lower_y']
        if expansion['use_placement_clearance']:
            placement_cfg = layout_cfg['placement']
            band_top = sum(band_cfg[k] for k in ('alignment_height','ground_height',
                                                  'design_height','fill_height','cut_height'))
            lower = max(lower, band_top + placement_cfg['band_to_profile_gap']
                        + placement_cfg['reserved_structure_depth']
                        + placement_cfg['structure_clearance'])
        options = replace(options, plot_lower_y=lower,
                          plot_upper_y=lower + expansion['profile_plot_height'])
        # S3-D3 placement must not apply a second time after S3-D5 expansion.
        layout_cfg['placement']['enabled'] = False

    # S3-D3: opt-in placement. Baseline presets keep exact historical coordinates.
    placement = preset['layout'].get('placement') if preset else None
    if placement and placement['enabled']:
        band_top = sum(preset['layout']['band'][k] for k in
                       ('alignment_height', 'ground_height', 'design_height', 'fill_height', 'cut_height'))
        required_lower = (band_top + placement['band_to_profile_gap']
                          + placement['reserved_structure_depth']
                          + placement['structure_clearance'])
        lower = max(options.plot_lower_y, required_lower)
        upper = max(options.plot_upper_y, lower + placement['profile_plot_height'])
        options = replace(options, plot_lower_y=lower, plot_upper_y=upper)

    source = Path(source_dxf).resolve()
    output = Path(output_dxf).resolve()
    if source == output:
        raise ValueError('입력 DXF와 출력 DXF는 서로 달라야 합니다.')
    if not all(math.isfinite(v) and v > 0 for v in (options.vertical_scale, options.horizontal_scale)):
        raise ValueError('출력 축척은 양수여야 합니다.')
    if options.band_row_height <= 0 or options.text_height <= 0 or options.bottom_margin <= 0 or options.annotation_row_height <= 0 or options.vip_circle_radius <= 0:
        raise ValueError('밴드 높이, 문자 높이, 하단 여백은 양수여야 합니다.')
    if not all(math.isfinite(v) and v >= 0 for v in (options.start_margin, options.end_margin)):
        raise ValueError('좌우 마진은 0 이상의 유한한 수여야 합니다.')
    if options.station_interval <= 0 or options.major_interval <= 0 or options.band_interval <= 0:
        raise ValueError('그리드/밴드 간격은 양수여야 합니다.')

    #P4-A
    ground_points = (
        profile_ground_points
        if profile_ground_points is not None
        else read_ground_points(source)
    )

    vip = (
        profile_vip
        if profile_vip is not None
        else extract_profile(source)
    )
    plan_points = [(p.sta, p.elevation) for p in vip]
    raw_ground = PiecewiseLinear(ground_points)
    raw_plan = PiecewiseLinear(plan_points)
    vc_alignment = None
    if vertical_curve_lengths:
        from vertical_curve import VerticalAlignment
        vc_alignment = VerticalAlignment(plan_points, vertical_curve_lengths)
        # Include exact PVC/PVT and extrema, with dense parabolic vertices.
        stations = {s for s, _ in plan_points}
        for curve in vc_alignment.curves:
            stations.update((curve.pvc_sta, curve.pvt_sta))
            extreme = curve.extremum()
            if extreme:
                stations.add(extreme[0])
            count = max(1, math.ceil(curve.length / 2.0))
            stations.update(curve.pvc_sta + curve.length * j / count
                            for j in range(1, count))
        plan_render_points = [(s, vc_alignment.evaluate(s)[0]) for s in sorted(stations)]
        rendered_plan = PiecewiseLinear(plan_render_points)
    else:
        plan_render_points = plan_points
        rendered_plan = raw_plan
    ground = raw_ground
    plan = raw_plan
    start = max(ground.xs[0], plan.xs[0])
    end = min(ground.xs[-1], plan.xs[-1])
    if end <= start:
        raise ValueError('지반선과 계획 종단선의 공통 측점 범위가 없습니다.')
    full_start, full_end = start, end
    start = full_start if options.sheet_start_sta is None else options.sheet_start_sta
    end = full_end if options.sheet_end_sta is None else options.sheet_end_sta
    if not (math.isfinite(start) and math.isfinite(end) and full_start - 1e-7 <= start < end <= full_end + 1e-7):
        raise ValueError('분할 측점 범위가 원본 종단 범위를 벗어났습니다.')
    # Keep the complete alignment for calculations; clip only rendering/datum inputs.
    def sheet_vertices(points, fn):
        return ([(start, fn.at(start)[0])] +
                [(x, y) for x, y in points if start < x < end] +
                [(end, fn.at(end)[0])])
    sheet_ground = sheet_vertices(ground_points, raw_ground)
    sheet_plan = sheet_vertices(plan_render_points, rendered_plan)

    # A datum change affects profile geometry only, never the band or stationing.
    # Effective Y units/m must drive the datum window, not the raw V denominator.
    policy = ProfileTransform(horizontal_scale=options.horizontal_scale,
                              vertical_scale=options.vertical_scale,
                              mode=options.drawing_mode,
                              vertical_exaggeration_enabled=options.vertical_exaggeration_enabled)
    effective_vertical_scale = 1000.0 / policy.y_units_per_metre
    if preset is None:
        layout = ProfileLayout(origin_x=options.origin_x, origin_y=options.origin_y)
    else:
        sheet, band, txt = (preset['layout'][k] for k in ('sheet', 'band', 'text'))
        layout = ProfileLayout(
            origin_x=options.origin_x, origin_y=options.origin_y,
            label_column_width=sheet['label_column_width'],
            alignment_height=band['alignment_height'], ground_height=band['ground_height'],
            design_height=band['design_height'], fill_height=band['fill_height'],
            cut_height=band['cut_height'],
            distance_rule_offset=band['distance_rule_offset'],
            grade_rule_offset=band['grade_rule_offset'],
            data_text_height=txt['data_text_height'], label_text_height=txt['label_text_height'])
    graph_base_y = layout.origin_y + options.plot_lower_y
    if options.auto_datum and options.graph_bottom is not None:
        raise ValueError('자동 표고 기준과 수동 graph_bottom을 동시에 사용할 수 없습니다.')
    if options.auto_datum:
        datum_config = DatumConfig(
            horizontal_scale=options.horizontal_scale,
            vertical_scale=effective_vertical_scale,
            plot_lower_y=options.plot_lower_y,
            plot_upper_y=options.plot_upper_y,
            datum_step_m=options.datum_step_m,
            safety_margin_m=options.datum_safety_margin_m,
        )
        datum_segments = plan_datum_segments(sheet_ground, sheet_plan, datum_config)
    else:
        relevant = [start, end]
        relevant += [x for x, _ in sheet_ground if start < x < end]
        relevant += [x for x, _ in sheet_plan if start < x < end]
        lowest = min(min(ground.at(x)[0], rendered_plan.at(x)[0]) for x in relevant)
        graph_bottom = (lowest - options.bottom_margin if options.graph_bottom is None
                        else options.graph_bottom)
        if graph_bottom >= lowest:
            raise ValueError('수동 종단 기준 표고는 최저 표고보다 낮아야 합니다.')
        datum_segments = [DatumSegment(start, end, graph_bottom)]
    graph_bottom = datum_segments[0].datum_el

    transform = ProfileTransform(
        horizontal_scale=options.horizontal_scale,
        vertical_scale=options.vertical_scale,
        origin_x=layout.origin_x, origin_y=layout.origin_y,
        label_column_width=layout.label_column_width,
        start_margin=options.start_margin, plot_lower_y=options.plot_lower_y,
        mode=options.drawing_mode,
        vertical_exaggeration_enabled=options.vertical_exaggeration_enabled,
    )

    def display_el(el, datum_el):
        return transform.elevation_y(el, datum_el)

    def display_sta(sta):
        # Start/end margins are geometric whitespace, NOT extra railway stationing.
        return transform.station_x(sta, start)
    graph_bottom_y = graph_base_y
    data_left = layout.data_left_x  # left band/grade-rule boundary
    data_right = display_sta(end) + options.end_margin  # right boundary
    actual_start_x = display_sta(start)
    actual_end_x = display_sta(end)
    label_left = layout.origin_x
    grade_rule_y = layout.grade_rule_y
    distance_rule_y = layout.distance_rule_y
    top = layout.origin_y + layout.band_top
    bottom = layout.origin_y
    factor = transform.vertical_exaggeration

    doc = target_doc if target_doc is not None else ezdxf.new('R2010')

    if target_doc is None:
        doc.header['$INSUNITS'] = (
            6 if policy.mode is DrawingMode.CAD else 4
        )

    if 'KOREAN' not in doc.styles:
        doc.styles.new(
            'KOREAN',
            dxfattribs={'font': 'malgun.ttf'}
        )

    _layer(doc, 'GROUND_PROFILE', 8, 0)
    _layer(doc, 'PLAN_PROFILE', 1, 100)
    _layer(doc, 'GRID_MINOR', 8, 0)
    _layer(doc, 'GRID_MAJOR', 6, 18)
    _layer(doc, 'VIP_ANNOTATION', 1, 18)
    _layer(doc, 'VERTICAL_CURVE_ORDINATE_TEXT', 1, 0)
    _layer(doc, 'VERTICAL_CURVE_ORDINATE_LINE', 1, 18)
    _layer(doc, 'DISTANCE_PVC_OR_PVT_TO_GRID_TEXT', 1, 0)
    _layer(doc, 'GRADE_DISTANCE_RULE', 7, 18)
    _layer(doc, 'VIP_DISTNACE_LINE', 7, 18)
    _layer(doc, 'VIP_TO_GRID_DISTANCE_TEXT', 1, 0)
    _layer(doc, 'VIP_TO_GRID_DISTANCE_ARROW', 1, 18)
    _layer(doc, 'VIP_MARKER', 1, 18)
    _layer(doc, 'PROFILE_BAND', 7, 18)
    _layer(doc, 'BAND_TEXT', 7, 0)
    _layer(doc, 'DATUM_BREAK', 6, 18)
    _layer(doc, 'BRIDGE_GIRDER', 4, 25)
    _layer(doc, 'DATUM_LABEL', 7, 0)
    _layer(doc, 'ALIGNMENT_CURVE', 7, 25)
    _layer(doc, 'ALIGNMENT_STRAIGHT', 1, 25)
    _layer(doc, 'ALIGNMENT_IP_TEXT', 7, 0)
    _layer(doc, 'ALIGNMENT_ELEMENT_TEXT', 7, 0)
    msp = doc.modelspace()

    def draw_elevation_pole(pole_left, datum_left, is_break=False):
        style = elevation_pole_style

        pole_width = style.solid.width if style else 2.50
        stripe_h = style.solid.stripe_height if style else 10.0
        solid_color = style.solid.color if style else 7

        pole_mid = pole_left + pole_width / 2.0
        pole_right = pole_left + pole_width

        pole_bottom = layout.origin_y + layout.band_top  # v1.9-B.2: connect to top of PROFILE_BAND
        pole_top = layout.origin_y + options.plot_upper_y
        print(
            "[REG2-R5-A 표고폴대 진단] "
            f"H={options.horizontal_scale:g}, "
            f"V={options.vertical_scale:g}, "
            f"origin_y={layout.origin_y:.3f}, "
            f"band_top={layout.band_top:.3f}, "
            f"plot_lower_y={options.plot_lower_y:.3f}, "
            f"plot_upper_y={options.plot_upper_y:.3f}, "
            f"pole_bottom={pole_bottom:.3f}, "
            f"pole_top={pole_top:.3f}, "
            f"datum_left={datum_left:.3f}",
            flush=True,
        )

        if pole_top <= pole_bottom:
            raise ValueError('표고 폴대 상단은 하단보다 높아야 합니다.')
        # All stripes originate at the TOP, as in SAMPLE_ELEVATION_POLE.dxf.
        count = math.ceil((pole_top - pole_bottom) / stripe_h - 1e-9)
        for i in range(count):
            yt = pole_top - i * stripe_h
            yb = max(pole_bottom, yt - stripe_h)
            if yt <= yb + 1e-8:
                continue
            xl, xr = ((pole_mid, pole_right) if i % 2 == 0
                      else (pole_left, pole_mid))
            # DXF SOLID order: top-left, top-right, bottom-left, bottom-right.
            msp.add_solid([(xl, yt), (xr, yt), (xl, yb), (xr, yb)],
                          dxfattribs={'layer': 'ELEVATION_POLE', 'color': solid_color})
        for x in (pole_left, pole_mid, pole_right):
            _line(msp, x, pole_bottom, x, pole_top, 'ELEVATION_POLE')
        for i in range(count + 1):
            y = max(pole_bottom, pole_top - i * stripe_h)
            _line(msp, pole_left, y, pole_right, y, 'ELEVATION_POLE')

        # v1.9-B.3.2: original sample's vertical datum-reference note.
        # Position relative to the pole's right edge, as in SAMPLE_ELEVATION_POLE.dxf.
        _layer(doc, 'ELEVATION_POLE_NOTE', 7, 0)
        note_height = style.note_text_height if style else DEFAULT_ELEVATION_POLE_NOTE_TEXT_HEIGHT
        _text(
            msp,
            '수준기면은 국토교통부 국토지리정보원 설정기면 0m를 100m로함.',
            pole_right + 5.42, pole_bottom, note_height,
            'ELEVATION_POLE_NOTE', rotation=90,
            align=TextEntityAlignment.LEFT,
        )

        if options.elevation_pole_labels:
            # Use the profile transform and the datum of this pole's segment.
            _layer(doc, 'ELEVATION_POLE_TEXT', 7, 0)
            graph_datum_y = display_el(datum_left, datum_left)
            units_per_metre = transform.y_units_per_metre
            el_bottom = datum_left + (pole_bottom - graph_datum_y) / units_per_metre
            el_top = datum_left + (pole_top - graph_datum_y) / units_per_metre
            # With no preset interval, aim for at least 18 mm on paper.
            nice_steps = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)

            legacy_step = next(
                (
                    v for v in nice_steps
                    if v * 1000.0 / options.vertical_scale >= 18.0
                ),
                1000,
            )

            label_step = (
                style.labels.interval_m
                if style
                else legacy_step
            )

            label_height = (
                style.labels.text_height
                if style
                else 2.5
            )

            leader_length = (
                style.labels.leader_length
                if style
                else 13.75
            )


            for el in _multiples(el_bottom, el_top, label_step):
                y = display_el(el, datum_left)
                if not pole_bottom - 1e-7 <= y <= pole_top + 1e-7:
                    continue
                # v1.9-B.3.3: SAMPLE_ELEVATION_POLE.dxf uses a 13.75 mm
                # leader from the pole's left edge.  Its elevation TEXT has
                # MIDDLE_LEFT alignment at the leader endpoint, 3 mm above
                # the elevation line (sample: line y=240.25, align y=243.25).
                label_x = pole_left - leader_length

                _line(
                    msp, label_x, y, pole_left, y,
                    'ELEVATION_POLE_TEXT',
                )

                _text(
                    msp,
                    f'{el:.2f}',
                    label_x,
                    y + 3.0,
                    label_height,
                    'ELEVATION_POLE_TEXT',
                    align=TextEntityAlignment.MIDDLE_LEFT,
                )
            # Prevent misleading interpretation when a sheet has multiple
            # datum segments: explicitly identify the pole's datum.
            if len(datum_segments) > 1 and not is_break:
                _text(msp, f'기준 EL.{datum_left:.0f} (시점)', pole_left - 3.0,
                      pole_top + 5.0, 2.5, 'ELEVATION_POLE_TEXT',
                      align=TextEntityAlignment.MIDDLE_RIGHT)

    # R2-5C-3: Optional elevation pole at the left edge.
    pole_enabled = (
            options.elevation_pole_solid
            and (
                    elevation_pole_style is None
                    or elevation_pole_style.enabled
            )
    )

    if pole_enabled:
        draw_elevation_pole(
            data_left,
            datum_segments[0].datum_el,
        )

    def clipped(poly, fn, seg_start, seg_end):
        return ([(seg_start, fn.at(seg_start)[0])]
                + [(x, y) for x, y in poly if seg_start < x < seg_end]
                + [(seg_end, fn.at(seg_end)[0])])

    # Plan is always visible; ground is clipped to the paper-space graph window.
    from ezdxf.math import Vec2
    ylo = layout.origin_y + options.plot_lower_y
    yhi = layout.origin_y + options.plot_upper_y
    def clipped_ground_parts(vertices, datum):
        parts=[]; current=[]
        for (xa,ea),(xb,eb) in zip(vertices, vertices[1:]):
            ya=display_el(ea,datum); yb=display_el(eb,datum)
            t0,t1=0.0,1.0
            dy=yb-ya
            if abs(dy)<1e-12:
                if not (ylo<=ya<=yhi):
                    if len(current)>=2: parts.append(current)
                    current=[]
                    continue
            else:
                ta=(ylo-ya)/dy; tb=(yhi-ya)/dy
                t0=max(0.0,min(ta,tb));t1=min(1.0,max(ta,tb))
            if t1<t0-1e-10:
                if len(current)>=2: parts.append(current)
                current=[]
                continue
            a=(display_sta(xa+(xb-xa)*t0), ya+dy*t0)
            b=(display_sta(xa+(xb-xa)*t1), ya+dy*t1)
            if current and (abs(current[-1][0]-a[0])>1e-7 or abs(current[-1][1]-a[1])>1e-7):
                if len(current)>=2: parts.append(current)
                current=[]
            if not current: current=[a]
            if abs(a[0]-b[0])>1e-8 or abs(a[1]-b[1])>1e-8: current.append(b)
            if t1<1-1e-9:
                if len(current)>=2: parts.append(current)
                current=[]
        if len(current)>=2: parts.append(current)
        return parts
    for seg in datum_segments:
        pv=clipped(sheet_plan,rendered_plan,seg.start_sta,seg.end_sta)
        msp.add_lwpolyline([(display_sta(x),display_el(y,seg.datum_el)) for x,y in pv],
                           dxfattribs={'layer':'PLAN_PROFILE'})
        gv=clipped(sheet_ground,raw_ground,seg.start_sta,seg.end_sta)
        if options.auto_datum:
            for part in clipped_ground_parts(gv,seg.datum_el):
                msp.add_lwpolyline(part,dxfattribs={'layer':'GROUND_PROFILE'})
        else:
            msp.add_lwpolyline([(display_sta(x), display_el(y,seg.datum_el)) for x,y in gv],
                               dxfattribs={'layer':'GROUND_PROFILE'})

    minor = _multiples(start, end, options.station_interval)
    major = _multiples(start, end, options.major_interval)
    major_set = set(major)

    # At exact cuts use the datum of the segment on the right.
    from bisect import bisect_right
    cut_stations = [seg.end_sta for seg in datum_segments[:-1]]
    def datum_at(sta):
        idx = bisect_right(cut_stations, sta)
        return datum_segments[min(idx, len(datum_segments)-1)].datum_el

    for sta in minor:
        if sta not in major_set:
            _line(msp, display_sta(sta), (max(ylo,min(yhi,display_el(raw_ground.at(sta)[0], datum_at(sta))))
                   if options.auto_datum else display_el(raw_ground.at(sta)[0], datum_at(sta))),
                  display_sta(sta), layout.origin_y + layout.band_top, 'GRID_MINOR')
    for sta in major:
        _line(msp, display_sta(sta), (max(ylo,min(yhi,display_el(raw_ground.at(sta)[0], datum_at(sta))))
                   if options.auto_datum else display_el(raw_ground.at(sta)[0], datum_at(sta))),
              display_sta(sta), layout.origin_y + layout.band_top, 'GRID_MAJOR')


    # R2-5C-3: Keep the existing S3-D9 datum marker unless
    # both optional elevation-pole switches are enabled.
    # The band remains continuous.
    if options.auto_datum:
        for left, right in zip(datum_segments, datum_segments[1:]):
            x = display_sta(left.end_sta)
            y0 = layout.origin_y + layout.band_top
            y1 = yhi

            if (
                    pole_enabled
                    and options.elevation_pole_at_datum_breaks
            ):
                pole_width = (
                    elevation_pole_style.solid.width
                    if elevation_pole_style
                    else 2.5
                )

                draw_elevation_pole(
                    x - pole_width,
                    right.datum_el,
                    is_break=True,
                )
            else:
                # Original S3-D9 datum-break representation.
                ym = (y0 + y1) / 2
                break_half_width = (
                    preset['layout']['symbols']['datum_break_width']
                    if preset else 2.5
                )
                break_half_height = (
                    preset['layout']['symbols']['datum_break_height']
                    if preset else 7
                )
                points = [
                    (x, y0),
                    (x, ym - break_half_height),
                    (x - break_half_width,
                     ym - annotation_dims['datum_break_kink_dy']),
                    (x + break_half_width,
                     ym + annotation_dims['datum_break_kink_dy']),
                    (x, ym + break_half_height),
                    (x, y1),
                ]
                msp.add_lwpolyline(
                    points,
                    dxfattribs={'layer': 'DATUM_BREAK'},
                )
                _text(
                    msp,
                    f'EL {left.datum_el:.0f}',
                    x - annotation_dims['datum_label_dx'],
                    y0 + annotation_dims['datum_label_dy'],
                    (
                        preset['layout']['text']['datum_text_height']
                        if preset else 2.4
                    ),
                    'DATUM_LABEL',
                )
                _text(
                    msp,
                    f'EL {right.datum_el:.0f}',
                    x + annotation_dims['datum_label_dx'],
                    y0 + annotation_dims['datum_label_dy'],
                    (
                        preset['layout']['text']['datum_text_height']
                        if preset else 2.4
                    ),
                    'DATUM_LABEL',
                )

    # Reference layout: band rows from bottom up, 20/20/20/15/15.
    # With the optional alignment row off, retain its reserved space.
    rows = [('평면선형', 0, layout.alignment_top),
            ('지반고', layout.alignment_top, layout.ground_top),
            ('계획고', layout.ground_top, layout.design_top),
            ('성토고', layout.design_top, layout.fill_top),
            ('절토고', layout.fill_top, layout.band_top)]
    if not options.include_alignment_placeholder:
        rows = rows[1:]
    for y in (0, layout.alignment_top, layout.ground_top, layout.design_top, layout.fill_top, layout.band_top):
        _line(msp, label_left, layout.origin_y+y, data_right,
              layout.origin_y+y, 'PROFILE_BAND')
    for x in (label_left, data_left, data_right):
        _line(msp, x, bottom, x, top, 'PROFILE_BAND')
    for name, low, high in rows:
        _text(msp, name, (label_left + data_left)/2,
              layout.origin_y+(low+high)/2,
              layout.label_text_height, 'BAND_TEXT')

    band_stations = sorted(set(_multiples(start, end, options.band_interval) + [start, end]))
    for sta in band_stations:
        g = raw_ground.at(sta)[0]
        p = vc_alignment.evaluate(sta)[0] if vc_alignment else raw_plan.at(sta)[0]
        vals = ((max(g-p, 0), layout.fill_top, layout.band_top),
                (max(p-g, 0), layout.design_top, layout.fill_top),
                (g, layout.alignment_top, layout.ground_top),
                (p, layout.ground_top, layout.design_top))
        for idx, (value, low, high) in enumerate(vals):
            if idx < 2 and value <= 1e-7:
                continue
            _text(msp, f'{value:.2f}', display_sta(sta),
                  layout.origin_y+(low+high)/2,
                  layout.data_text_height, 'BAND_TEXT', rotation=90)
    # 준공도면 평면선형 밴드: 200m마다 수평 측점 숫자 표시.
    # Datum 구간과 무관한 원래 측점 좌표를 사용한다.
    alignment_text_cfg = (alignment_settings or {}).get('text', {})
    station_height = alignment_text_cfg.get('station_height', layout.data_text_height)
    station_inset = alignment_text_cfg.get('station_top_inset', annotation_dims['alignment_station_top_inset'])
    station_rotation = alignment_text_cfg.get('station_rotation', 0)
    alignment_stations = _multiples(start, end, options.alignment_station_interval)
    if options.include_alignment_placeholder:
        for sta in alignment_stations:
            # 1km 정측점은 1km, 2km, ... ; 나머지는 200, 400, 600, 800.
            station_m = int(round(sta))
            station_label = (f'{station_m // 1000}km'
                             if station_m % 1000 == 0
                             else str(station_m % 1000))
            # 평면선형 밴드 상단(Y=20)에서 3mm 아래.
            _text(msp, station_label, display_sta(sta),
                  layout.origin_y + layout.alignment_top - station_inset,
                  station_height, 'BAND_TEXT', rotation=station_rotation)
    alignment_info = {'curve_count': 0, 'curve_visible_count': 0, 'curve_source': None}
    if options.include_alignment_placeholder and (options.horizontal_alignment_dxf or alignment_data is not None):
        #P3-B
        alignment_info = draw_alignment_band(
            msp, options.horizontal_alignment_dxf, start, end,
            display_sta, layout.origin_y, _text, _line,
            alignment_settings=alignment_settings,
            alignment_data=alignment_data,
        )
    # No internal vertical lines in the band: user-approved cleanup.

    circle_stations = sorted(p.sta for p in vip
                             if p.kind.startswith('VIP') and start < p.sta < end)
    r = options.vip_circle_radius
    # Grade/distance rules are inset inside the 10 mm margins.
    cursor = actual_start_x
    for sta in circle_stations:
        x = display_sta(sta)
        left_gap = max(actual_start_x, x-r)
        right_gap = min(actual_end_x, x+r)
        if left_gap > cursor:
            _line(msp, cursor, grade_rule_y, left_gap, grade_rule_y,
                  'VIP_DISTNACE_LINE')
        cursor = max(cursor, right_gap)
    if cursor < actual_end_x:
        _line(msp, cursor, grade_rule_y, actual_end_x, grade_rule_y,
              'VIP_DISTNACE_LINE')
    _line(msp, actual_start_x, distance_rule_y, actual_end_x, distance_rule_y,
          'GRADE_DISTANCE_RULE')
    for point in vip:
        if not (start - 1e-8 <= point.sta <= end + 1e-8):
            continue
        x = display_sta(point.sta)
        _line(msp, x, display_el(point.elevation, datum_at(point.sta)), x, top,
              'VIP_ANNOTATION')
        if point.kind.startswith('VIP') and start < point.sta < end:
            msp.add_circle((x, grade_rule_y), r, dxfattribs={'layer': 'VIP_MARKER'})
            _text(msp, f'{point.elevation:.{options.vip_elevation_decimals}f}',
                  x, grade_rule_y, annotation_dims['vip_elevation_text_height'],
                  'VIP_MARKER', rotation=90)
            _text(msp, 'VC', x, grade_rule_y+r+options.text_height*annotation_dims['vip_caption_gap_factor'],
                  annotation_dims['vip_caption_text_height'], 'VIP_MARKER')

    # v12.3.3: vertical-curve ordinate labels at regular station grids.
    # Ordinate = actual parabola minus the nearest VIP tangent (signed metres).
    # Keep all additions inside the existing annotation strip (band top .. distance rule).
    if vc_alignment:
        grid_step = options.station_interval
        ordinate_y = grade_rule_y + annotation_dims['curve_ordinate_offset']  # fixed +20 offset above VIP_DISTNACE_LINE
        endpoint_y = grade_rule_y + annotation_dims['curve_endpoint_text_offset']  # fixed +10 offset above VIP_DISTNACE_LINE
        for curve in vc_alignment.curves:
            pvc, pvt = curve.pvc_sta, curve.pvt_sta
            if pvt < start or pvc > end:
                continue
            for endpoint in (pvc, pvt):
                if start <= endpoint <= end:
                    x = display_sta(endpoint)
                    _line(msp, x, grade_rule_y, x, grade_rule_y + annotation_dims['curve_endpoint_line_height'],
                          'VERTICAL_CURVE_ORDINATE_LINE')
                    # Distance to the adjacent grid *inside* the curve.
                    neighbor = (math.ceil((endpoint - 1e-8) / grid_step) * grid_step
                                if endpoint == pvc else
                                math.floor((endpoint + 1e-8) / grid_step) * grid_step)
                    if endpoint == pvc and neighbor < endpoint - 1e-8:
                        neighbor += grid_step
                    if endpoint == pvt and neighbor > endpoint + 1e-8:
                        neighbor -= grid_step
                    gap = abs(neighbor - endpoint)
                    if gap > 1e-7 and gap <= grid_step + 1e-7 and start <= neighbor <= end:
                        midpoint = (display_sta(endpoint) + display_sta(neighbor)) / 2
                        _text(msp, f'{gap:.2f}', midpoint, endpoint_y, annotation_dims['curve_text_height'],
                              'DISTANCE_PVC_OR_PVT_TO_GRID_TEXT')
            # All grid stations strictly inside the vertical curve.
            for sta in _multiples(max(start, pvc), min(end, pvt), grid_step):
                if sta <= pvc + 1e-7 or sta >= pvt - 1e-7:
                    continue
                ordinate = curve.ordinate(sta)
                _text(msp, f'{ordinate:.2f}', display_sta(sta), ordinate_y,
                      annotation_dims['curve_text_height'], 'VERTICAL_CURVE_ORDINATE_TEXT', rotation=90)

    # v12.3.9: show distances from each interior VIP to adjacent station grids.
    # Draw in the lower annotation strip, independent of ordinate annotations.
    vip_distance_y = (distance_rule_y + layout.origin_y + layout.band_top) / 2.0
    arrow_half_height = annotation_dims['vip_arrow_half_height']
    arrow_length = annotation_dims['vip_arrow_length']
    for vip_sta in circle_stations:
        left_grid = math.floor((vip_sta + 1e-8) / options.station_interval) * options.station_interval
        right_grid = math.ceil((vip_sta - 1e-8) / options.station_interval) * options.station_interval
        for neighbor_sta in (left_grid, right_grid):
            gap = abs(vip_sta - neighbor_sta)
            if gap < 1e-7 or gap > options.station_interval + 1e-7:
                continue
            if not (start - 1e-8 <= neighbor_sta <= end + 1e-8):
                continue
            x_vip, x_grid = display_sta(vip_sta), display_sta(neighbor_sta)
            left_x, right_x = sorted((x_vip, x_grid))
            if right_x - left_x < 2 * arrow_length + 1.0:
                # At short gaps, arrows can extend outward without overlapping.
                arrow_len = max(0.2, (right_x-left_x)*0.25)
            else:
                arrow_len = arrow_length
            _text(msp, f'{gap:.2f}', (left_x + right_x)/2.0, vip_distance_y + annotation_dims['vip_distance_text_offset'],
                  annotation_dims['vip_distance_text_height'], 'VIP_TO_GRID_DISTANCE_TEXT')
            # v12.3.10: horizontal dimension line joining both arrow tips.
            # Keep the approved Y position, arrowheads and text unchanged.
            msp.add_line((left_x, vip_distance_y), (right_x, vip_distance_y),
                         dxfattribs={'layer': 'VIP_TO_GRID_DISTANCE_ARROW'})
            # Filled arrowheads point outward toward the grid/VIP boundaries.
            msp.add_solid([(left_x, vip_distance_y),
                           (left_x + arrow_len, vip_distance_y + arrow_half_height),
                           (left_x + arrow_len, vip_distance_y - arrow_half_height)],
                          dxfattribs={'layer': 'VIP_TO_GRID_DISTANCE_ARROW'})
            msp.add_solid([(right_x, vip_distance_y),
                           (right_x - arrow_len, vip_distance_y + arrow_half_height),
                           (right_x - arrow_len, vip_distance_y - arrow_half_height)],
                          dxfattribs={'layer': 'VIP_TO_GRID_DISTANCE_ARROW'})

    ar = options.annotation_row_height
    for a, b in zip(vip, vip[1:]):
        left_sta = max(start, a.sta)
        right_sta = min(end, b.sta)
        if right_sta <= left_sta:
            continue
        midpoint = display_sta((left_sta + right_sta)/2)
        _text(msp, _fmt_grade(a.gradient_out, options.grade_decimals),
              midpoint, grade_rule_y + ar*.45,
              annotation_dims['grade_text_height'], 'VIP_ANNOTATION')
        _text(msp, _fmt_distance(b.sta-a.sta),
              midpoint, distance_rule_y + ar*.45,
              annotation_dims['distance_text_height'], 'VIP_ANNOTATION')

    tunnel_count = 0
    portal_count = 0
    girder_count = 0
    abutment_count = 0
    pier_count = 0
    if structures:
        elevation_at = (lambda s: vc_alignment.evaluate(s)[0]) if vc_alignment else (lambda s: raw_plan.at(s)[0])
        ts = tunnel_settings or TunnelSettings()
        ts.validate()
        if 'TUNNEL_BODY' not in doc.layers:
            _layer(doc,'TUNNEL_BODY',ts.color,25)
        else:
            doc.layers.get('TUNNEL_BODY').dxf.color=ts.color
        if 'TUNNEL_INNER' not in doc.layers:
            _layer(doc,'TUNNEL_INNER',ts.color,25)
        else:
            doc.layers.get('TUNNEL_INNER').dxf.color=ts.color
        tunnel_count = draw_tunnel_bodies(msp, structures, ts, start, end,
                                          datum_segments, elevation_at, display_sta, display_el)
        if ts.portal is not None:
            if 'TUNNEL_PORTAL' not in doc.layers:
                _layer(doc,'TUNNEL_PORTAL',ts.portal.color,25)
            else:
                doc.layers.get('TUNNEL_PORTAL').dxf.color=ts.portal.color
            outer_top = ts.section.outer_top if ts.section else -ts.bottom_offset + ts.body_height
            outer_bottom = ts.section.outer_bottom if ts.section else -ts.bottom_offset
            if ts.portal.custom_dxf:
                portal_count = draw_custom_profile_portals(
                    msp,structures,ts.portal.custom_dxf,start,end,datum_segments,
                    elevation_at,display_sta,display_el,outer_top,ts.portal.color)
            else:
                portal_count = draw_profile_portals(msp,structures,ts.portal,start,end,
                                                    datum_segments,elevation_at,display_sta,display_el,
                                                    outer_top,outer_bottom)
        girder_count = draw_bridge_girders(msp, structures, girder_settings or GirderSettings(),
                                           start, end, datum_segments, elevation_at,
                                           display_sta, display_el)
        # R2-8: Clip bridge substructures at the profile graph lower boundary.
        abutment_count = draw_profile_abutments(
            msp, structures, girder_settings or GirderSettings(),
            start, end, datum_segments, elevation_at,
            display_sta, display_el, factor,
            clip_bottom_y=ylo,
        )

        pier_count = draw_profile_piers(
            msp, structures, girder_settings or GirderSettings(),
                             pier_settings or PierSettings(), start, end, datum_segments,
            elevation_at, lambda s: raw_ground.at(s)[0],
            display_sta, display_el, factor,
            clip_bottom_y=ylo,
        )

    label_count=0
    if structures:
        elevation_at = (lambda s: vc_alignment.evaluate(s)[0]) if vc_alignment else (lambda s: raw_plan.at(s)[0])
        label_count=draw_structure_labels(msp,structures,label_settings or LabelSettings(),start,end,
                                          datum_segments,elevation_at,display_sta,display_el,
                                          style=structure_label_style)

    # Layer-level ACI colors keep all bridge entities BYLAYER, including
    # objects generated by the legacy girder/abutment/pier modules.
    colors = bridge_layer_colors or {}
    for layer_name, default_color in (('BRIDGE_GIRDER',4),('BRIDGE_ABUTMENT',1),('BRIDGE_PIER',1)):
        color=colors.get(layer_name,default_color)
        if type(color) is not int or not 1 <= color <= 255:
            raise ValueError(f'{layer_name}: ACI 색상은 1~255 정수여야 합니다.')
        if layer_name not in doc.layers:
            _layer(doc,layer_name,color,25)
        else:
            doc.layers.get(layer_name).dxf.color=color

    # S3-D4: opt-in, per-preset entity visibility. No effect on S3-D3 baseline.
    visibility_policy = (preset or {}).get('visibility_policy', {})
    if visibility_policy.get('enabled', False):
        layer_groups = {
            'minor_grid': ('GRID_MINOR',),
            'vertical_curve_annotations': (
                'VERTICAL_CURVE_ORDINATE_TEXT', 'VERTICAL_CURVE_ORDINATE_LINE',
                'DISTANCE_PVC_OR_PVT_TO_GRID_TEXT', 'VIP_TO_GRID_DISTANCE_TEXT',
                'VIP_TO_GRID_DISTANCE_ARROW'),
            'vip_annotations': ('VIP_ANNOTATION', 'VIP_MARKER', 'VIP_DISTNACE_LINE'),
            'datum_labels': ('DATUM_LABEL',),
            'alignment_geometry': ('ALIGNMENT_CURVE', 'ALIGNMENT_STRAIGHT',
                                   'ALIGNMENT_IP_TEXT', 'ALIGNMENT_ELEMENT_TEXT'),
            'ground_profile': ('GROUND_PROFILE',),
            'design_profile': ('PLAN_PROFILE',),
            'bridge_piers': ('BRIDGE_PIER',),
            'bridge_abutments': ('BRIDGE_ABUTMENT',),
            'bridge_girders': ('BRIDGE_GIRDER',),
            'structure_labels': ('STRUCTURE_LABEL',),
            'tunnel_portals': ('TUNNEL_PORTAL',),
            'tunnel_bodies': ('TUNNEL_BODY', 'TUNNEL_INNER'),
        }
        hidden_layers = {layer for key, layers in layer_groups.items()
                         if not visibility_policy[key] for layer in layers}
        for entity in list(msp):
            if entity.dxf.layer in hidden_layers:
                msp.delete_entity(entity)

    if station_markers:
        marker_prefix = station_marker_prefix
        if marker_prefix is None:
            marker_prefix = (label_settings or LabelSettings()).station_prefix

        def clip_marker_axis(start, finish):
            return clip(start, finish, (label_left, ylo, data_right, yhi))

        for marker in station_markers:
            sta = min(end, max(start, marker.sta))
            x = display_sta(sta)
            elevation, grade = rendered_plan.at(sta)
            y = display_el(elevation, datum_at(sta))
            tangent = (transform.x_units_per_metre, grade / 1000 * transform.y_units_per_metre)
            draw_station_marker(doc, marker, (x, y), tangent=tangent, style=marker_style,
                                layer='PROFILE_STATION_MARKER', clip_axis=clip_marker_axis,
                                station_prefix=marker_prefix)

    if target_doc is None:
        output.parent.mkdir(parents=True, exist_ok=True)

        # Write to a temporary file, then replace.
        # Never write to the input file.
        tmp = output.with_name(output.stem + '.tmp.dxf')

        try:
            doc.saveas(str(tmp))
            os.replace(tmp, output)
        finally:
            if tmp.exists():
                tmp.unlink()

    return {
        'output': str(output), 'start': start, 'end': end, 'tunnel_polyline_count': tunnel_count, 'tunnel_portal_count': portal_count, 'girder_polyline_count': girder_count, 'abutment_count': abutment_count, 'pier_count': pier_count, 'structure_label_count': label_count,
        'vip_count': max(0, len(vip)-2), 'minor_grid_count': len(minor)-len(major),
        'major_grid_count': len(major), 'band_station_count': len(band_stations),
        'alignment_station_count': len(alignment_stations) if options.include_alignment_placeholder else 0,
        'graph_bottom': graph_bottom, 'graph_bottom_y': graph_bottom_y,
        'origin_x': options.origin_x, 'origin_y': options.origin_y,
        'drawing_left': label_left, 'drawing_right': data_right,
        'actual_start_x': actual_start_x, 'actual_end_x': actual_end_x,
        'start_margin': options.start_margin, 'end_margin': options.end_margin,
        'grade_rule_y': grade_rule_y, 'distance_rule_y': distance_rule_y,
        'vip_circle_count': len(circle_stations),
        'vertical_scale': options.vertical_scale, 'vertical_exaggeration': factor,
        'drawing_mode': policy.mode.value, 'vertical_exaggeration_enabled': options.vertical_exaggeration_enabled,
        'plot_lower_y': ylo, 'plot_upper_y': yhi,
        'layout_placement_enabled': bool(placement and placement['enabled']),
        'layout_reserved_structure_depth': placement['reserved_structure_depth'] if placement else 0.0,
        'datum_segment_count': len(datum_segments),
        **alignment_info,
        'datum_break_count': len(datum_segments)-1,
        'datum_segments': [dict(start_sta=z.start_sta, end_sta=z.end_sta, datum_el=z.datum_el) for z in datum_segments],
    }


def main():
    parser = argparse.ArgumentParser(description='종단면도 final_result.dxf 생성 (1:1 설계 좌표)')
    parser.add_argument('source', help='converted_dxf.dxf')
    parser.add_argument('--output', help='결과 DXF 경로 (기본: 입력 폴더/final_result.dxf)')
    parser.add_argument('--alignment-dxf', help='별도 평면선형 DXF (선택)')
    parser.add_argument('--grid', type=float, default=20, help='보조 그리드 간격(m)')
    parser.add_argument('--major', type=float, default=200, help='메인 그리드 간격(m)')
    parser.add_argument('--band-interval', type=float, default=20, help='밴드 수치 간격(m)')
    parser.add_argument('--origin-x', type=float, default=0.0)
    parser.add_argument('--origin-y', type=float, default=0.0)
    parser.add_argument('--start-margin', type=float, default=10.0, help='시작 여백(mm)')
    parser.add_argument('--end-margin', type=float, default=10.0, help='종료 여백(mm)')
    parser.add_argument('--graph-bottom', type=float, help='수동 모드에서만 사용')
    parser.add_argument('--no-auto-datum', action='store_true', help='자동 기준 표고 변경 끄기')
    parser.add_argument('--plot-lower-y', type=float, default=150.0)
    parser.add_argument('--plot-upper-y', type=float, default=250.0)
    parser.add_argument('--datum-step', type=float, default=10.0, help='기준 표고 단위(m)')
    parser.add_argument('--datum-margin', type=float, default=5.0, help='표고 창 상하 안전 여유(m)')
    args = parser.parse_args()
    src = Path(args.source)
    out = Path(args.output) if args.output else src.with_name('final_result.dxf')
    result = create_profile_drawing(src, out, DrawingOptions(
        station_interval=args.grid, major_interval=args.major,
        band_interval=args.band_interval, graph_bottom=args.graph_bottom,
        origin_x=args.origin_x, origin_y=args.origin_y,
        start_margin=args.start_margin, end_margin=args.end_margin,
        auto_datum=not args.no_auto_datum, horizontal_alignment_dxf=args.alignment_dxf,
        plot_lower_y=args.plot_lower_y,
        plot_upper_y=args.plot_upper_y,
        datum_step_m=args.datum_step, datum_safety_margin_m=args.datum_margin))
    for key, val in result.items():
        print(f'{key}: {val}')


if __name__ == '__main__':
    main()


def options_with_preset(options: DrawingOptions) -> DrawingOptions:
    """Load exact mode/H/V preset; no silent fallback or alteration of options."""
    from profile_transform import DrawingMode
    mode = options.drawing_mode.value if isinstance(options.drawing_mode, DrawingMode) else options.drawing_mode
    if options.custom_preset_path:
        preset = load_preset_file(options.custom_preset_path, expected_mode=mode,
                                  expected_scales=(options.horizontal_scale, options.vertical_scale))
    else:
        preset = load_preset(mode, options.horizontal_scale, options.vertical_scale)
    return replace(options, layout_preset=preset)
