"""Default source annotation dimensions for the in-memory plan DXF."""
from dataclasses import dataclass, field


IMPLEMENTED_BLOCK_TYPES: set[str] = {"default", "compact", "none"}


@dataclass
class LayerStyle:
    name: str
    color: int = 7
    linetype: str = "CONTINUOUS"


@dataclass
class DXFConfig:
    """DXF 출력 전체 설정 (scale_factor 없음, 절대값)"""

    # ── 측점 표시 (m) ──
    main_tick: int = 1000
    sub_tick: int = 20
    sub_symbol: int = 200
    km_precision: int = 2

    # ── 레이어 & 색상 ──
    layer_fl: LayerStyle = field(default_factory=lambda: LayerStyle("FL", 1))
    layer_ip_line: LayerStyle = field(default_factory=lambda: LayerStyle("IP라인", 9))
    layer_ip_intersect: LayerStyle = field(default_factory=lambda: LayerStyle("IP교점선", 1))
    layer_ip_text: LayerStyle = field(default_factory=lambda: LayerStyle("IP문자", 1))
    layer_ip_table: LayerStyle = field(default_factory=lambda: LayerStyle("IP제원표", 7))
    layer_km_symbol: LayerStyle = field(default_factory=lambda: LayerStyle("km심볼", 1))
    layer_sub_symbol: LayerStyle = field(default_factory=lambda: LayerStyle("보조심볼", 1))
    layer_km_text: LayerStyle = field(default_factory=lambda: LayerStyle("km문자", 1))
    layer_sub_text: LayerStyle = field(default_factory=lambda: LayerStyle("보조문자", 1))
    layer_aux_station: LayerStyle = field(default_factory=lambda: LayerStyle("보조측점", 1))
    layer_curve_leader: LayerStyle = field(default_factory=lambda: LayerStyle("곡선인출선", 1))
    layer_curve_text: LayerStyle = field(default_factory=lambda: LayerStyle("곡선제원문자", 1))

    # ── 크기 (m, 절대값) ──
    text_height: float = 3.0
    km_symbol_radius: float = 2.0
    sub_symbol_radius: float = 1.5
    tick_half_length: float = 1.5
    leader_length: float = 50.0
    ip_intersect_short: float = 3.0
    ip_intersect_long: float = 7.0
    ip_block_line_spacing: float = 10.0
    const_width: float = 1.0                          # ✅ 신규

    # ── 곡선 문자 오프셋 ──
    curve_text_offset_far: float = -20.0
    curve_text_offset_mid: float = -16.0
    curve_text_offset_near: float = -12.0

    # ── 표시 옵션 ──
    ip_block_type: str = "default"
    show_curve_label: bool = True
    curve_label_mode: str = "full"
    show_sub_text: bool = True
    show_km_text: bool = True
