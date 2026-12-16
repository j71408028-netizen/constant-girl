# -*- coding: utf-8 -*-
"""三轴状态模型（2.x）的纯数值主体。

三条状态轴：接触 ``contact`` / 示人 ``exposure`` / 俯视 ``regard``，
值域均为 ``[0.5, 4.5]``。轴基线为 ``None`` 表示作者未定（对内隐藏、
不参与回落、对外通配），实时坐标始终是具体数值。

破坏性不再占轴：``derived_destruction`` 由接触/俯视与 ``r_out`` 派生，
只供伤亡、耐久、报告/剧本阈值读取，不反哺状态轴。

每一步事件由效果向量 ``effect`` 驱动：三个驱动（入射 ``r_in``、出射
``r_out``、行动点 ``AP``）经正向激活量加权得共模 ``m`` 更新共享推进率
``P``，差模经对称映射成零和力矩 ``u``，对方向做保 L2 的严格旋转。
``natural`` 允许差模旋转任一轴，``exclusive`` 只允许在 ``mask`` 指定的
轴子空间内旋转（缺省为效果向量非零轴）。

全程确定性，无 RNG、无隐藏朝向状态；每次调用返回完整中间量。
常数取机制验证初值，见 ``.workbuddy/next-version/axis-model-design.md`` §4。
"""

import math
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

AXIS_COUNT = 3
AXIS_NAMES = ("contact", "exposure", "regard")
AXIS_LO = 0.5
AXIS_HI = 4.5
SPAWN_NEUTRAL = 2.5

P_MAX = 3.0
P_STEP_CAP = 0.5
EDGE_MARGIN = 0.5
P_FLOOR_RATIO = 0.05
BETA_FB = 0.45
K_REC_BASE = 0.05
K_REC_SIG = 0.10
ROTATE_KAPPA = 0.25
THETA_MAX = 0.35

AP_NEUTRAL = 50.0
AP_HALF_RANGE = 50.0
GATE_D_LO = 1.5
GATE_D_SPAN = 2.0
GATE_W_OUT_MIN = 0.25
GATE_W_OUT_SPAN = 0.50

IDLE_ALPHA_BASE = 0.04
IDLE_ALPHA_SIG = 0.008
IDLE_P_RECOVERY = 0.20

MODE_NATURAL = "natural"
MODE_EXCLUSIVE = "exclusive"

Vec3 = Tuple[float, float, float]
Mask3 = Tuple[bool, bool, bool]


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _check_vec3(value: Sequence[float], label: str) -> Vec3:
    try:
        items = tuple(float(a) for a in value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} 须为三个数值")
    if len(items) != AXIS_COUNT:
        raise ValueError(f"{label} 须为 {AXIS_COUNT} 元，得到 {len(items)} 元")
    return items


def _check_mask3(value: Sequence[bool]) -> Mask3:
    items = tuple(bool(a) for a in value)
    if len(items) != AXIS_COUNT:
        raise ValueError(f"mask 须为 {AXIS_COUNT} 元，得到 {len(items)} 元")
    return items


def _norm2(v: Sequence[float]) -> float:
    return math.sqrt(sum(a * a for a in v))


def axis_level(value: float) -> int:
    """坐标值所属的 1~4 档。"""
    return max(1, min(4, int(value - AXIS_LO) + 1))


@dataclass(frozen=True)
class AxisParams:
    """角色侧的轴模型参数。

    ``baseline`` 每轴为 ``[0.5, 4.5]`` 或 ``None``（未定）。
    ``r_in`` / ``r_out`` 为入射/出射反馈增益（0 表示无反馈），
    ``strength`` 为个性强度 σ，``p0`` 为静息推进率（0 = 显式静态），
    ``gamma`` 为行动点第三驱动强度（0 = AP 驱动完全不参与）。
    """

    baseline: Tuple[Optional[float], Optional[float], Optional[float]] = (None, None, None)
    r_in: float = 0.0
    r_out: float = 0.0
    strength: float = 2.0
    p0: float = 1.0
    gamma: float = 0.0


