# -*- coding: utf-8 -*-
"""双轨开关与旧档一次写入（工作包 B4）。

新轨探索按可见行动逐轴更新。独立的显式事件接口保留原内核。默认走旧路径，
直到真实三轴语料复标完成；设置键 ``axis_track`` 缺省或非法值均回退到构建常量。

切到新轨时，旧档按 B1 映射一次写入三轴坐标和参数，已有事件日志保留；已有
合法坐标的档案不改写，坏值按旧档重映射。旧两轴字段、深度与演化表一律不动，
回退旧轨时仍读原值；本模块只负责迁移决策，不改报告主路径的推进算法。
"""

from typing import Any, Dict, Optional, Tuple

from core import axis_model as am

TRACK_LEGACY = "legacy"
TRACK_AXIS = "axis"
TRACK_SETTING_KEY = "axis_track"
#: 构建期兜底：缺省设置或未识别的值都回到旧两轴。
DEFAULT_TRACK = TRACK_LEGACY


def resolve_track(settings: Optional[Dict[str, Any]] = None) -> str:
    """设置 → 轨道 id；不读任何 RHC 开关，非法值一律回退旧轨。"""
    value = (settings or {}).get(TRACK_SETTING_KEY, DEFAULT_TRACK)
    return value if value in (TRACK_LEGACY, TRACK_AXIS) else DEFAULT_TRACK


def is_axis_track(settings: Optional[Dict[str, Any]] = None) -> bool:
    """是否走新三轴轨；默认 ``False``。"""
    return resolve_track(settings) == TRACK_AXIS


def axis_projection(coords) -> Tuple[float, float]:
    """三轴坐标 → 旧二维展示投影 ``(接触, 俯视)``。

    只供旧报告文本 / 现有图表 / 终局门兼容口径临时读取，不是三轴语义结论；
    选池与事件推进不读本投影。缺值按中性坐标补齐。
    """
    values = tuple(float(c) for c in coords) if coords is not None else ()
    contact = values[0] if len(values) > 0 else am.NEUTRAL_COORDINATE
    regard = values[2] if len(values) > 2 else am.NEUTRAL_COORDINATE
    return contact, regard


def migrate_snapshot_for_axis(snapshot: Any) -> bool:
    """旧档一次写入：按 B1 映射三轴字段，返回是否实际写入。

    合法坐标已存在视为已迁移，不重复写；坏值（长度不符 / 非数值）按旧档重映射。
    只写三个新字段，不反写旧两轴、深度、演化表或行动点，落盘由调用方负责。
    """
    from services.state_service import StateService

    coords = getattr(snapshot, "axis_coordinates", None)
    if isinstance(coords, (list, tuple)) and len(coords) == am.AXIS_COUNT:
        try:
            if all(am.MIN_COORDINATE <= float(c) <= am.MAX_COORDINATE for c in coords):
                return False
        except (TypeError, ValueError, OverflowError):
            pass
    fields = StateService.axis_runtime_from_legacy(snapshot)
    snapshot.axis_coordinates = fields["axis_coordinates"]
    snapshot.axis_params = fields["axis_params"]
    if not isinstance(getattr(snapshot, "axis_event_log", None), list):
        snapshot.axis_event_log = []
    return True


__all__ = [
    "TRACK_LEGACY", "TRACK_AXIS", "TRACK_SETTING_KEY", "DEFAULT_TRACK",
    "resolve_track", "is_axis_track", "migrate_snapshot_for_axis",
]
