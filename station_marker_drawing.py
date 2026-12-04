"""Draw a station callout at the centre point of an alignment."""
from ezdxf.enums import TextEntityAlignment

from structure_label import station_label


def markers_on_sheet(markers, start, end, *, last_sheet):
    tolerance = 1e-7
    stop = end + tolerance if last_sheet else end - tolerance
    return tuple(marker for marker in markers if start - tolerance <= marker.sta < stop)


def draw_station_marker(doc, marker, point, *, style, layer, bounds, station_prefix):
    msp = doc.modelspace()
    if layer not in doc.layers:
        doc.layers.new(layer, dxfattribs={'color': 1})
    if 'KOREAN' not in doc.styles:
        doc.styles.new('KOREAN', dxfattribs={'font': 'malgun.ttf'})

    x, y = point
    radius = style.radius
    left, right = bounds
    to_right = right - x >= x - left
    before, after = (style.line_before, style.line_after) if to_right else (style.line_after, style.line_before)
    attribs = {'layer': layer, 'color': 1}
    msp.add_line((max(left, x - before), y), (min(right, x + after), y), dxfattribs=attribs)
    msp.add_circle(point, radius, dxfattribs=attribs)
    hatch = msp.add_hatch(color=1, dxfattribs={'layer': layer})
    # The positive bulge from the left endpoint to the right traces the lower half.
    hatch.paths.add_polyline_path([(x - radius, y, 1.0), (x + radius, y, 0.0)], is_closed=True)

    text_x = x + (style.text_offset if to_right else -style.text_offset)
    align = TextEntityAlignment.LEFT if to_right else TextEntityAlignment.RIGHT
    for label, height, baseline in (
        (marker.name, style.name_height, y + style.name_offset),
        (station_label(marker.sta, station_prefix), style.station_height, y - style.station_offset),
    ):
        text = msp.add_text(label, dxfattribs=attribs | {'height': height, 'style': 'KOREAN'})
        text.set_placement((text_x, baseline), align=align)
