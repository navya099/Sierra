"""Constants used in single-track horizontal alignment calculations."""


class Config:
    DEFAULT_UNIT = 20
    DEFAULT_START_STA = 0.0
    DEFAULT_MAX_V = 250

    # 계산 상수
    CANT_COEFFICIENT = 11.8       # 캔트 계산 계수
    M_FALLBACK_COEFFICIENT = 7.31  # M값 폴백 계수
    M_ROUNDING = 50
    V_ROUNDING = 10
    Z_ROUNDING = 10
    COORD_PRECISION = 4
    KM_PRECISION = 2
    DIMENSION_PRECISION = 3

# 설계속도별 M값 테이블
M_VALUE_TABLE: dict[int, float] = {
    70: 600,
    120: 900,
    150: 1100,
    200: 1450,
    250: 1850,
    300: 2200,
    350: 2550,
    400: 2950,
}