@dataclass(frozen=True)
class AxisState:
    """实时状态：三轴具体坐标与共享推进率 P。"""

    x: Vec3 = (SPAWN_NEUTRAL, SPAWN_NEUTRAL, SPAWN_NEUTRAL)
    p: float = 1.0


def initial_state(params: AxisParams) -> AxisState:
    """出生状态：未定轴取中性坐标 2.5，已定轴取基线；P 取静息推进率。"""
    x = tuple(
        SPAWN_NEUTRAL if b is None else _clamp(float(b), AXIS_LO, AXIS_HI)
        for b in params.baseline
    )
    return AxisState(tuple(x), _clamp(float(params.p0), 0.0, P_MAX))


def derived_destruction(contact: float, exposure: float, regard: float,
                        r_out: float) -> float:
    """派生破坏 d：只读接触、俯视与性格常量 ``r_out``，与示人、瞬时 P 无关。"""
    del exposure  # 不参与派生，保留参数以对应三轴状态语义
    base = (1.0 + (contact - 1.0) * (0.55 + 0.20 * (regard - 1.0))
            + 0.20 * (regard - 1.0))
    amp = max(0.55, 1.0 + 0.15 * r_out)
    return _clamp(1.0 + (base - 1.0) * amp, AXIS_LO, AXIS_HI)


def gate_weights(destruction: float) -> Tuple[float, float]:
    """破坏门控：返回 ``(w_in, w_out)``，低破坏偏入射、高破坏偏出射。"""
    w_out = GATE_W_OUT_MIN + GATE_W_OUT_SPAN * _clamp(
        (destruction - GATE_D_LO) / GATE_D_SPAN, 0.0, 1.0)
    return 1.0 - w_out, w_out


def normalize_effect(effect: Sequence[float]) -> Tuple[Vec3, float]:
    """把效果向量逐轴夹到 [-1, 1]，L1 超过 1 时按 L1 归一。返回 (向量, L1)。"""
    v = tuple(_clamp(float(a), -1.0, 1.0) for a in effect)
    l1 = sum(abs(a) for a in v)
    if l1 > 1.0:
        v = tuple(a / l1 for a in v)
        l1 = 1.0
    return v, l1


@dataclass(frozen=True)
class DirectionResult:
    """事件方向解析结果：驱动、共模/差模、旋转与最终作用方向。"""

    mode: str
    mask: Optional[Mask3]
    effect_normalized: Vec3
    effect_l1: float
    effect_applied: Vec3
    d_before: float
    w_in: float
    w_out: float
    g_in: float
    g_out: float
    g_ap: float
    q_in: float
    q_out: float
    q_ap: float
    a_plus: float
    mean: float
    delta: Vec3
    u: Vec3
    orthogonal: Vec3
    theta: float


def _resolve_direction(effect: Sequence[float], params: AxisParams, x: Vec3,
                       action_points: float, mode: str,
                       mask: Optional[Sequence[bool]]) -> DirectionResult:
    if mode not in (MODE_NATURAL, MODE_EXCLUSIVE):
        raise ValueError(f"未知事件意图: {mode!r}")
    v, l1 = normalize_effect(_check_vec3(effect, "effect"))
    mask_tuple = _check_mask3(mask) if mask is not None else None

    d_before = derived_destruction(x[0], x[1], x[2], params.r_out)
    w_in, w_out = gate_weights(d_before)
    g_in = -(params.r_in / 3.0) * w_in
    g_out = (params.r_out / 3.0) * w_out
    ap_active = params.gamma > 0.0
    a_norm = _clamp((float(action_points) - AP_NEUTRAL) / AP_HALF_RANGE, -1.0, 1.0)
    g_ap = params.gamma * a_norm if ap_active else 0.0

    q_in = max(v[1], 0.0) + max(v[2], 0.0)
    q_out = max(v[0], 0.0) + max(v[2], 0.0)
    q_ap = (max(v[0], 0.0) + max(v[1], 0.0)) if ap_active else 0.0
    q_sum = q_in + q_out + q_ap
    a_plus = sum(max(a, 0.0) for a in v)

    if q_sum > 1e-12:
        mean = (q_in * g_in + q_out * g_out + q_ap * g_ap) / q_sum
        delta = (q_in * (g_in - mean), q_out * (g_out - mean),
                 q_ap * (g_ap - mean))
        u = (delta[1] + delta[2], delta[0] + delta[2], delta[0] + delta[1])
    else:
        mean = 0.0
        delta = (0.0, 0.0, 0.0)
        u = (0.0, 0.0, 0.0)

    if mode == MODE_EXCLUSIVE:
        eff_mask = mask_tuple if mask_tuple is not None else tuple(
            abs(a) > 1e-12 for a in v)
    else:
        eff_mask = None

    applied, orthogonal, theta = _rotate_strict(v, u, eff_mask)
    return DirectionResult(
        mode=mode, mask=eff_mask, effect_normalized=v, effect_l1=l1,
        effect_applied=applied, d_before=d_before, w_in=w_in, w_out=w_out,
        g_in=g_in, g_out=g_out, g_ap=g_ap, q_in=q_in, q_out=q_out, q_ap=q_ap,
        a_plus=a_plus, mean=mean, delta=delta, u=u,
        orthogonal=orthogonal, theta=theta,
    )


