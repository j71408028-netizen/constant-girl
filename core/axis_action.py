"""有限场景的自主探索。决策只读性格、尺度、社会事实与上次反馈。"""

from dataclasses import dataclass
from math import log2
from random import Random

from core.axis_model import MAX_COORDINATE


@dataclass(frozen=True)
class Target:
    key: str
    size: float
    vertical: bool
    durability: float
    destructible: bool
    visible: bool = False
    occupied: bool = False


@dataclass(frozen=True)
class Mind:
    palm: float
    reach: float
    contact: float
    restraint: float
    care: float
    persistence: float


@dataclass(frozen=True)
class Action:
    target: Target
    kind: str
    axis: int
    sign: int
    after: float
    reason: str
    candidates: int
    score: float
    retry: bool


@dataclass(frozen=True)
class Exploration:
    actions: tuple[Action, ...]
    stop: str
    remaining: int


def observe(coords, action):
    """自由选择只为一个轴提供证据。受限或无信息时 sign 为零。"""
    values = list(coords)
    i = action.axis
    if action.sign:
        goal = MAX_COORDINATE if action.sign > 0 else 0.
        values[i] += .2 * (goal - values[i])
    return tuple(values)


def explore(targets, mind, budget, identity, unlocked=False):
    return list(run_exploration(targets, mind, budget, identity, unlocked).actions)


def run_exploration(targets, mind, budget, identity, unlocked=False) -> Exploration:
    remaining = {t.key: t for t in targets if t.durability > 0}
    history = []
    retry = None
    while remaining and len(history) < budget:
        options = []
        density = len(remaining)
        for t in remaining.values():
            limit = mind.reach if t.vertical else mind.palm
            if limit <= 0:
                continue
            ratio = t.size / limit
            score = .85 - .28 * abs(log2(ratio)) + .4 * mind.contact
            if t == retry:
                score += 2 * mind.persistence - 1.4
            else:
                score -= .22 * len(history)
            options.append((score, t.key, 0, ratio))
            if t.occupied and t != retry:
                options.append((.55 + mind.care - .22 * len(history), t.key, 2, ratio))
            if t.visible and t != retry:
                options.append((.6 + mind.restraint - .22 * len(history), t.key, 1, ratio))
        if not options:
            return Exploration(tuple(history), "unavailable", len(remaining))
        score, key, axis, ratio = max(options)
        if score <= 0:
            return Exploration(tuple(history), "low_interest", len(remaining))
        t = remaining[key]
        again = t == retry
        if retry:
            remaining.pop(retry.key)
            retry = None
        remaining.pop(key, None)
        after = t.durability
        if axis == 1:
            show = unlocked and mind.restraint < .5
            kind = "show" if show else "conceal"
            sign = (1 if show else -1) if unlocked else 0
            reason = "visibility" if unlocked else "locked"
        elif axis == 2:
            reason = "occupied"
            kind, sign = ("yield", -1) if mind.care >= .5 else ("pass", 1)
        elif ratio > 1 or mind.contact < .32 + .12 * ratio + .08 * (density - 1):
            reason = "scale" if ratio > 1 else "declined"
            kind, sign = "leave", -1 if ratio <= 1 else 0
        else:
            reason = "contact"
            sign = 1
            blocked = Random(f"{identity}/{key}/{again}").random() < .3
            kind = "blocked" if blocked else "take"
            if blocked and not again:
                retry = t
                remaining[key] = t
            elif not blocked and t.destructible:
                after = max(0., after - .6 * min(1., mind.palm / t.size))
        history.append(Action(t, kind, axis, sign, after, reason, density, score, again))
    stop = "budget" if remaining else ("exhausted" if history else "no_target")
    return Exploration(tuple(history), stop, len(remaining))
