"""Exact osu! / osu-framework easing functions (IDs 0 through 34)."""
from __future__ import annotations

import math

_HALF_PI = math.pi * 0.5
_BACK_CONST = 1.70158
_BACK_CONST_INOUT = _BACK_CONST * 1.525


def _bounce_out(t: float) -> float:
    if t < 1.0 / 2.75:
        return 7.5625 * t * t
    if t < 2.0 / 2.75:
        t -= 1.5 / 2.75
        return 7.5625 * t * t + 0.75
    if t < 2.5 / 2.75:
        t -= 2.25 / 2.75
        return 7.5625 * t * t + 0.9375
    t -= 2.625 / 2.75
    return 7.5625 * t * t + 0.984375


def _elastic_out(t: float, period: float = 0.3) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return math.pow(2.0, -10.0 * t) * math.sin((t - period * 0.25) * (2.0 * math.pi) / period) + 1.0


def apply_easing(easing_id: int, t: float) -> float:
    """Evaluate osu! storyboard easing ID ``0..34`` for normalized time ``t`` in ``[0, 1]``."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0

    e = int(easing_id)
    if e <= 0:
        return t
    # 1: Out (QuadOut), 2: In (QuadIn), 3: InQuad, 4: OutQuad, 5: InOutQuad
    if e == 1 or e == 4:
        return -t * (t - 2.0)
    if e == 2 or e == 3:
        return t * t
    if e == 5:
        if t < 0.5:
            return 2.0 * t * t
        t2 = t * 2.0 - 1.0
        return -0.5 * (t2 * (t2 - 2.0) - 1.0)
    # 6: InCubic, 7: OutCubic, 8: InOutCubic
    if e == 6:
        return t * t * t
    if e == 7:
        u = t - 1.0
        return u * u * u + 1.0
    if e == 8:
        t2 = t * 2.0
        if t2 < 1.0:
            return 0.5 * t2 * t2 * t2
        t2 -= 2.0
        return 0.5 * (t2 * t2 * t2 + 2.0)
    # 9: InQuart, 10: OutQuart, 11: InOutQuart
    if e == 9:
        return t * t * t * t
    if e == 10:
        u = t - 1.0
        return -(u * u * u * u - 1.0)
    if e == 11:
        t2 = t * 2.0
        if t2 < 1.0:
            return 0.5 * t2 * t2 * t2 * t2
        t2 -= 2.0
        return -0.5 * (t2 * t2 * t2 * t2 - 2.0)
    # 12: InQuint, 13: OutQuint, 14: InOutQuint
    if e == 12:
        return t * t * t * t * t
    if e == 13:
        u = t - 1.0
        return u * u * u * u * u + 1.0
    if e == 14:
        t2 = t * 2.0
        if t2 < 1.0:
            return 0.5 * t2 * t2 * t2 * t2 * t2
        t2 -= 2.0
        return 0.5 * (t2 * t2 * t2 * t2 * t2 + 2.0)
    # 15: InSine, 16: OutSine, 17: InOutSine
    if e == 15:
        return 1.0 - math.cos(t * _HALF_PI)
    if e == 16:
        return math.sin(t * _HALF_PI)
    if e == 17:
        return 0.5 * (1.0 - math.cos(math.pi * t))
    # 18: InExpo, 19: OutExpo, 20: InOutExpo
    if e == 18:
        return math.pow(2.0, 10.0 * (t - 1.0)) + 0.0009765625 * (t - 1.0)
    if e == 19:
        return -math.pow(2.0, -10.0 * t) + 1.0 + 0.0009765625 * t
    if e == 20:
        t2 = t * 2.0
        if t2 < 1.0:
            return 0.5 * math.pow(2.0, 10.0 * (t2 - 1.0))
        return 0.5 * (-math.pow(2.0, -10.0 * (t2 - 1.0)) + 2.0)
    # 21: InCirc, 22: OutCirc, 23: InOutCirc
    if e == 21:
        return 1.0 - math.sqrt(max(0.0, 1.0 - t * t))
    if e == 22:
        u = t - 1.0
        return math.sqrt(max(0.0, 1.0 - u * u))
    if e == 23:
        t2 = t * 2.0
        if t2 < 1.0:
            return 0.5 * (1.0 - math.sqrt(max(0.0, 1.0 - t2 * t2)))
        t2 -= 2.0
        return 0.5 * (math.sqrt(max(0.0, 1.0 - t2 * t2)) + 1.0)
    # 24: InElastic, 25: OutElastic, 26: OutElasticHalf, 27: OutElasticQuarter, 28: InOutElastic
    if e == 24:
        return -math.pow(2.0, 10.0 * (t - 1.0)) * math.sin(((t - 1.0) - 0.075) * (2.0 * math.pi) / 0.3)
    if e == 25:
        return _elastic_out(t, 0.3)
    if e == 26:
        return math.pow(2.0, -10.0 * t) * math.sin((0.5 * t - 0.075) * (2.0 * math.pi) / 0.3) + 1.0
    if e == 27:
        return math.pow(2.0, -10.0 * t) * math.sin((0.25 * t - 0.075) * (2.0 * math.pi) / 0.3) + 1.0
    if e == 28:
        t2 = t * 2.0 - 1.0
        if t2 < 0.0:
            return -0.5 * math.pow(2.0, 10.0 * t2) * math.sin((t2 - 0.1125) * (2.0 * math.pi) / 0.45)
        return 0.5 * math.pow(2.0, -10.0 * t2) * math.sin((t2 - 0.1125) * (2.0 * math.pi) / 0.45) + 1.0
    # 29: InBack, 30: OutBack, 31: InOutBack
    if e == 29:
        return t * t * ((_BACK_CONST + 1.0) * t - _BACK_CONST)
    if e == 30:
        u = t - 1.0
        return u * u * ((_BACK_CONST + 1.0) * u + _BACK_CONST) + 1.0
    if e == 31:
        t2 = t * 2.0
        if t2 < 1.0:
            return 0.5 * (t2 * t2 * ((_BACK_CONST_INOUT + 1.0) * t2 - _BACK_CONST_INOUT))
        t2 -= 2.0
        return 0.5 * (t2 * t2 * ((_BACK_CONST_INOUT + 1.0) * t2 + _BACK_CONST_INOUT) + 2.0)
    # 32: InBounce, 33: OutBounce, 34: InOutBounce
    if e == 32:
        return 1.0 - _bounce_out(1.0 - t)
    if e == 33:
        return _bounce_out(t)
    if e == 34:
        if t < 0.5:
            return 0.5 * (1.0 - _bounce_out(1.0 - 2.0 * t))
        return 0.5 * _bounce_out(2.0 * t - 1.0) + 0.5

    return t
