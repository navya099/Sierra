"""Station centre points stored with the project and used in drawing output."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class StationMarker:
    name: str
    sta: float

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or not self.name.isprintable():
            raise ValueError('정거장명을 한 줄로 입력하세요.')
        if type(self.sta) not in (float, int):
            raise ValueError('정거장 측점을 숫자로 입력하세요.')
        try:
            sta = float(self.sta)
        except OverflowError as exc:
            raise ValueError('정거장 측점은 유한한 숫자여야 합니다.') from exc
        if not math.isfinite(sta):
            raise ValueError('정거장 측점은 유한한 숫자여야 합니다.')
        object.__setattr__(self, 'name', self.name.strip())
        object.__setattr__(self, 'sta', sta)


def load_station_markers(data):
    if not isinstance(data, list):
        raise ValueError('정거장 위치 목록 형식이 올바르지 않습니다.')
    markers = []
    seen = set()
    for row in data:
        if not isinstance(row, dict) or row.keys() != {'name', 'sta'}:
            raise ValueError('정거장명과 측점을 확인하세요.')
        marker = StationMarker(**row)
        if marker.sta in seen:
            raise ValueError(f'정거장 측점이 중복됩니다: {marker.sta:g}m')
        seen.add(marker.sta)
        markers.append(marker)
    return tuple(sorted(markers, key=lambda marker: marker.sta))
