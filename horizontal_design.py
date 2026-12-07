"""Inputs for Sierra's first-stage single-track horizontal design."""
from dataclasses import dataclass
import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ezdxf.document import Drawing
    from myalignment.alignment import Alignment

CURVE_TYPES = {'단곡선': 'simplecurve', '완화곡선': 'cubic'}


@dataclass(frozen=True)
class HorizontalDesign:
    # Input order: Easting, Northing, radius in metres.
    ip_rows: tuple[tuple[float, float, float], ...]
    start_sta: float = 0.0
    design_speed: int = 250
    station_interval: int = 20
    ballast: str = '자갈도상'
    curve_types: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class HorizontalPlan:
    document: 'Drawing'
    alignment_data: dict
    station_origin: float
    centerline: list[tuple[float, float]]
    centerline_width: float
    axis: 'Alignment | None' = None


def load_horizontal_design(data):
    if data is None:
        return None
    keys = {'ip_rows', 'start_sta', 'design_speed', 'station_interval', 'ballast'}
    if not isinstance(data, dict) or not keys <= data.keys() <= keys | {'curve_types'}:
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

    overrides = {}
    curve_types = data.get('curve_types', ())
    if not isinstance(curve_types, (list, tuple)):
        raise ValueError('IP별 곡선 형식 목록을 확인하세요.')
    for entry in curve_types:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise ValueError('IP 번호와 곡선 형식을 확인하세요.')
        index, kind = entry
        if type(index) is not int or not 1 <= index < len(rows) - 1 or index in overrides:
            raise ValueError(f'곡선 형식의 IP 번호가 올바르지 않거나 중복되었습니다: {index}')
        if kind not in CURVE_TYPES.values() or rows[index][2] == 0:
            raise ValueError(f'IP {index}: 곡선 형식과 반경을 확인하세요.')
        overrides[index] = kind

    origin = number(data['start_sta'], '시작 측점')
    if origin < 0:
        raise ValueError('시작 측점은 0 이상이어야 합니다.')
    if data['ballast'] not in ('자갈도상', '콘크리트도상'):
        raise ValueError('도상 종류를 확인하세요.')
    return HorizontalDesign(
        tuple(rows), origin, positive_int('design_speed', '설계속도'),
        positive_int('station_interval', '측점 간격'), data['ballast'],
        tuple(sorted(overrides.items())),
    )
