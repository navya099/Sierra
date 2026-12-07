"""평면선형 DXF Writer (scale_factor 없음)"""

from __future__ import annotations

import ezdxf

from .dxf_config import DXFConfig, IMPLEMENTED_BLOCK_TYPES
from .math_util import (
    calculate_bearing,
    calculate_destination_coordinates,
    degrees_to_dms2,
    format_distance,
)
from .models import CurveParams, StationRow


class CoordTransform:
    @staticmethod
    def list_to_math(coords):
        return [(east, north) for north, east in coords]


class PolylineBuilder:
    def __init__(self, msp, config: DXFConfig):
        self.msp = msp
        self.cfg = config

    def build(self, coordinates, ip_points):
        coords_math = CoordTransform.list_to_math(coordinates)

        polyline = self.msp.add_lwpolyline(coords_math)
        ippolyline = self.msp.add_lwpolyline(ip_points)

        lyr_fl = self.cfg.layer_fl
        lyr_ip = self.cfg.layer_ip_line

        polyline.dxf.layer = lyr_fl.name
        polyline.dxf.color = lyr_fl.color
        polyline.dxf.const_width = self.cfg.const_width        # ✅ 절대값

        ippolyline.dxf.layer = lyr_ip.name
        ippolyline.dxf.color = lyr_ip.color


class IPBlockWriter:
    def __init__(self, doc, msp, config: DXFConfig):
        self.doc = doc
        self.msp = msp
        self.cfg = config

    def write(self, curves):
        block_type = self.cfg.ip_block_type
        if block_type == "none":
            return
        if block_type not in IMPLEMENTED_BLOCK_TYPES:
            raise NotImplementedError(
                f"IP 제원표 블록 타입 '{block_type}'은 아직 구현되지 않았습니다. "
                f"지원: {sorted(IMPLEMENTED_BLOCK_TYPES)}"
            )
        for i, curve in enumerate(curves):
            labels = self._build_labels(curve, block_type)
            if labels:
                self._write_curve_block(curve, i, labels)

    def _build_labels(self, curve, block_type):
        title = f"IP  NO. {curve.ip_no}"

        if block_type == "default":
            return [
                title,
                f"IA = {degrees_to_dms2(curve.ia_degree)}",
                f"R = {curve.radius:.2f}",
                f"TL = {curve.tl:.2f}",
                f"CL = {curve.cl:.2f}",
                f"X = {curve.ip_xy[0]:.4f}",
                f"Y = {curve.ip_xy[1]:.4f}",
            ]
        if block_type == "compact":
            return [title, f"R = {curve.radius:.2f}", f"TL = {curve.tl:.2f}"]
        return []

    def _write_curve_block(self, curve, idx, labels):
        block_name = f"IP_Block_CL_{idx}"
        block = self.doc.blocks.new(name=block_name)
        spacing = self.cfg.ip_block_line_spacing
        lyr = self.cfg.layer_ip_table
        for i, label in enumerate(labels):
            off = -i * spacing
            coord = (curve.ip_xy[1], curve.ip_xy[0] + off)
            block.add_text(label, dxfattribs={
                "insert": coord, "height": self.cfg.text_height,
                "color": lyr.color, "layer": lyr.name,
            })
        self.msp.add_blockref(block_name, insert=(0, 0))


