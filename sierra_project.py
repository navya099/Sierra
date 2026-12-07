"""Versioned Sierra project files referencing the original drawing inputs."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import tempfile

from combined_plan_profile.titleblock_attributes_v1_9a import load_titleblock_config, validate_titleblock_config
from horizontal_design import HorizontalDesign, load_horizontal_design
from station_markers import StationMarker, load_station_markers
from structure_engine import StructureSegment


METADATA_DEFAULTS = {
    'project_name': '', 'route_name': '',
    'left_direction': '서울쪽', 'right_direction': '부산쪽',
}
TITLEBLOCK_METADATA_TAGS = {'project_name': 'TD_CNAME', 'route_name': 'TD_RLNAME'}
DRAWING_PATH_FIELDS = (
    'plan', 'output_dir', 'template', 'structures_csv',
    'structure_settings_json', 'structure_label_preset',
    'report_preset',
)
DRAWING_DEFAULTS = dict.fromkeys(DRAWING_PATH_FIELDS, '') | {
    'sheet_length': '700', 'horizontal_scale': '1000', 'vertical_scale': '400',
    'station_origin': '0', 'start_sta': '', 'end_sta': '',
    'standalone_mode': 'report',
}
STRUCTURE_PATH_FIELDS = (
    'plan_section_path', 'plan_abutment_path', 'portal_custom_path',
    'portal_plan_custom_path', 'tunnel_section_path',
)
PROJECT_FILETYPES = [('Sierra 프로젝트', '*.sierra.json'), ('JSON 파일', '*.json')]


@dataclass
class SierraProject:
    profile: Path
    metadata: dict[str, str]
    drawing: dict[str, str]
    interval: float
    auto_watch: bool
    curve_lengths: dict[float, float]
    segments: list[StructureSegment]
    structure_settings: dict
    use_structures: bool
    use_structure_settings: bool
    titleblock: dict = field(default_factory=lambda: validate_titleblock_config({}))
    horizontal_design: HorizontalDesign | None = None
    station_markers: tuple[StationMarker, ...] = ()


def _number(value, label, *, positive=False):
    requirement = f'{label}: {"0보다 큰 " if positive else ""}유한한 숫자가 필요합니다.'
    if type(value) not in (int, float):
        raise ValueError(requirement)
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(requirement) from exc
    if not math.isfinite(result) or (positive and result <= 0):
        raise ValueError(requirement)
    return result


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(f'{label}: JSON 객체가 필요합니다.')
    return value


def _text_fields(value, defaults, label):
    fields = _object(value, label)
    result = defaults | fields
    if result.keys() != defaults.keys() or any(not isinstance(text, str) for text in result.values()):
        raise ValueError(f'{label}: 정의된 항목에 문자열을 입력하세요.')
    return result


def _bool(data, key):
    if type(data.get(key)) is not bool:
        raise ValueError(f'{key}: true 또는 false가 필요합니다.')
    return data[key]


def _decode_path(value, parent):
    return str((parent / value).resolve()) if value else ''


def _encode_path(value, parent):
    if not value:
        return ''
    path = Path(value).resolve()
    try:
        return Path(os.path.relpath(path, parent)).as_posix()
    except ValueError:  # Windows paths on separate drives.
        return str(path)


def _map_paths(values, keys, transform):
    result = dict(values)
    for key in keys:
        if result.get(key):
            if not isinstance(result[key], str):
                raise ValueError(f'{key}: 파일 경로 문자열이 필요합니다.')
            result[key] = transform(result[key])
    return result


def _read_curves(value):
    lengths = {}
    for raw_sta, raw_length in _object(value, 'curve_lengths').items():
        sta = float(raw_sta)
        if not math.isfinite(sta) or sta in lengths:
            raise ValueError(f'잘못되었거나 중복된 종곡선 측점: {raw_sta}')
        lengths[sta] = _number(raw_length, '종곡선 길이', positive=True)
    return lengths


def _read_segments(value):
    if not isinstance(value, list):
        raise ValueError('segments: 구조물 목록이 필요합니다.')
    segments = []
    for row in value:
        try:
            segment = StructureSegment(**_object(row, '구조물'))
        except TypeError as exc:
            raise ValueError('구조물 필드가 올바르지 않습니다.') from exc
        for name in ('start_sta', 'end_sta', 'max_height', 'peak_sta'):
            _number(getattr(segment, name), name)
        if (segment.kind not in ('BRIDGE', 'TUNNEL') or segment.end_sta <= segment.start_sta
                or not isinstance(segment.source, str) or not isinstance(segment.name, str)):
            raise ValueError('구조물의 유형, 시작·종료 측점 또는 명칭이 올바르지 않습니다.')
        segments.append(segment)
    return segments


def _business_titleblock(metadata, titleblock):
    fields = _text_fields(metadata, METADATA_DEFAULTS, 'metadata')
    config = validate_titleblock_config(titleblock)
    for key, tag in TITLEBLOCK_METADATA_TAGS.items():
        value = config['attributes'].pop(tag, '')
        if not fields[key].strip():
            fields[key] = value
    return fields, config


def load_project(path: Path, *, on_warning=None) -> SierraProject:
    path = path.resolve()
    data = _object(json.loads(path.read_text(encoding='utf-8-sig')), 'Sierra 프로젝트')
    if data.get('format') != 'sierra-project' or type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('지원하지 않는 Sierra 프로젝트 파일입니다.')
    source = data.get('profile')
    if not isinstance(source, str) or not source.strip():
        raise ValueError('프로젝트에 종단 DXF 경로가 필요합니다.')
    profile = Path(_decode_path(source, path.parent))
    if profile.suffix.lower() != '.dxf' or not profile.is_file():
        raise ValueError(f'프로젝트의 종단 DXF를 찾을 수 없습니다: {profile}')
    def decode(value):
        return _decode_path(value, path.parent)

    metadata = dict(_object(data.get('metadata'), 'metadata'))
    drawing = dict(_object(data.get('drawing'), 'drawing'))
    legacy_titleblock = drawing.pop('titleblock_config', '')
    if 'titleblock' in metadata:
        titleblock = metadata.pop('titleblock')
    else:
        titleblock = {}
        if legacy_titleblock:
            if not isinstance(legacy_titleblock, str):
                raise ValueError('기존 도각 설정 경로는 문자열이어야 합니다.')
            try:
                titleblock = load_titleblock_config(decode(legacy_titleblock))
            except (OSError, ValueError) as exc:
                if on_warning is not None:
                    on_warning(f'기존 도각 설정을 가져오지 못했습니다. 사업 정보에서 확인하세요: {exc}')
    metadata, titleblock = _business_titleblock(metadata, titleblock)
    return SierraProject(
        profile=profile,
        metadata=metadata,
        drawing=_map_paths(_text_fields(drawing, DRAWING_DEFAULTS, 'drawing'),
                           DRAWING_PATH_FIELDS, decode),
        interval=_number(data.get('interval'), '증분측점 간격', positive=True),
        auto_watch=_bool(data, 'auto_watch'),
        curve_lengths=_read_curves(data.get('curve_lengths')),
        segments=_read_segments(data.get('segments')),
        structure_settings=_map_paths(_object(data.get('structure_settings'), 'structure_settings'),
                                      STRUCTURE_PATH_FIELDS, decode),
        use_structures=_bool(data, 'use_structures'),
        use_structure_settings=_bool(data, 'use_structure_settings'),
        titleblock=titleblock,
        horizontal_design=load_horizontal_design(data.get('horizontal_design')),
        station_markers=load_station_markers(data.get('station_markers', [])),
    )


def save_project(project: SierraProject, path: Path) -> None:
    path = path.resolve()
    inputs = [project.profile]
    inputs += [Path(project.drawing[key]) for key in DRAWING_PATH_FIELDS
               if key != 'output_dir' and project.drawing[key]]
    inputs += [Path(project.structure_settings[key]) for key in STRUCTURE_PATH_FIELDS
               if project.structure_settings.get(key)]
    if any(path == source.resolve() for source in inputs):
        raise ValueError('프로젝트는 입력 파일과 다른 경로에 저장하세요.')

    def encode(value):
        return _encode_path(value, path.parent)

    data = asdict(project)
    metadata, titleblock = _business_titleblock(data['metadata'], data.pop('titleblock'))
    data.update(
        format='sierra-project', version=1, profile=encode(project.profile),
        metadata=metadata | {'titleblock': titleblock},
        drawing=_map_paths(project.drawing, DRAWING_PATH_FIELDS, encode),
        structure_settings=_map_paths(project.structure_settings, STRUCTURE_PATH_FIELDS, encode),
    )
    contents = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                     prefix=f'.{path.stem}_', suffix='.tmp', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(contents)
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
