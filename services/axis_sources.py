# -*- coding: utf-8 -*-
"""其他来源的三轴事件入口（工作包 B3）：只给类型，不给方向。

覆盖 ``dungeon`` / ``landmark`` / ``world`` / ``chat`` / ``system`` 五类来源。
方向的唯一维护处仍是 ``core.shallow_layer.EVENT_TYPES``；本模块不接受方向
向量或目标格，也不把聊天好感、紧张度映射成俯视事件——好感等身份基座仍留在
``services/chat/coordinates.py`` 的派生通道。

闲置与离线回落没有方向事件，统一走 :func:`settle_source_idle` → ``axis_settle_idle``：
每拍比例读 ``falloff_ratio(σ)``，``baseline=None`` 的轴不回落，AP<50 的额外一拍
沿用同一比例。事件日志只记录事件，闲置拍不写进日志。

与 2.x 形态改造的边界：只产出事件结果与数值字段，不产出展示文本、不读
``rating``；副本的伤亡与解锁仍按既有结算结果处理；新闻链路不接本模块；默认
主路径未切换（B4），本模块是供将来触发器 / 地标 / 世界入口调用的独立服务。
"""

import datetime
import math
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Optional, Tuple

from core import axis_model as am
from core import shallow_layer as sl
from services.axis_runtime import AxisRuntime
from services.state_service import StateService


@dataclass(frozen=True)
class SourcePolicy:
    """来源的事件意图约束：默认模式与是否允许显式 ``exclusive``。

    ``default_mode`` 为 ``None`` 表示沿用类型登记表的默认意图（副本与系统
    修正可以锁定轴）；其余来源一律 ``natural``，即使类型登记表将来出现
    ``exclusive`` 预设也不跟着锁轴。
    """

    source: str
    default_mode: Optional[str] = None
    allows_exclusive: bool = False


SOURCE_POLICIES: Dict[str, SourcePolicy] = {
    "dungeon": SourcePolicy("dungeon", allows_exclusive=True),
    "landmark": SourcePolicy("landmark", default_mode=am.MODE_NATURAL),
    "world": SourcePolicy("world", default_mode=am.MODE_NATURAL),
    "chat": SourcePolicy("chat", default_mode=am.MODE_NATURAL),
    "system": SourcePolicy("system", allows_exclusive=True),
}


def _safe_step(value: Any) -> Optional[float]:
    """强度覆盖清洗：空 / 非数值 / 非有限值按类型默认处理。"""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


@dataclass(frozen=True)
class SourceEventRequest:
    """一条来源事件的载荷：类型 + 可选强度 / 意图，没有方向向量入口。"""

    source: str
    event_type: str = sl.DEFAULT_EVENT_TYPE
    step_size: Optional[float] = None
    mode: Optional[str] = None
    allowed_axes: Optional[Tuple[bool, bool, bool]] = None
    rule: str = ""
    tags: Tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        policy = SOURCE_POLICIES.get(self.source)
        if policy is None:
            raise ValueError(f"未知事件来源：{self.source!r}")
        if self.mode is not None and self.mode not in (
                am.MODE_NATURAL, am.MODE_EXCLUSIVE):
            raise ValueError(f"未知事件意图：{self.mode!r}")
        if self.mode == am.MODE_EXCLUSIVE and not policy.allows_exclusive:
            raise ValueError(f"{self.source} 来源不支持 exclusive 意图")
        if isinstance(self.tags, str):
            raise ValueError("tags 须为字符串序列，不能直接是单个字符串")
        object.__setattr__(self, "tags", tuple(str(t) for t in self.tags))
        if self.allowed_axes is not None:
            mask = tuple(bool(a) for a in self.allowed_axes)
            if len(mask) != am.AXIS_COUNT:
                raise ValueError(f"allowed_axes 须为 {am.AXIS_COUNT} 元")
            object.__setattr__(self, "allowed_axes", mask)


@dataclass(frozen=True)
class SourceEventOutcome:
    """一次来源事件的结果：新运行态、可复算日志与数值字段。"""

    runtime: AxisRuntime
    result: sl.ShallowEventResult
    log_entry: Dict[str, Any]
    prior_same_type_count: int
    coordinates_before: am.AxisVector
    coordinates_after: am.AxisVector
    derived_destruction: float
    source_fields: Dict[str, Any]


def apply_source_event(runtime: AxisRuntime,
                       request: SourceEventRequest, *,
                       at: Optional[str] = None,
                       registry: Optional[Dict[str, sl.EventTypeSpec]] = None
                       ) -> SourceEventOutcome:
    """按类型解析并结算一条来源事件，追加日志，返回新运行态。

    顺序与报告槽位一致：类型载荷 → 从既有日志派生同类型历史次数 →
    ``StateService.axis_apply_event`` → 派生破坏与数值字段。展示替换、伤亡
    与解锁不在此处发生；``at`` 同时用于重复窗口与日志时间戳。
    """
    policy = SOURCE_POLICIES[request.source]
    mode = request.mode if request.mode is not None else policy.default_mode
    event_input = sl.EventInput(
        type=request.event_type,
        step_size=_safe_step(request.step_size),
        source=request.source,
        mode=mode,
        allowed_axes=request.allowed_axes,
        tags=request.tags,
        rule=request.rule or f"{request.source}.event",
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
    before = runtime.state.coordinates
    after = result.state.coordinates
    derived = StateService.axis_derived_destruction(after, runtime.params)
    source_fields = {
        "source": request.source,
        "type": probe.requested_type,
        "event_type": probe.type_id,
        "mode": result.resolved.mode,
        "allowed_axes": result.resolved.allowed_axes,
        "step_size": result.resolved.step_size,
        "effective_step": result.resolved.effective_step,
        "repeat_count": result.resolved.repeat_count,
        "repeat_ratio": result.resolved.repeat_ratio,
        "coordinates_before": before,
        "axis_coordinates": after,
        "derived_destruction": derived,
        "rule": request.rule or f"{request.source}.event",
        "warnings": result.resolved.warnings,
    }
    return SourceEventOutcome(
        runtime=runtime.with_event(result.state, log_entry),
        result=result, log_entry=log_entry,
        prior_same_type_count=prior_count,
        coordinates_before=before, coordinates_after=after,
        derived_destruction=derived, source_fields=source_fields)


@dataclass(frozen=True)
class SourceIdleOutcome:
    """闲置 / 离线回落结果：只换坐标，事件日志保持不变。"""

    runtime: AxisRuntime
    settlement: am.IdleSettlement


def settle_source_idle(runtime: AxisRuntime, minutes: int, *,
                       action_points: Optional[float] = None
                       ) -> SourceIdleOutcome:
    """统一结算闲置与离线回落（非事件通道）。

    ``falloff_ratio(σ)`` 由运行态的日常性格提供；``baseline=None`` 的轴不回落，
    AP<50 的额外一拍与分钟拍共用同一比例，均由核心 ``settle_idle`` 执行。
    ``action_points`` 可显式覆盖（例如离线结算的步前值），缺省用运行态快照。
    """
    ap = (runtime.action_points if action_points is None
          else float(action_points))
    settlement = StateService.axis_settle_idle(
        runtime.state, runtime.params, int(minutes), ap,
        traits=runtime.traits)
    return SourceIdleOutcome(
        runtime=replace(runtime, state=settlement.state),
        settlement=settlement)


__all__ = [
    "SOURCE_POLICIES", "SourcePolicy", "SourceEventRequest",
    "SourceEventOutcome", "SourceIdleOutcome",
    "apply_source_event", "settle_source_idle",
]
