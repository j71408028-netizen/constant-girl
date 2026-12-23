# -*- coding: utf-8 -*-
"""三轴运行态快照：坐标 / 参数 / 日常性格 / 事件日志 / 行动点。

报告槽位（B2）与其他来源（B3）共用同一形状与同一套快照恢复口径。
未迁移三轴字段的旧档返回 ``None``，由调用方决定是否保留旧两轴路径。
事件日志保留显式事件字典与版本化探索凭据。闲置回落不写日志。
"""

from dataclasses import dataclass, replace
from typing import Any, Dict, Optional, Tuple

from core import axis_model as am
from core import shallow_layer as sl


@dataclass(frozen=True)
class AxisRuntime:
    """一次三轴事件链所需的运行态快照（不含隐藏状态）。"""

    state: am.AxisState
    params: am.AxisParams
    traits: sl.ShallowTraits
    event_log: Tuple[Dict[str, Any], ...] = ()
    action_points: float = am.NEUTRAL_ACTION_POINTS

    @classmethod
    def from_snapshot(cls, snapshot: Any) -> Optional["AxisRuntime"]:
        """角色快照 → 运行态；未迁移三轴字段的旧档返回 ``None``。"""
        coords = getattr(snapshot, "axis_coordinates", None)
        if not isinstance(coords, (list, tuple)) or len(coords) != am.AXIS_COUNT:
            return None
        try:
            state = am.AxisState(tuple(float(c) for c in coords))
        except (TypeError, ValueError):
            return None
        params = am.params_from_snapshot(getattr(snapshot, "axis_params", None))
        traits = sl.traits_from_personality(getattr(snapshot, "personality", None))
        log = tuple(entry for entry in
                    (getattr(snapshot, "axis_event_log", None) or ())
                    if isinstance(entry, dict))
        try:
            action_points = float(
                getattr(snapshot, "action_points", am.NEUTRAL_ACTION_POINTS))
        except (TypeError, ValueError):
            action_points = am.NEUTRAL_ACTION_POINTS
        return cls(state=state, params=params, traits=traits,
                   event_log=log, action_points=action_points)

    def with_event(self, state: am.AxisState,
                   log_entry: Dict[str, Any]) -> "AxisRuntime":
        """以事件后的坐标与日志条目构造下一拍运行态。"""
        return replace(self, state=state,
                       event_log=self.event_log + (log_entry,))


def initial_axis_fields(personality: Any) -> Dict[str, Any]:
    """新建三轴角色的独立初始化字段：参数、出生读数与空日志。

    与旧档一次映射（``migrate_snapshot_for_axis``）分开：新档直接读心智
    模型三轴列，未定基线取中性 2.5、显式 0 保留为合法下界，有符号探索深度
    经 ``rhc.alpha_a`` 进入参数快照。旧两轴演化行由建角方另写，供回退旧轨。
    """
    from services.state_service import StateService

    params = StateService.axis_params_for_character(personality)
    return {
        "axis_coordinates": am.initial_state(params).coordinates,
        "axis_params": am.params_to_snapshot(params),
        "axis_event_log": [],
    }


@dataclass(frozen=True)
class AxisPreview:
    """无档案三轴临时试跑结果：报告、未落盘的工作快照与结算凭据。"""

    report: Any
    state: Any
    batch: Dict[str, Any]
    request_id: str
    uploaded_image: str = ""


__all__ = ["AxisRuntime", "AxisPreview", "initial_axis_fields"]
