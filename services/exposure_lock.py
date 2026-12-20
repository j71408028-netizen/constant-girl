# -*- coding: utf-8 -*-
"""示人锁状态服务：事件资格判据、解锁掷骰结果与日志派生。

锁状态不新增角色快照字段：已解锁与尝试次数都从既有 ``axis_event_log`` 里
每次掷骰写入的 ``exposure_lock`` 子字典派生。随机数由调用方传入，本模块
只做纯计算，不消费全局随机流；结果随事件日志落盘，可复算、可推进。

判据只用事件类型的 ``requires_exposure_unlock`` 标记、当前示人坐标与身高，
不读取 ``rating``；内容分级与事件资格门保持正交。
"""

import math
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from core import axis_model as am
from core import shallow_layer as sl


@dataclass(frozen=True)
class ExposureLockState:
    """示人锁的派生状态：是否已解锁与连续失败次数。"""

    unlocked: bool = False
    attempts: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "unlocked", bool(self.unlocked))
        object.__setattr__(self, "attempts", max(0, int(self.attempts)))

    @classmethod
    def from_event_log(cls, log: Any) -> "ExposureLockState":
        """从事件日志派生锁状态；坏条目忽略，成功后不再累积尝试次数。"""
        unlocked = False
        attempts = 0
        for entry in (log or ()):
            if not isinstance(entry, Mapping):
                continue
            lock = entry.get("exposure_lock")
            if not isinstance(lock, Mapping) or "unlocked" not in lock:
                continue
            if lock.get("unlocked") is True:
                unlocked = True
                attempts = 0
            elif not unlocked:
                attempts += 1
        return cls(unlocked=unlocked, attempts=attempts)


def exposure_lock_triggered(state: ExposureLockState,
                            exposure_coordinate: float,
                            height: float) -> bool:
    """未解锁且观测示人已到高档（档 3/4）时，事件后需要掷一次解锁。"""
    if state.unlocked:
        return False
    observed = sl.exposure_observed(exposure_coordinate, height)
    return am.axis_level(observed) >= sl.EXPOSURE_HIGH_MIN_LEVEL


def is_event_locked(event_type: Optional[str],
                    exposure_coordinate: float,
                    height: float,
                    *,
                    state: ExposureLockState,
                    registry: Optional[Mapping[str, sl.EventTypeSpec]] = None
                    ) -> bool:
    """该事件类型在当前角色状态下是否被示人锁挡在候选池外。

    未登记类型回落到 ``general``（无标记）；已解锁的角色不受锁。
    """
    if state.unlocked:
        return False
    types = sl.EVENT_TYPES if registry is None else registry
    spec = types.get(event_type)
    if spec is None:
        spec = types.get(sl.DEFAULT_EVENT_TYPE)
    if spec is None or not spec.requires_exposure_unlock:
        return False
    return exposure_lock_triggered(state, exposure_coordinate, height)


@dataclass(frozen=True)
class ExposureUnlockRoll:
    """一次事件后的示人锁掷骰结果；未触发时 ``metadata`` 为 None。"""

    state: ExposureLockState
    triggered: bool
    success: bool
    observed: float
    probability: float
    roll: Optional[float]
    metadata: Optional[Dict[str, Any]]


def roll_exposure_unlock(state: ExposureLockState,
                         restraint: float,
                         exposure_coordinate: float,
                         height: float,
                         roll: float) -> ExposureUnlockRoll:
    """按观测示人与尝试次数执行一次解锁判定（不消费随机数）。

    ``restraint`` 为人前约束原值；``roll`` 为调用方给出的 ``[0, 1)`` 随机值。
    触发但失败时 ``attempts + 1``，成功则置 ``unlocked`` 并把尝试次数归零。
    """
    observed = sl.exposure_observed(exposure_coordinate, height)
    if state.unlocked or am.axis_level(observed) < sl.EXPOSURE_HIGH_MIN_LEVEL:
        return ExposureUnlockRoll(
            state=state, triggered=False, success=False, observed=observed,
            probability=0.0, roll=None, metadata=None)
    probability = sl.exposure_unlock_prob(restraint, state.attempts)
    try:
        roll_value = float(roll)
    except (TypeError, ValueError):
        raise ValueError("roll 须为数值")
    if not math.isfinite(roll_value):
        raise ValueError("roll 须为有限数值")
    success = probability > 0.0 and roll_value < probability
    new_state = ExposureLockState(
        unlocked=success,
        attempts=0 if success else state.attempts + 1)
    metadata = {
        "observed": observed,
        "attempts": state.attempts,
        "probability": probability,
        "roll": roll_value,
        "unlocked": success,
    }
    return ExposureUnlockRoll(
        state=new_state, triggered=True, success=success, observed=observed,
        probability=probability, roll=roll_value, metadata=metadata)


__all__ = [
    "ExposureLockState", "ExposureUnlockRoll",
    "exposure_lock_triggered", "is_event_locked", "roll_exposure_unlock",
]
