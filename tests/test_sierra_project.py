import json
import shutil

import pytest

from horizontal_design import HorizontalDesign
from sierra_project import DRAWING_DEFAULTS, METADATA_DEFAULTS, SierraProject, load_project, save_project
from station_markers import StationMarker
from structure_engine import StructureSegment


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / 'original'
    inputs = folder / 'inputs'
    inputs.mkdir(parents=True)
    for name in ('profile.dxf', 'plan.dxf', 'template.dxf', 'bridge.dxf'):
        (inputs / name).touch()
    project = SierraProject(
        profile=inputs / 'profile.dxf',
        metadata=METADATA_DEFAULTS | {'project_name': '철도 사업', 'route_name': '신설 노선'},
        drawing=DRAWING_DEFAULTS | {
            'plan': str(inputs / 'plan.dxf'), 'template': str(inputs / 'template.dxf'),
            'output_dir': str(folder / '출력'), 'horizontal_scale': '5000',
        },
        interval=40.0, auto_watch=False, curve_lengths={207.0: 60.0},
        segments=[StructureSegment('BRIDGE', 100, 180, 20, 145, 'MANUAL', '교량')],
        structure_settings={'plan_abutment_path': str(inputs / 'bridge.dxf')},
        use_structures=True, use_structure_settings=False,
    )
    return project, folder / 'design.sierra.json'


def test_project_round_trip_and_move(project, tmp_path):
    design, path = project
    save_project(design, path)
    assert load_project(path) == design
    relocated = tmp_path / 'relocated'
    shutil.move(path.parent, relocated)
    result = load_project(relocated / path.name)
    assert result.profile == relocated / 'inputs/profile.dxf'
    assert result.drawing['plan'] == str(relocated / 'inputs/plan.dxf')
    assert result.drawing['output_dir'] == str(relocated / '출력')
    assert result.structure_settings['plan_abutment_path'] == str(relocated / 'inputs/bridge.dxf')
    assert result.metadata == design.metadata and result.curve_lengths == design.curve_lengths


def test_project_saved_before_unified_output_uses_default_report_settings(project):
    design, path = project
    save_project(design, path)
    data = json.loads(path.read_text(encoding='utf-8'))
    del data['drawing']['standalone_mode']
    del data['drawing']['report_preset']
    del data['horizontal_design']
    del data['station_markers']
    path.write_text(json.dumps(data), encoding='utf-8')

    restored = load_project(path)
    assert restored.drawing['standalone_mode'] == 'report'
    assert restored.drawing['report_preset'] == ''
    assert restored.drawing['horizontal_scale'] == '5000'
    assert restored.horizontal_design is None
    assert restored.station_markers == ()


def test_project_station_markers_round_trip(project):
    design, path = project
    design.station_markers = (StationMarker('시점역', 0), StationMarker('중앙역', 700.125))
    save_project(design, path)
    assert load_project(path) == design


def test_project_horizontal_design_round_trip(project):
    design, path = project
    design.horizontal_design = HorizontalDesign(
        ((1000.0, 2000.0, 0.0), (1500.5, 2800.0, 3200.0), (1700.0, 3700.0, 0.0)),
        start_sta=100.0, design_speed=200, station_interval=25, ballast='콘크리트도상',
        curve_types=((1, 'simplecurve'),),
    )
    save_project(design, path)
    assert load_project(path) == design

    raw = json.loads(path.read_text(encoding='utf-8'))
    del raw['horizontal_design']['curve_types']
    path.write_text(json.dumps(raw), encoding='utf-8')
    assert load_project(path).horizontal_design.curve_types == ()


def test_legacy_titleblock_config_migrates_into_project_metadata(project):
    design, path = project
    save_project(design, path)
    data = json.loads(path.read_text(encoding='utf-8'))
    del data['metadata']['titleblock']
    data['metadata']['route_name'] = ''
    legacy = path.parent / 'old-titleblock.json'
    legacy.write_text(json.dumps({'drawing_title': '설계 도면', 'attributes': {
        'TD_CNAME': '이전 사업명', 'TD_RLNAME': '이전 노선명', 'TD_CSTEP': '실시설계',
    }}), encoding='utf-8')
    data['drawing']['titleblock_config'] = legacy.name
    path.write_text(json.dumps(data), encoding='utf-8')

    migrated = load_project(path)
    assert migrated.metadata['project_name'] == design.metadata['project_name']
    assert migrated.metadata['route_name'] == '이전 노선명'
    assert migrated.titleblock == {'drawing_title': '설계 도면', 'attributes': {'TD_CSTEP': '실시설계'}}
    save_project(migrated, path)
    legacy.unlink()
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert 'titleblock_config' not in saved['drawing']
    assert saved['metadata']['titleblock'] == migrated.titleblock
    assert load_project(path) == migrated


def test_missing_legacy_titleblock_keeps_project_available(project):
    design, path = project
    save_project(design, path)
    data = json.loads(path.read_text(encoding='utf-8'))
    del data['metadata']['titleblock']
    data['drawing']['titleblock_config'] = 'missing.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    warnings = []

    assert load_project(path, on_warning=warnings.append) == design
    assert len(warnings) == 1 and 'missing.json' in warnings[0]


def test_project_save_preserves_input_and_previous_file_when_replace_fails(project, monkeypatch):
    design, path = project
    design.profile.write_bytes(b'original DXF')
    with pytest.raises(ValueError, match='입력 파일'):
        save_project(design, design.profile)
    assert design.profile.read_bytes() == b'original DXF'

    save_project(design, path)
    previous = path.read_bytes()

    def fail_replace(source, destination):
        raise OSError('replace failed')

    monkeypatch.setattr('sierra_project.os.replace', fail_replace)
    design.metadata['project_name'] = 'changed'
    with pytest.raises(OSError, match='replace failed'):
        save_project(design, path)
    assert path.read_bytes() == previous
    assert not list(path.parent.glob('.*.tmp'))


@pytest.mark.parametrize('changes,message', [
    ({'version': 2}, '지원하지 않는'),
    ({'profile': 'missing.dxf'}, '찾을 수 없습니다'),
    ({'curve_lengths': {'207': -10}}, '종곡선 길이'),
    ({'metadata': {'project_name': 10}}, 'metadata'),
])
def test_invalid_project_is_rejected(project, changes, message):
    design, path = project
    save_project(design, path)
    data = json.loads(path.read_text(encoding='utf-8'))
    path.write_text(json.dumps(data | changes), encoding='utf-8')
    with pytest.raises(ValueError, match=message):
        load_project(path)
