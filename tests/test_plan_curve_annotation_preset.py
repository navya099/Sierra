import math

import ezdxf
import pytest

from combined_plan_profile.plan_entities_v1_7 import render_plan_entities
from profile_presets.loader import load_preset, validate_preset
from profile_presets.plan_annotation_style import plan_style_from_preset


@pytest.mark.parametrize('scales', [(1000, 400), (5000, 1000)])
def test_curve_preset_uses_source_dimensions_by_default(scales):
    preset = load_preset('cad', *scales)
    plan = preset['layout']['annotations']['plan']
    assert plan['curve'] == {'text_height': None, 'leader_length': None}
    current = plan_style_from_preset(preset)
    del plan['curve']
    assert plan_style_from_preset(preset).curve == current.curve


@pytest.mark.parametrize('field,value', [
    ('text_height', 0), ('text_height', True), ('leader_length', -1), ('leader_length', float('inf')),
])
def test_invalid_curve_size_is_rejected(field, value):
    preset = load_preset('cad', 1000, 400)
    preset['layout']['annotations']['plan']['curve'][field] = value
    with pytest.raises(ValueError, match=f'layout.annotations.plan.curve.{field}'):
        validate_preset(preset)


def test_curve_text_and_leaders_use_absolute_sizes_before_clipping():
    source = ezdxf.new()
    msp = source.modelspace()
    msp.add_text('BC=20', dxfattribs={'layer': '곡선제원문자', 'insert': (20, 55), 'height': 3})
    msp.add_mtext('EC=50', dxfattribs={'layer': '곡선제원문자', 'insert': (50, 30), 'char_height': 3})
    msp.add_text('BC=90', dxfattribs={'layer': '곡선제원문자', 'insert': (90, 97), 'height': 3})
    layers = {'layer': '곡선인출선'}
    msp.add_line((20, 50), (20, 60), dxfattribs=layers)
    reversed_leader = msp.add_line((50, 40), (50, 50), dxfattribs=layers)
    msp.add_line((80, 50), (90, 60), dxfattribs=layers)

    preset = load_preset('cad', 5000, 1000)
    preset['layout']['annotations']['plan']['curve'] = {'text_height': 6.5, 'leader_length': 35}
    target = ezdxf.new()
    counts = render_plan_entities(
        source, target, lambda xyz: tuple(xyz)[:2], 0, 5000,
        sheet_start=0, sheet_end=100, fl_points=[(0, 50), (100, 50)], fl_distances=[0, 100],
        station_cache={reversed_leader.dxf.handle: (50, 0)},
        plan_rect=(0, 0, 100, 100), plan_style=plan_style_from_preset(preset),
    )

    model = target.modelspace()
    assert [e.dxf.height for e in model.query('TEXT')] == [6.5]
    assert [e.dxf.char_height for e in model.query('MTEXT')] == [6.5]
    assert counts['curve_text_frame_excluded'] == 1
    leads = list(model.query('LINE'))
    assert len(leads) == 3
    assert leads[0].dxf.start == (20, 50, 0) and leads[0].dxf.end == (20, 85, 0)
    assert leads[1].dxf.start == (50, 15, 0) and leads[1].dxf.end == (50, 50, 0)
    assert leads[2].dxf.start == (80, 50, 0)
    assert math.isclose(leads[2].dxf.end.x, 100)
    assert math.isclose(leads[2].dxf.start.distance(leads[2].dxf.end), math.sqrt(800))
    assert counts['curve_leader_matchline_clipped'] == 1
    assert reversed_leader.dxf.start == (50, 40, 0)
