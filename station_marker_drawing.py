"""Draw a station callout at the centre point of an alignment."""
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import Vec2

from structure_label import station_label


def markers_on_sheet(markers, start, end, *, last_sheet):
    tolerance = 1e-7
    stop = end + tolerance if last_sheet else end - tolerance
    return tuple(marker for marker in markers if start - tolerance <= marker.sta < stop)


def draw_station_marker(doc, marker, point, *, tangent, style, layer, clip_axis, station_prefix):
    msp = doc.modelspace()
    if layer not in doc.layers:
        doc.layers.new(layer, dxfattribs={'color': 1})
    if 'KOREAN' not in doc.styles:
        doc.styles.new('KOREAN', dxfattribs={'font': 'malgun.ttf'})

    center = Vec2(point)
    tangent = Vec2(tangent).normalize()
    axis = Vec2(-tangent.y, tangent.x)
    # Keep the label reading toward the top of the sheet.
    if axis.y < 0 or (axis.y == 0 and axis.x < 0):
        axis = -axis
    name_side = Vec2(-axis.y, axis.x)
    radius = style.radius
    attribs = {'layer': layer, 'color': 1}
    segment = clip_axis(center - axis * style.line_before, center + axis * style.line_after)
    if segment is not None and not Vec2(segment[0]).isclose(segment[1]):
        msp.add_line(*segment, dxfattribs=attribs)
    msp.add_circle(point, radius, dxfattribs=attribs)
    hatch = msp.add_hatch(color=1, dxfattribs={'layer': layer})
    start = center - axis * radius
    end = center + axis * radius
    hatch.paths.add_polyline_path([(start.x, start.y, 1.0), (end.x, end.y, 0.0)], is_closed=True)

    name = marker.name if marker.name.endswith('정거장') else f'{marker.name}정거장'
    baseline = center + axis * style.text_offset
    for label, height, offset in (
        (name, style.name_height, style.name_offset),
        (station_label(marker.sta, station_prefix), style.station_height, -style.station_offset),
    ):
        text = msp.add_text(label, dxfattribs=attribs | {
            'height': height, 'style': 'KOREAN', 'rotation': axis.angle_deg % 360,
        })
        text.set_placement(baseline + name_side * offset, align=TextEntityAlignment.LEFT)
