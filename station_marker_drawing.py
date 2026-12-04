"""Draw a station callout at the centre point of an alignment."""
from ezdxf.enums import TextEntityAlignment

from combined_plan_profile.titleblock_attributes_v1_9a import format_station


def markers_on_sheet(markers, start, end, *, last_sheet):
    tolerance = 1e-7
    stop = end + tolerance if last_sheet else end - tolerance
    return tuple(marker for marker in markers if start - tolerance <= marker.sta < stop)


def draw_station_marker(doc, marker, point, *, factor, layer, label_y, label_bounds):
    msp = doc.modelspace()
    if layer not in doc.layers:
        doc.layers.new(layer, dxfattribs={'color': 4})
    if 'KOREAN' not in doc.styles:
        doc.styles.new('KOREAN', dxfattribs={'font': 'malgun.ttf'})

    x, y = point
    radius = 1.5 * factor
    left, right = label_bounds
    label = f'{marker.name}  {format_station(marker.sta)}'
    to_right = right - x >= x - left
    leader_x = min(right, max(left, x + (6 if to_right else -6) * factor))
    placement = TextEntityAlignment.MIDDLE_LEFT if to_right else TextEntityAlignment.MIDDLE_RIGHT
    msp.add_circle(point, radius, dxfattribs={'layer': layer})
    msp.add_line(point, (leader_x, label_y), dxfattribs={'layer': layer})
    text = msp.add_text(label, dxfattribs={'layer': layer, 'height': 2.5 * factor, 'style': 'KOREAN'})
    text.set_placement((leader_x, label_y), align=placement)
