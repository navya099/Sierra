"""Prepare the independent drawing jobs used by Sierra's output window."""
from functools import partial
from pathlib import Path

from dxf_reader import extract_profile
from final_plan_vip import create_final_plan
from profile_calculator import read_ground_points
from profile_drawing import DrawingOptions, create_profile_drawing
from profile_split import export_split_profiles, sheet_ranges


def standalone_jobs(values, preset, *, export_profile, export_plan, split_length,
                    auto_datum, exaggeration, curve_lengths, structure_editor):
    source = Path(values['profile'])
    plan = Path(values['plan']) if values['plan'] else None
    folder = Path(values['output_dir'])
    vips = extract_profile(source)
    structures = tuple(structure_editor.segments) if structure_editor is not None else ()
    shared = {'structures': structures}
    if structures:
        shared['label_settings'] = structure_editor.label_settings()
    targets = []
    jobs = []

    if export_profile:
        horizontal = preset['horizontal_scale']
        interval, major = (20, 200) if horizontal <= 1000 else (100, 1000) if horizontal <= 5000 else (500, 5000)
        options = DrawingOptions(
            horizontal_scale=horizontal, vertical_scale=preset['vertical_scale'],
            drawing_mode=preset['mode'], layout_preset=preset,
            vertical_exaggeration_enabled=exaggeration, auto_datum=auto_datum,
            station_interval=interval, major_interval=major, band_interval=interval,
            alignment_station_interval=major, horizontal_alignment_dxf=str(plan) if plan else None,
        )
        indexes = {p.sta: i for i, p in enumerate(vips[1:-1], 1)}
        if curve_lengths.keys() - indexes.keys():
            raise ValueError('종단 DXF가 변경되었습니다. 종단 분석을 새로 실행한 뒤 출력하세요.')
        profile_kwargs = dict(shared, options=options, vertical_curve_lengths={
            indexes[sta]: length for sta, length in curve_lengths.items()
        })
        if structures:
            profile_kwargs.update(
                girder_settings=structure_editor.girder_settings(),
                pier_settings=structure_editor.pier_settings(),
                bridge_layer_colors=structure_editor.bridge_layer_colors(),
                tunnel_settings=structure_editor.tunnel_settings(),
            )
        if split_length is None:
            target = folder / 'final_result.dxf'
            targets.append(target)
            jobs.append(('종단면도', partial(create_profile_drawing, source, target, **profile_kwargs)))
        else:
            ground = read_ground_points(source)
            limits = (max(ground[0][0], vips[0].sta), min(ground[-1][0], vips[-1].sta))
            ranges = sheet_ranges(*limits, split_length)
            targets.extend(folder / f'종단면도({index}).dxf' for index in range(1, len(ranges) + 1))
            jobs.append((f'종단면도 {len(ranges)}장', partial(
                export_split_profiles, source, folder, split_length, **profile_kwargs,
            )))

    if export_plan:
        target = folder / 'final_plan_result.dxf'
        targets.append(target)
        plan_kwargs = dict(shared, vips=vips, station_origin=float(values['station_origin'] or 0))
        if structures:
            plan_kwargs.update(
                bridge_nominal_span=structure_editor.girder_settings().girder_length,
                bridge_plan_section=structure_editor.bridge_plan_section(),
                bridge_plan_pier_settings=structure_editor.plan_pier_settings(),
                bridge_abutment_plan_dxf=structure_editor.bridge_abutment_plan_path(),
                tunnel_plan_settings=structure_editor.tunnel_settings(),
                plan_label_settings=structure_editor.plan_label_settings(),
            )
        jobs.append(('최종 평면도', partial(create_final_plan, plan, source, target, **plan_kwargs)))

    inputs = {source, plan}
    if any(target.resolve() in inputs for target in targets):
        raise ValueError('출력 파일이 입력 원본과 충돌합니다. 다른 폴더를 선택하세요.')
    return targets, jobs
