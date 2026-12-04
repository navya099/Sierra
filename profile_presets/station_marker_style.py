"""Station marker dimensions in final DXF modelspace units."""
from dataclasses import dataclass, fields
import math


@dataclass(frozen=True)
class StationMarkerStyle:
    # Lower endpoint to circle centre, then circle centre to upper endpoint.
    line_before: float = 71.4
    line_after: float = 226.9
    radius: float = 14.0
    name_height: float = 25.0
    station_height: float = 15.0
    text_offset: float = 33.0
    name_offset: float = 8.1
    station_offset: float = 23.2


def validate_station_marker_style(value):
    path = 'layout.annotations.station_marker'
    names = tuple(field.name for field in fields(StationMarkerStyle))
    if not isinstance(value, dict) or value.keys() != set(names):
        raise ValueError(f'{path}: expected {", ".join(names)}')
    for key, number in value.items():
        if type(number) not in (int, float) or not math.isfinite(number) or number <= 0:
            raise ValueError(f'{path}.{key}: finite positive number required')
    return StationMarkerStyle(**value)


def station_marker_style_from_preset(preset, horizontal_scale):
    annotations = (preset or {}).get('layout', {}).get('annotations', {})
    if 'station_marker' in annotations:
        return validate_station_marker_style(annotations['station_marker'])
    ratio = horizontal_scale / 5000.0
    return StationMarkerStyle(**{field.name: field.default * ratio for field in fields(StationMarkerStyle)})
