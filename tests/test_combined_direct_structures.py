from pathlib import Path

import ezdxf

from bridge_girder import GirderSettings
from bridge_plan import BridgePlanSection
from bridge_plan_pier import PlanPierSettings
from combined_plan_profile.combined_plan_profile_v1_8a import build
from combined_plan_profile.plan_structure_renderer_b9 import PlanStructureSettings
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