def _rotate_strict(v: Vec3, u: Vec3,
                   mask: Optional[Mask3]) -> Tuple[Vec3, Vec3, float]:
    """在 v 与 u 的正交分量张成的平面内旋转 v，保 L2、守 L1 预算。"""
    n2 = _norm2(v)
    if n2 < 1e-12:
        return v, (0.0, 0.0, 0.0), 0.0
    vhat = tuple(a / n2 for a in v)
    u_m = u if mask is None else tuple(
        u[i] if mask[i] else 0.0 for i in range(AXIS_COUNT))
    dot = sum(u_m[i] * vhat[i] for i in range(AXIS_COUNT))
    w = tuple(u_m[i] - dot * vhat[i] for i in range(AXIS_COUNT))
    nw = _norm2(w)
    if nw < 1e-12:
        return v, (0.0, 0.0, 0.0), 0.0
    theta = min(THETA_MAX, ROTATE_KAPPA * nw)
    what = tuple(a / nw for a in w)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    out = tuple(
        n2 * (cos_t * vhat[i] + sin_t * what[i]) for i in range(AXIS_COUNT))
    l1_before = sum(abs(a) for a in v)
    l1_after = sum(abs(a) for a in out)
    if l1_after > l1_before and l1_after > 1e-12:
        out = tuple(a * l1_before / l1_after for a in out)
    return out, w, theta


@dataclass(frozen=True)
class EventLog:
    """单步演化的完整可解释记录。"""

    rule: str
    mode: str
    mask: Optional[Mask3]
    effect_in: Vec3
    effect_normalized: Vec3
    effect_l1: float
    effect_applied: Vec3
    step: float
    action_points: float
    x_before: Vec3
    x_after: Vec3
    p_before: float
    p_after: float
    d_before: float
    d_after: float
    w_in: float
    w_out: float
    g_in: float
    g_out: float
    g_ap: float
    q_in: float
    q_out: float
    q_ap: float
    a_plus: float
    mean: float
    fb: float
    delta: Vec3
    u: Vec3
    orthogonal: Vec3
    theta: float


@dataclass(frozen=True)
class EventResult:
    state: AxisState
    log: EventLog


