"""Inputs for Sierra's first-stage single-track horizontal design."""
from dataclasses import dataclass
import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ezdxf.document import Drawing


@dataclass(frozen=True)
class HorizontalDesign:
    # Match Tacoma's input order: Easting, Northing, radius metres.
    ip_rows: tuple[tuple[float, float, float], ...]
    start_sta: float = 0.0
    design_speed: int = 250
    station_interval: int = 20
    ballast: str = '자갈도상'


@dataclass(frozen=True)
class HorizontalPlan:
    document: 'Drawing'
    alignment_data: dict
    station_origin: float
    centerline: list[tuple[float, float]]
    centerline_width: float


def load_horizontal_design(data):
    if data is None:
        return None
    keys = {'ip_rows', 'start_sta', 'design_speed', 'station_interval', 'ballast'}
    if not isinstance(data, dict) or data.keys() != keys:
        raise ValueError('평면선형 설계 입력 형식이 올바르지 않습니다.')

    def number(value, label):
        try:
            if type(value) not in (float, int, str):
                raise ValueError
            number = float(value)
            if not math.isfinite(number):
                raise ValueError
        except (ValueError, OverflowError):
            raise ValueError(f'{label}: 유한한 숫자를 입력하세요.') from None
        return number

    def positive_int(key, label):
        value = number(data[key], label)
        if value <= 0 or not value.is_integer():
            raise ValueError(f'{label}: 양의 정수를 입력하세요.')
        return int(value)

    raw = data['ip_rows']
    if not isinstance(raw, (list, tuple)) or len(raw) < 3:
        raise ValueError('BP·EP를 포함해 평면선형에 좌표 3개 이상이 필요합니다.')
    rows = []
    for i, row in enumerate(raw, 1):
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise ValueError(f'{i}행: E, N, R 순서로 입력하세요.')
        east, north, radius = (number(value, f'{i}행 {label}') for label, value in zip('ENR', row))
        if rows and (east, north) == rows[-1][:2]:
            raise ValueError(f'{i}행: 인접 좌표가 같습니다.')
        if radius < 0:
            raise ValueError(f'{i}행: 반경은 0 이상이어야 합니다.')
        rows.append((east, north, radius))
    if rows[0][2] or rows[-1][2]:
        raise ValueError('BP와 EP의 반경은 0으로 입력하세요.')

    origin = number(data['start_sta'], '시작 측점')
    if origin < 0:
        raise ValueError('시작 측점은 0 이상이어야 합니다.')
    if data['ballast'] not in ('자갈도상', '콘크리트도상'):
        raise ValueError('도상 종류를 확인하세요.')
    return HorizontalDesign(
        tuple(rows), origin, positive_int('design_speed', '설계속도'),
        positive_int('station_interval', '측점 간격'), data['ballast'],
    )