class StationSymbolWriter:
    def __init__(self, msp, config: DXFConfig):
        self.msp = msp
        self.cfg = config

    def write(self, station_groups, curves):
        for i, group in enumerate(station_groups):
            if i >= len(curves):
                continue
            curve = curves[i]
            for subgroup in group:
                rows = subgroup[1:] if i != 0 else subgroup
                for row in rows:
                    self._dispatch(row, curve)

    def _dispatch(self, row: StationRow, curve: CurveParams) -> None:
        cfg = self.cfg
        sta_int = int(row.sta)

        # ── 1) 인출선: 라벨 있으면 무조건 (심볼과 독립) ──
        if row.label and cfg.show_curve_label:
            self._write_curve_leader(row, curve)

        # ── 2) 측점 심볼: sta 위치 기준 (라벨 유무 무관) ──
        # 1순위: main_tick
        if cfg.main_tick > 0 and sta_int % cfg.main_tick == 0:
            self._write_main_symbol(row)
            return
        # 2순위: sub_symbol (1000m 배수 제외)
        if (cfg.sub_symbol > 0
                and sta_int % cfg.sub_symbol == 0
                and sta_int % 1000 != 0):
            self._write_sub_symbol(row)
            return
        # 3순위: sub_tick
        if cfg.sub_tick > 0 and sta_int % cfg.sub_tick == 0:
            self._write_aux_tick(row)
            return

    def _write_main_symbol(self, row):
        x, y = row.coord
        coord_math = (y, x)
        ta_math = self._ta_math(row.ta)
        cfg = self.cfg
        km_name, km_color = cfg.layer_km_symbol.name, cfg.layer_km_symbol.color
        sub_name, sub_color = cfg.layer_sub_symbol.name, cfg.layer_sub_symbol.color
        text_name, text_color = cfg.layer_km_text.name, cfg.layer_km_text.color

        self.msp.add_circle(
            coord_math, radius=cfg.km_symbol_radius,           # ✅ 절대값
            dxfattribs={"layer": km_name,
                        "color": km_color}
        )
        self.msp.add_circle(
            coord_math, radius=cfg.sub_symbol_radius,
            dxfattribs={"layer": sub_name,
                        "color": sub_color}
        )

        if cfg.show_km_text:
            km_value = int(row.sta) // 1000
            self.msp.add_text(
                f"{km_value}km",
                dxfattribs={
                    "layer": text_name,
                    "insert": coord_math,
                    "height": cfg.text_height,
                    "color": text_color,
                    "rotation": ta_math,
                },
            )

    def _write_sub_symbol(self, row):
        x, y = row.coord
        coord_math = (y, x)
        ta_math = self._ta_math(row.ta)
        cfg = self.cfg
        sub_name, sub_color = cfg.layer_sub_symbol.name, cfg.layer_sub_symbol.color
        sub_text, sub_text_color = cfg.layer_sub_text.name, cfg.layer_sub_text.color

        self.msp.add_circle(
            coord_math, radius=cfg.sub_symbol_radius,
            dxfattribs={"layer": sub_name,
                        "color": sub_color},
        )

        if cfg.show_sub_text:
            meter = int(row.sta) % 1000
            self.msp.add_text(
                str(meter),
                dxfattribs={
                    "layer": sub_text,
                    "insert": coord_math,
                    "height": cfg.text_height,
                    "color": sub_text_color,
                    "rotation": ta_math,
                },
            )

    def _write_aux_tick(self, row):
        x, y = row.coord
        ta_math = self._ta_math(row.ta)
        half = self.cfg.tick_half_length                    # ✅ 절대값
        lyr = self.cfg.layer_aux_station
        aux_name, aux_color = lyr.name, lyr.color

        start = calculate_destination_coordinates(y, x, ta_math + 90, half)
        end = calculate_destination_coordinates(y, x, ta_math + 90, -half)
        self.msp.add_line(start, end,
                          dxfattribs={"layer": aux_name, "color": aux_color})

    def _write_curve_leader(self, row, curve):
        if not row.label:
            return
        x, y = row.coord
        coord_math = (y, x)
        ta_math = self._ta_math(row.ta)
        cfg = self.cfg

        leader_lyr = cfg.layer_curve_leader
        text_lyr = cfg.layer_curve_text
        leader_lyr_name, leader_lyr_color = leader_lyr.name, leader_lyr.color
        text_lyr_name, text_lyr_color = text_lyr.name, text_lyr.color

        leader_bearing = ta_math + 90 if curve.direction == "LEFT CURVE" else ta_math - 90
        end_point = calculate_destination_coordinates(
            y, x, leader_bearing, cfg.leader_length,       # ✅ 절대값
        )
        self.msp.add_line(coord_math, end_point,
                          dxfattribs={"layer": leader_lyr_name, "color": leader_lyr_color})

        base_label = row.label

        if cfg.curve_label_mode == "label_only":
            text = base_label
        else:
            text = f"{base_label}={format_distance(row.sta, cfg.km_precision)}"

        text_rotation = ta_math - 90
        insert_pos = self._text_insert_point(row, curve, ta_math, end_point)

        self.msp.add_text(text, dxfattribs={
            "layer": text_lyr_name,
            "insert": insert_pos,
            "height": cfg.text_height,
            "color": text_lyr_color,
            "rotation": text_rotation,
        })

    def _text_insert_point(self, row, curve, ta_math, leader_end):
        x, y = row.coord
        cfg = self.cfg
        if curve.direction == "LEFT CURVE":
            return leader_end
        reverse_rot = (ta_math + 90 + 180) if curve.direction == "LEFT CURVE" \
                      else (ta_math - 90 + 180)
        km = row.sta / 1000
        if km < 10:
            offset = cfg.curve_text_offset_far
        elif km < 100:
            offset = cfg.curve_text_offset_mid
        else:
            offset = cfg.curve_text_offset_near
        return calculate_destination_coordinates(y, x, reverse_rot, offset)

    @staticmethod
    def _ta_math(ta): return (450 - ta) % 360