def event_step(state: AxisState, params: AxisParams, effect: Sequence[float],
               step: float, action_points: float = AP_NEUTRAL,
               mode: str = MODE_NATURAL,
               mask: Optional[Sequence[bool]] = None,
               rule: str = "event") -> EventResult:
    """推进一次事件：方向解析 → 位移（用步前 P）→ 推进率反馈。"""
    effect_tuple = _check_vec3(effect, "effect")
    direction = _resolve_direction(
        effect_tuple, params, state.x, action_points, mode, mask)

    x_before = state.x
    p_before = state.p
    p_move = tuple(state.x)
    for i, amount in enumerate(direction.effect_applied):
        if abs(amount) < 1e-12:
            continue
        xi = x_before[i]
        if amount > 0:
            margin = min(1.0, max(0.0, (AXIS_HI - xi) / EDGE_MARGIN))
        else:
            margin = min(1.0, max(0.0, (xi - AXIS_LO) / EDGE_MARGIN))
        dx = _clamp(step * p_before * amount * margin,
                    -P_STEP_CAP, P_STEP_CAP)
        p_move = p_move[:i] + (_clamp(xi + dx, AXIS_LO, AXIS_HI),) + p_move[i + 1:]
    x_after = p_move

    fb = BETA_FB * step * direction.mean * direction.a_plus
    k_rec = K_REC_BASE + K_REC_SIG * params.strength
    p_floor = min(P_MAX, P_FLOOR_RATIO * params.p0) if params.p0 > 0 else 0.0
    factor = max(0.0, 1.0 + fb)
    p_after = max(p_floor, min(
        P_MAX, p_before * factor + k_rec * (params.p0 - p_before)))
    new_state = AxisState(x_after, p_after)

    log = EventLog(
        rule=rule, mode=direction.mode, mask=direction.mask,
        effect_in=effect_tuple, effect_normalized=direction.effect_normalized,
        effect_l1=direction.effect_l1,
        effect_applied=direction.effect_applied, step=step,
        action_points=float(action_points), x_before=x_before, x_after=x_after,
        p_before=p_before, p_after=p_after,
        d_before=direction.d_before,
        d_after=derived_destruction(x_after[0], x_after[1], x_after[2],
                                    params.r_out),
        w_in=direction.w_in, w_out=direction.w_out,
        g_in=direction.g_in, g_out=direction.g_out, g_ap=direction.g_ap,
        q_in=direction.q_in, q_out=direction.q_out, q_ap=direction.q_ap,
        a_plus=direction.a_plus, mean=direction.mean, fb=fb,
        delta=direction.delta, u=direction.u,
        orthogonal=direction.orthogonal, theta=direction.theta,
    )
    return EventResult(new_state, log)


def idle_alpha(strength: float) -> float:
    """闲置回落比例/拍。"""
    return IDLE_ALPHA_BASE + IDLE_ALPHA_SIG * strength


@dataclass(frozen=True)
class IdleLog:
    """单拍闲置回落的记录。"""

    rule: str
    x_before: Vec3
    x_after: Vec3
    p_before: float
    p_after: float
    baseline: Tuple[Optional[float], Optional[float], Optional[float]]
    alpha: float
    extra: bool


@dataclass(frozen=True)
class IdleResult:
    state: AxisState
    log: IdleLog


def idle_tick(state: AxisState, params: AxisParams,
              rule: str = "idle_tick", extra: bool = False) -> IdleResult:
    """一拍闲置回落：非 None 轴按 α 向基线回落，P 向 P0 恢复 20%。"""
    alpha = idle_alpha(params.strength)
    x_next = []
    for i, xi in enumerate(state.x):
        base = params.baseline[i]
        if base is None:
            x_next.append(xi)
        else:
            x_next.append(_clamp(
                xi + (float(base) - xi) * alpha, AXIS_LO, AXIS_HI))
    x_after = tuple(x_next)
    p_after = _clamp(state.p + (params.p0 - state.p) * IDLE_P_RECOVERY,
                     0.0, P_MAX)
    new_state = AxisState(x_after, p_after)
    log = IdleLog(
        rule=rule, x_before=state.x, x_after=x_after,
        p_before=state.p, p_after=p_after, baseline=params.baseline,
        alpha=alpha, extra=extra,
    )
    return IdleResult(new_state, log)


@dataclass(frozen=True)
class IdleSettlement:
    state: AxisState
    ticks: Tuple[IdleLog, ...]


def settle_idle(state: AxisState, params: AxisParams, minutes: int,
                action_points: float = AP_NEUTRAL) -> IdleSettlement:
    """结算闲置：每分钟一拍；行动点低于 50 时额外执行一次回落。"""
    current = state
    ticks = []
    for _ in range(max(0, int(minutes))):
        result = idle_tick(current, params, rule="idle_tick")
        current, tick = result.state, result.log
        ticks.append(tick)
    if float(action_points) < AP_NEUTRAL:
        result = idle_tick(current, params, rule="idle_extra",
                           extra=True)
        current, tick = result.state, result.log
        ticks.append(tick)
    return IdleSettlement(current, tuple(ticks))
