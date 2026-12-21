# -*- coding: utf-8 -*-
"""新轨三轴选池：适用状态匹配与三轴邻域距离（纯函数，无副作用）。

描述条目的 ``axis_applicable`` 是 ``(contact, exposure, regard)`` 适用档三元组，
取值 1~4 或 ``None``（该轴通配）。当前三轴坐标是 0~4.5 浮点；本模块直接用
「坐标 − 适用档」的欧氏距离，与旧二维选池的邻域半径 2.0 同口径。缺字段或形状
异常的旧条目按全通配处理，保证未复标的旧风格仍可用。

本模块只提供距离与命中判据；候选资格的车道 / 屏蔽词 / tag / 姿态过滤仍在
``services.exploration.quips`` 里统一执行。
"""

import math
from typing import Sequence, Tuple

#: 三轴邻域半径，与旧二维选池 ``dist <= 2.0`` 一致。
AXIS_POOL_RADIUS = 2.0

AxisCoords = Tuple[float, float, float]


def axis_pool_distance(coords: Sequence[float], applicable) -> float:
    """当前三轴坐标到条目适用状态的距离；``None`` 轴通配，不贡献距离。

    形状不对或缺字段的旧条目返回 0（全通配），与旧二维选池「无额外门槛」一致。
    """
    if not isinstance(applicable, (list, tuple)) or len(applicable) != 3:
        return 0.0
    total = 0.0
    for index, level in enumerate(applicable):
        if level is None:
            continue
        try:
            number = float(level)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(number):
            continue
        delta = float(coords[index]) - number
        total += delta * delta
    return math.sqrt(total)


def axis_pool_matches(coords: Sequence[float], applicable,
                     radius: float = AXIS_POOL_RADIUS) -> bool:
    """条目是否落在当前三轴坐标的适用邻域内。"""
    return axis_pool_distance(coords, applicable) <= radius


__all__ = ["AXIS_POOL_RADIUS", "axis_pool_distance", "axis_pool_matches"]
