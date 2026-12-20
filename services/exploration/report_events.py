# -*- coding: utf-8 -*-
"""报告槽位的三轴事件闭环（工作包 B2）：选中描述 → 轴位移 → 槽位数值。

一次报告槽位在描述选中之后的固定链路::

    选中描述(type, step) → EventInput(source="report", rule="report.quip")
    → 从事件日志派生同类型历史次数 → StateService.axis_apply_event
    → AP 成本（身心耐受，仍由 StateService.consume_action_points 结算）
    → 环境因子 / 伤亡（按原选中条目与文本） → 槽位数值 → 展示替换（后续层）

与 2.x 报告 / 新闻形态改造的边界：

- 本模块只消费**已选中条目**的 ``text / type / rating / step`` 与三轴运行态，
  不重写选取、预算、条数与文本拼装；2.2 的共享条目对象与 2.3 的预算模型可
  直接把它产出的 ``slot_fields`` 并进槽位，不改事件语义。
- ``rating`` 只作条目属性透传，不进入资格过滤、方向、强度、重复计数、环境
  因子或伤亡；成人内容展示替换由展示策略层（工作包 C / 共享渲染器）在数值
  读取之后单独执行。
- 不新增隐藏状态：同类型历史次数只从既有事件日志按默认 24h 窗口派生；事件
  结果按 ``StateService.axis_log_entry`` 落盘，字段由 ``log_fields()`` 统一提供。
- ``mode`` / ``allowed_axes`` 不在此处硬写；``exclusive`` 仅由类型登记表的预设
  （或将来显式事件意图）决定，未登记类型按 ``general`` 零方向并保留警告。
"""

import datetime
import math
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

from core import axis_model as am
from core import shallow_layer as sl
from core.behavior_runtime import get_runtime
from core.logic import compute_casualty, compute_environment_factor
from core.resource_spec import DEFAULT_CONTENT_RATING
from services.state_service import StateService


def _report_model(key: str, default: float) -> float:
    """读取 ``report.model.*`` 常量；报告模块尚未加载时落到同值默认。"""
    value = get_runtime().resolve_value(key)
    return default if value is None else float(value)


def _safe_step(value: Any) -> Optional[float]:
    """条目步进覆盖值清洗：空 / 非数值 / 非有限值按缺省处理。"""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _selection_field(selection: Any, key: str, default: Any = None) -> Any:
    """兼容条目对象 / 字典：2.2 条目形状落地前后都可消费。"""
    if isinstance(selection, Mapping):
        return selection.get(key, default)
    return getattr(selection, key, default)


@dataclass(frozen=True)
class ReportAxisRuntime:
    """报告槽位事件链所需的三轴运行态快照（状态 / 参数 / 日常性格 / 日志）。"""

    state: am.AxisState
    params: am.AxisParams
    traits: sl.ShallowTraits
    event_log: Tuple[Dict[str, Any], ...] = ()
    action_points: float = am.NEUTRAL_ACTION_POINTS

    @classmethod
    def from_snapshot(cls, snapshot: Any) -> Optional["ReportAxisRuntime"]:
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


@dataclass(frozen=True)
class ReportSlotEvent:
    """一个报告槽位经三轴事件闭环后的结果与槽位数值。"""

    runtime: ReportAxisRuntime
    result: sl.ShallowEventResult
    log_entry: Dict[str, Any]
    prior_same_type_count: int
    coordinates_before: am.AxisVector
    coordinates_after: am.AxisVector
    derived_destruction: float
    step: float
    environment_factor: float
    casualty_increase: float
    slot_fields: Dict[str, Any]


def apply_report_slot_event(
        runtime: ReportAxisRuntime,
        selection: Any,
        height: float,
        *,
        at: Optional[str] = None,
        rule: str = "report.quip",
        registry: Optional[Mapping[str, sl.EventTypeSpec]] = None,
        step_fallback: Optional[float] = None,
        env_factor_fallback: Optional[float] = None,
) -> ReportSlotEvent:
    """执行一条已选描述的三轴事件与槽位数值结算。

    顺序固定：事件载荷（类型 / 步进覆盖 / 来源 / 规则）→ 从日志派生同类型历史
    次数 → 方向解析 + 浅层逐轴阻尼 + 位移 → 派生破坏 → 环境因子 / 伤亡（按原
    选中文本）。展示替换不在此处发生。

    ``selection`` 可为 :class:`services.exploration.quips.QuipSelection` 或含同名
    键的映射；``at`` 为本次事件时间（缺省当前时间），同时用于重复计数与日志戳。
    """
    text = str(_selection_field(selection, "text", "") or "")
    raw_type = _selection_field(selection, "type", None)
    event_type = (str(raw_type).strip() if raw_type is not None else "") or None
    rating = (str(_selection_field(selection, "rating", "")
                  or DEFAULT_CONTENT_RATING))
    raw_step = _selection_field(selection, "step", None)
    event_input = sl.EventInput(
        type=event_type,
        step_size=_safe_step(raw_step),
        source="report",
        rule=rule,
    )

    stamp = at or datetime.datetime.now().isoformat()
    probe = sl.resolve_event(event_input, prior_same_type_count=0,
                             registry=registry)
    prior_count = StateService.axis_prior_same_type_count(
        runtime.event_log, probe.type_id, at=stamp)
    result = StateService.axis_apply_event(
        runtime.state, runtime.params, runtime.traits, event_input,
        action_points=runtime.action_points,
        prior_same_type_count=prior_count, registry=registry)
    log_entry = StateService.axis_log_entry(result, at=stamp)
    coordinates_before = runtime.state.coordinates
    coordinates_after = result.state.coordinates
    derived_destruction = StateService.axis_derived_destruction(
        coordinates_after, runtime.params)

    fallback_step = (_report_model("report.model.step_fallback", 0.05)
                     if step_fallback is None else float(step_fallback))
    selected_step = _safe_step(raw_step)
    slot_step = (selected_step if selected_step is not None and selected_step > 0
                 else fallback_step)
    fallback_env = (_report_model("report.model.env_factor_fallback", 0.3)
                    if env_factor_fallback is None
                    else float(env_factor_fallback))
    environment_factor = (compute_environment_factor(text) if text
                          else fallback_env)
    casualty_increase = compute_casualty(
        height, slot_step, derived_destruction, text, environment_factor)

    slot_fields = {
        "type": probe.requested_type,
        "event_type": probe.type_id,
        "rating": rating,
        "axis_coordinates_before": coordinates_before,
        "axis_coordinates": coordinates_after,
        "derived_destruction": derived_destruction,
        "event_step": probe.step_size,
        "effective_step": result.resolved.effective_step,
        "repeat_count": result.resolved.repeat_count,
        "repeat_ratio": result.resolved.repeat_ratio,
        "step": slot_step,
        "environment_factor": environment_factor,
        "casualty_increase": casualty_increase,
        "rule": rule,
        "warnings": result.resolved.warnings,
    }
    updated = ReportAxisRuntime(
        state=result.state, params=runtime.params, traits=runtime.traits,
        event_log=runtime.event_log + (log_entry,),
        action_points=runtime.action_points)
    return ReportSlotEvent(
        runtime=updated, result=result, log_entry=log_entry,
        prior_same_type_count=prior_count,
        coordinates_before=coordinates_before,
        coordinates_after=coordinates_after,
        derived_destruction=derived_destruction,
        step=slot_step, environment_factor=environment_factor,
        casualty_increase=casualty_increase, slot_fields=slot_fields)