class IPJunctionWriter:
    def __init__(self, msp, config: DXFConfig):
        self.msp = msp
        self.cfg = config

    def write(self, linestring_math):
        junc_lyr = self.cfg.layer_ip_intersect
        text_lyr = self.cfg.layer_ip_text
        short_len = self.cfg.ip_intersect_short              # ✅ 절대값
        long_len = self.cfg.ip_intersect_long

        for i in range(len(linestring_math) - 2):
            x1, y1 = linestring_math[i]
            x2, y2 = linestring_math[i + 1]
            x3, y3 = linestring_math[i + 2]

            v1 = calculate_bearing(x1, y1, x2, y2)
            v2 = calculate_bearing(x2, y2, x3, y3)

            self.msp.add_line(
                calculate_destination_coordinates(x2, y2, v1 + 180, long_len),
                calculate_destination_coordinates(x2, y2, v1, short_len),
                dxfattribs={"layer": junc_lyr.name, "color": junc_lyr.color},
            )
            start_pt = (x2, y2)
            self.msp.add_line(
                start_pt,
                calculate_destination_coordinates(x2, y2, v2, long_len),
                dxfattribs={"layer": junc_lyr.name, "color": junc_lyr.color},
            )
            self.msp.add_text(
                f"IP NO.{i + 1}",
                dxfattribs={
                    "layer": text_lyr.name,
                    "insert": start_pt,
                    "height": self.cfg.text_height,
                    "color": text_lyr.color,
                    "rotation": 0,
                },
            )


class DxfDocument:
    def __init__(self, config: DXFConfig | None = None):     # ✅ scale 인자 없음
        self.config = config or DXFConfig()
        self.doc = ezdxf.new()
        self.msp = self.doc.modelspace()
        self._register_layers()

    def _register_layers(self) -> None:
        base_layers = [
            self.config.layer_fl, self.config.layer_ip_line,
            self.config.layer_ip_intersect, self.config.layer_ip_text,
            self.config.layer_ip_table, self.config.layer_km_symbol,
            self.config.layer_sub_symbol, self.config.layer_km_text,
            self.config.layer_sub_text, self.config.layer_aux_station,
            self.config.layer_curve_leader, self.config.layer_curve_text,
        ]
        for lyr in base_layers:
            if lyr.name and lyr.name not in self.doc.layers:
                self.doc.layers.new(name=lyr.name, dxfattribs={
                    "color": lyr.color, "linetype": lyr.linetype,
                })

    def build(self, coordinates, ip_coords, curves, station_groups):
        ip_points = CoordTransform.list_to_math(ip_coords)
        PolylineBuilder(self.msp, self.config).build(coordinates, ip_points)
        IPBlockWriter(self.doc, self.msp, self.config).write(curves)
        StationSymbolWriter(self.msp, self.config).write(station_groups, curves)
        IPJunctionWriter(self.msp, self.config).write(ip_points)
