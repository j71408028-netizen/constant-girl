# -*- coding: utf-8 -*-
"""三轴状态模型（2.x）的纯数值主体。

三条状态轴：接触 ``contact`` / 示人 ``exposure`` / 俯视 ``regard``，
状态空间均为 ``[0, 4.5]``（0 是角色活动的下界）；巨大娘视角的观测下界为
``0.5``，分档与派生破坏显示从该值起算。轴基线为 ``None`` 表示作者未定
（对内隐藏、不参与回落、对外通配），实时坐标始终是具体数值。

破坏性不再占轴：``derived_destruction`` 由接触、俯视与出射反馈增益派生，
只供伤亡、耐久、报告/剧本阈值读取，不反哺状态轴。

每一步事件由效果向量驱动：入射反馈、出射反馈、行动点三个驱动经正向
激活量加权得到共模，差模经对称映射成零和力矩，对方向做保 L2 的严格
旋转；位移按 ``step_size * applied_effect * 边界余量`` 计。``natural``
允许差模旋转任一轴，``exclusive`` 只允许在 ``allowed_axes`` 指定的轴
子空间内旋转（缺省为效果向量非零轴）。上下界均按余量饱和减速（越靠近
边界越难继续向外推进）。闲置回落比例默认取中性参考常数，调用方可经
``falloff_ratio`` 传入由浅层日常性格特质锚定派生的速率。

方向解析统一走 RHC（旋转释放 + 切向螺旋场，采纳配置为默认）；``RhcParams.alpha_a``
沿三轴对角轴注入带符号的探索深度（正=趋向高坐标、负=趋向低坐标），默认 0。
螺旋场在基线邻域按半径淡出，混合后的偏转限幅并保持旋转释放后非零轴分量不变号。

全程确定性，无 RNG、无隐藏朝向状态；每次调用返回完整中间量。
常数取机制验证初值，见 ``.workbuddy/next-version/axis-model-design.md`` §4。
"""

import math
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Any, Dict, Optional, Sequence, Tuple

AXIS_COUNT = 3
AXIS_NAMES = ("contact", "exposure", "regard")
MIN_COORDINATE = 0.0
OBSERVATION_MIN_COORDINATE = 0.5  # 巨大娘视角的观测下界（分档与派生破坏）
MAX_COORDINATE = 4.5
NEUTRAL_COORDINATE = 2.5

MAX_STEP_DISPLACEMENT = 0.5
EDGE_MARGIN = 0.5          # 上下界饱和区间：距边界该距离内向外线性减速
# 旧旋转参考值：RHC 内核默认取采纳配置，这两个常量只供自检构造无场对照夹具。
ROTATION_GAIN = 0.25
MAX_ROTATION_ANGLE = 0.35

NEUTRAL_ACTION_POINTS = 50.0
ACTION_POINT_RANGE = 50.0
GATE_DESTRUCTION_START = 1.5
GATE_DESTRUCTION_SPAN = 2.0
OUTBOUND_WEIGHT_MIN = 0.25
OUTBOUND_WEIGHT_SPAN = 0.50

IDLE_FALLOFF_RATIO = 0.06  # 闲置每拍向基线回落的中性参考比例（特质锚定参考点 3.0）

MODE_NATURAL = "natural"
MODE_EXCLUSIVE = "exclusive"

CHIRAL_FIXED = "fixed"
CHIRAL_ROLE = "role"

AxisVector = Tuple[float, float, float]
AxisMask = Tuple[bool, bool, bool]


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _check_axis_vector(value: Sequence[float], label: str) -> AxisVector:
    try:
        items = tuple(float(a) for a in value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} 须为三个数值")
    if len(items) != AXIS_COUNT:
        raise ValueError(f"{label} 须为 {AXIS_COUNT} 元，得到 {len(items)} 元")
    return items


def _check_axis_mask(value: Sequence[bool]) -> AxisMask:
    items = tuple(bool(a) for a in value)
    if len(items) != AXIS_COUNT:
        raise ValueError(f"allowed_axes 须为 {AXIS_COUNT} 元，得到 {len(items)} 元")
    return items


def _norm2(vector: Sequence[float]) -> float:
    return math.sqrt(sum(a * a for a in vector))


def axis_level(value: float) -> int:
    """坐标值在观测下界 0.5 起的 1~4 档。"""
    return max(1, min(4, int(value - OBSERVATION_MIN_COORDINATE) + 1))


@dataclass(frozen=True)
class RhcParams:
    """旋转释放 + 切向螺旋场（RHC）参数——三轴内核的唯一方向解析机制。

    默认即采纳配置（``release=7.5``、``cap_deg=110``、``alpha_t=1``、
    ``blend=0.6``），初版三轴的关闭态已移除：事件步无条件走 RHC 解析。
    字段口径与机制影子实验的 RHC 段一致，便于行为包/角色按同一套键暴露。

    ``alpha_a`` 为轴向分量，沿三轴对角轴注入带符号的探索深度（正=趋向高
    坐标、负=趋向低坐标），默认 0；角色级取值可按同一键配置。
    """

    release: float = 7.5
    cap_deg: float = 110.0
    abs_torque: bool = False
    alpha_a: float = 0.0
    alpha_t: float = 1.0
    alpha_r: float = 0.0
    blend: float = 0.6
    chir: str = CHIRAL_FIXED


@dataclass(frozen=True)
class AxisParams:
    """角色侧的轴模型参数。

    ``baseline`` 每轴为 ``[0, 4.5]`` 或 ``None``（未定；0 是合法的活动下界）。
    ``inbound_feedback_gain`` / ``outbound_feedback_gain`` 为入射/出射反馈增益
    （0 表示无反馈）；``action_point_strength`` 为行动点第三驱动强度
    （0 = AP 驱动完全不参与）。``rhc`` 为旋转释放 + 切向螺旋场参数，默认
    即采纳配置，是唯一的方向解析机制。特质锚定（``skip_base_prob``）归浅层日常性格，不进内核。
    """

    baseline: Tuple[Optional[float], Optional[float], Optional[float]] = (
        None, None, None)
    inbound_feedback_gain: float = 0.0
    outbound_feedback_gain: float = 0.0
    action_point_strength: float = 0.0
    rhc: RhcParams = field(default_factory=RhcParams)


@dataclass(frozen=True)
class AxisState:
    """实时状态：三轴具体坐标。"""

    coordinates: AxisVector = (
        NEUTRAL_COORDINATE, NEUTRAL_COORDINATE, NEUTRAL_COORDINATE)


def params_to_snapshot(params: AxisParams) -> Dict[str, Any]:
    """把角色侧轴参数落成可 JSON 化的快照字典。

    只存数值，不存 RHC 采纳配置常量；读回时缺失字段由 :func:`params_from_snapshot`
    按内核默认补齐。``baseline`` 中的 ``None`` 原样保留（未定基线）。
    """
    return asdict(params)


def params_from_snapshot(data: Any) -> AxisParams:
    """从快照字典还原轴参数；旧档缺字段按内核默认补齐。

    ``baseline`` 允许列表（JSON 往返会把元组变列表）；长度不符或非数值项
    按未定处理。未知键忽略，坏值不抛异常，避免脏档阻断读档。
    """
    raw = data if isinstance(data, dict) else {}
    base = AxisParams()
    source = raw.get("baseline")
    if isinstance(source, (list, tuple)) and len(source) == AXIS_COUNT:
        baseline = tuple(
            None if item is None else _safe_float(item, default)
            for item, default in zip(source, base.baseline))
    else:
        baseline = base.baseline
    number_fields = ("inbound_feedback_gain", "outbound_feedback_gain",
                     "action_point_strength")
    numbers = {key: _safe_float(raw.get(key, getattr(base, key)),
                                getattr(base, key)) for key in number_fields}
    rhc_raw = raw.get("rhc") if isinstance(raw.get("rhc"), dict) else {}
    rhc_default = base.rhc
    rhc = replace(rhc_default, **{
        key: value for key, value in (
            (f.name, _safe_float(rhc_raw.get(f.name, getattr(rhc_default, f.name)),
                                 getattr(rhc_default, f.name)))
            for f in fields(rhc_default)
            if f.name not in ("abs_torque", "chir"))
    })
    if "abs_torque" in rhc_raw:
        rhc = replace(rhc, abs_torque=bool(rhc_raw["abs_torque"]))
    if "chir" in rhc_raw:
        chir = str(rhc_raw["chir"])
        if chir in (CHIRAL_FIXED, CHIRAL_ROLE):
            rhc = replace(rhc, chir=chir)
    return AxisParams(baseline=baseline, rhc=rhc, **numbers)


def _safe_float(value: Any, default: float) -> float:
    """脏档数值兜底：非有限值按默认，None 按默认。"""
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def initial_state(params: AxisParams) -> AxisState:
    """出生状态：未定轴取中性坐标 2.5，已定轴取基线。"""
    coordinates = tuple(
        NEUTRAL_COORDINATE if base is None
        else _clamp(float(base), MIN_COORDINATE, MAX_COORDINATE)
        for base in params.baseline
    )
    return AxisState(coordinates)


def derived_destruction(contact: float, exposure: float, regard: float,
                        outbound_feedback_gain: float) -> float:
    """派生破坏：只读接触、俯视与出射反馈增益，与示人无关。"""
    del exposure  # 不参与派生，保留参数以对应三轴状态语义
    base = (1.0 + (contact - 1.0) * (0.55 + 0.20 * (regard - 1.0))
            + 0.20 * (regard - 1.0))
    amplification = max(0.55, 1.0 + 0.15 * outbound_feedback_gain)
    return _clamp(
        1.0 + (base - 1.0) * amplification,
        OBSERVATION_MIN_COORDINATE, MAX_COORDINATE)


def gate_weights(destruction: float) -> Tuple[float, float]:
    """破坏门控：返回 ``(inbound_weight, outbound_weight)``。"""
    outbound_weight = OUTBOUND_WEIGHT_MIN + OUTBOUND_WEIGHT_SPAN * _clamp(
        (destruction - GATE_DESTRUCTION_START) / GATE_DESTRUCTION_SPAN,
        0.0, 1.0)
    return 1.0 - outbound_weight, outbound_weight


def normalize_effect(effect: Sequence[float]) -> Tuple[AxisVector, float]:
    """把效果向量逐轴夹到 [-1, 1]，L1 超过 1 时按 L1 归一。返回 (向量, L1)。"""
    vector = tuple(_clamp(float(a), -1.0, 1.0) for a in effect)
    l1_norm = sum(abs(a) for a in vector)
    if l1_norm > 1.0:
        vector = tuple(a / l1_norm for a in vector)
        l1_norm = 1.0
    return vector, l1_norm


@dataclass(frozen=True)
class DirectionResult:
    """事件方向解析结果：驱动、共模/差模、旋转与最终作用方向。"""

    mode: str
    allowed_axes: Optional[AxisMask]
    normalized_effect: AxisVector
    effect_l1_norm: float
    applied_effect: AxisVector
    destruction_before: float
    inbound_weight: float
    outbound_weight: float
    inbound_drive: float
    outbound_drive: float
    action_point_drive: float
    inbound_activation: float
    outbound_activation: float
    action_point_activation: float
    positive_activation: float
    common_mode: float
    differential_mode: AxisVector
    torque: AxisVector
    orthogonal_component: AxisVector
    rotation_angle: float
    # RHC 螺旋场诊断：实际注入的场方向（掩码后单位向量）、混合权重与偏角。
    field_vector: AxisVector = (0.0, 0.0, 0.0)
    field_weight: float = 0.0
    field_angle: float = 0.0


def _resolve_direction(effect: Sequence[float], params: AxisParams,
                       coordinates: AxisVector, action_points: float,
                       mode: str,
                       allowed_axes: Optional[Sequence[bool]]
                       ) -> DirectionResult:
    if mode not in (MODE_NATURAL, MODE_EXCLUSIVE):
        raise ValueError(f"未知事件意图: {mode!r}")
    vector, l1_norm = normalize_effect(
        _check_axis_vector(effect, "effect"))
    mask = (_check_axis_mask(allowed_axes)
            if allowed_axes is not None else None)

    destruction_before = derived_destruction(
        coordinates[0], coordinates[1], coordinates[2],
        params.outbound_feedback_gain)
    inbound_weight, outbound_weight = gate_weights(destruction_before)
    inbound_drive = -(params.inbound_feedback_gain / 3.0) * inbound_weight
    outbound_drive = (
        params.outbound_feedback_gain / 3.0) * outbound_weight
    ap_active = params.action_point_strength > 0.0
    normalized_ap = _clamp(
        (float(action_points) - NEUTRAL_ACTION_POINTS) / ACTION_POINT_RANGE,
        -1.0, 1.0)
    action_point_drive = (
        params.action_point_strength * normalized_ap if ap_active else 0.0)

    inbound_activation = max(vector[1], 0.0) + max(vector[2], 0.0)
    outbound_activation = max(vector[0], 0.0) + max(vector[2], 0.0)
    action_point_activation = (
        (max(vector[0], 0.0) + max(vector[1], 0.0)) if ap_active else 0.0)
    activation_sum = (inbound_activation + outbound_activation
                      + action_point_activation)
    positive_activation = sum(max(a, 0.0) for a in vector)

    if activation_sum > 1e-12:
        common_mode = (
            inbound_activation * inbound_drive
            + outbound_activation * outbound_drive
            + action_point_activation * action_point_drive) / activation_sum
        differential_mode = (
            inbound_activation * (inbound_drive - common_mode),
            outbound_activation * (outbound_drive - common_mode),
            action_point_activation * (action_point_drive - common_mode),
        )
        torque = (
            differential_mode[1] + differential_mode[2],
            differential_mode[0] + differential_mode[2],
            differential_mode[0] + differential_mode[1],
        )
    else:
        common_mode = 0.0
        differential_mode = (0.0, 0.0, 0.0)
        torque = (0.0, 0.0, 0.0)

    if mode == MODE_EXCLUSIVE:
        effective_mask = mask if mask is not None else tuple(
            abs(a) > 1e-12 for a in vector)
    else:
        effective_mask = None

    (applied_effect, orthogonal_component, rotation_angle,
     field_vector, field_weight, field_angle) = _rhc_direction(
        vector, torque, l1_norm, coordinates, params, effective_mask,
        inbound_drive, outbound_drive, action_point_drive)
    return DirectionResult(
        mode=mode, allowed_axes=effective_mask,
        normalized_effect=vector, effect_l1_norm=l1_norm,
        applied_effect=applied_effect, destruction_before=destruction_before,
        inbound_weight=inbound_weight, outbound_weight=outbound_weight,
        inbound_drive=inbound_drive, outbound_drive=outbound_drive,
        action_point_drive=action_point_drive,
        inbound_activation=inbound_activation,
        outbound_activation=outbound_activation,
        action_point_activation=action_point_activation,
        positive_activation=positive_activation, common_mode=common_mode,
        differential_mode=differential_mode, torque=torque,
        orthogonal_component=orthogonal_component,
        rotation_angle=rotation_angle,
        field_vector=field_vector, field_weight=field_weight,
        field_angle=field_angle,
    )


# ---- RHC：旋转释放 + 切向螺旋场（内核唯一方向解析机制）----

# 过基线的固定对角轴与一个与之正交的备用切向；坐标偏离在垂直平面内绕 a 环流。
_RHC_AXIS = tuple(1.0 / math.sqrt(3.0) for _ in range(AXIS_COUNT))
_RHC_T0 = (1.0 / math.sqrt(2.0), -1.0 / math.sqrt(2.0), 0.0)

# 螺旋场注入口：在离对角轴 RHC_FIELD_CORE_RADIUS 以内按半径线性淡出（基线上
# 场为零，避免闲置回落把角色拉到退化点后仍被任意方位改写）；混合后相对旋转
# 释放方向的偏转不超过 RHC_FIELD_MAX_ANGLE，并保持非零轴分量不变号。
RHC_FIELD_CORE_RADIUS = 0.15
RHC_FIELD_MAX_ANGLE = math.radians(60.0)


def _unit3(vector: Sequence[float]) -> Tuple[AxisVector, float]:
    norm = _norm2(vector)
    if norm < 1e-15:
        return (0.0, 0.0, 0.0), 0.0
    return tuple(a / norm for a in vector), norm


def _abs_torque(vector: AxisVector, params: AxisParams,
                inbound_drive: float, outbound_drive: float,
                action_point_drive: float) -> AxisVector:
    """用 abs 激活量重算差模力矩，使负向事件也进入差模旋转。"""
    q_in = abs(vector[1]) + abs(vector[2])
    q_out = abs(vector[0]) + abs(vector[2])
    ap_active = params.action_point_strength > 0.0
    q_ap = (abs(vector[0]) + abs(vector[1])) if ap_active else 0.0
    total = q_in + q_out + q_ap
    if total <= 1e-12:
        return (0.0, 0.0, 0.0)
    common = (q_in * inbound_drive + q_out * outbound_drive
              + q_ap * action_point_drive) / total
    d = (q_in * (inbound_drive - common),
         q_out * (outbound_drive - common),
         q_ap * (action_point_drive - common))
    return (d[1] + d[2], d[0] + d[2], d[0] + d[1])


def _role_torque_sign(params: AxisParams) -> float:
    """角色在自身基线处的反馈不对称符号，决定切向场旋向。"""
    coords = tuple(
        float(b) if b is not None else NEUTRAL_COORDINATE
        for b in params.baseline)
    destruction = derived_destruction(
        coords[0], coords[1], coords[2], params.outbound_feedback_gain)
    _, outbound_weight = gate_weights(destruction)
    inbound_weight = 1.0 - outbound_weight
    imbalance = (params.outbound_feedback_gain * outbound_weight
                 + params.inbound_feedback_gain * inbound_weight) / 6.0
    return 1.0 if imbalance >= 0.0 else -1.0


def _helix_field(coordinates: AxisVector, params: AxisParams,
                 rhc: RhcParams) -> Tuple[AxisVector, float]:
    """以基线为锚、绕对角轴的切向场 h=αa·a+αt·chir·t̂(+αr·r̂)，已归一。

    返回 ``(单位场方向, 相对对角轴的投影半径)``；投影半径供注入口
    做基线邻域淡出。场分量全零时返回零向量。
    """
    center = tuple(
        float(b) if b is not None else NEUTRAL_COORDINATE
        for b in params.baseline)
    u = tuple(coordinates[i] - center[i] for i in range(AXIS_COUNT))
    a = _RHC_AXIS
    along = sum(u[i] * a[i] for i in range(AXIS_COUNT))
    perpendicular = tuple(u[i] - along * a[i] for i in range(AXIS_COUNT))
    radial, radial_norm = _unit3(perpendicular)
    if radial_norm < 1e-7:
        fallback = tuple(_RHC_T0[i] - sum(_RHC_T0[j] * a[j]
                                          for j in range(AXIS_COUNT)) * a[i]
                         for i in range(AXIS_COUNT))
        radial, _ = _unit3(fallback)
    tangential = (
        a[1] * radial[2] - a[2] * radial[1],
        a[2] * radial[0] - a[0] * radial[2],
        a[0] * radial[1] - a[1] * radial[0],
    )
    chir = (_role_torque_sign(params)
            if rhc.chir == CHIRAL_ROLE else 1.0)
    h = tuple(rhc.alpha_a * a[i] + rhc.alpha_t * chir * tangential[i]
              + rhc.alpha_r * radial[i] for i in range(AXIS_COUNT))
    unit_h, unit_h_norm = _unit3(h)
    if unit_h_norm < 1e-12:
        return (0.0, 0.0, 0.0), radial_norm
    return unit_h, radial_norm


def _field_direction(base: AxisVector, target: AxisVector,
                     allowed_arr: Tuple[float, ...]
                     ) -> Tuple[AxisVector, float]:
    """把 ``base`` 方向按原长度朝 ``target`` 偏转，限幅并保持非零轴不变号。

    返回 ``(方向, 实际偏转角 rad)``。``base`` 是旋转释放后的方向，``target`` 是
    混入场后的目标方向。偏转角不超过 ``RHC_FIELD_MAX_ANGLE``，且负向正交分量
    会进一步收紧到该轴分量不反号为止；``target`` 与 ``base`` 恰好反向时没有
    可用的旋转平面，直接保持 ``base``（等价于不注场）。
    """
    length = _norm2(base)
    target_norm = _norm2(target)
    if length < 1e-15 or target_norm < 1e-15:
        return base, 0.0
    unit_base = tuple(a / length for a in base)
    unit_target = tuple(a / target_norm for a in target)
    cos_angle = sum(unit_base[i] * unit_target[i]
                    for i in range(AXIS_COUNT))
    cos_angle = _clamp(cos_angle, -1.0, 1.0)
    perpendicular = tuple(unit_target[i] - cos_angle * unit_base[i]
                          for i in range(AXIS_COUNT))
    sin_angle = _norm2(perpendicular)
    if sin_angle < 1e-12:
        if cos_angle < 0.0:
            return base, 0.0
        return tuple(length * a for a in unit_target), 0.0
    plane_dir = tuple(a / sin_angle for a in perpendicular)
    angle = math.atan2(sin_angle, cos_angle)
    limit = RHC_FIELD_MAX_ANGLE
    for i in range(AXIS_COUNT):
        if allowed_arr[i] <= 0.0:
            continue
        base_component = unit_base[i]
        turn_component = plane_dir[i]
        if abs(base_component) < 1e-12:
            continue
        if base_component * turn_component < 0.0:
            axis_limit = math.atan2(abs(base_component),
                                    abs(turn_component))
            if axis_limit < limit:
                limit = axis_limit
    if angle > limit:
        angle = limit * (1.0 - 1e-12)
    cos_angle, sin_angle = math.cos(angle), math.sin(angle)
    return tuple(
        length * (cos_angle * unit_base[i] + sin_angle * plane_dir[i])
        for i in range(AXIS_COUNT)), angle


def _rhc_direction(vector: AxisVector, torque: AxisVector, l1_norm: float,
                   coordinates: AxisVector, params: AxisParams,
                   allowed_axes: Optional[AxisMask],
                   inbound_drive: float, outbound_drive: float,
                   action_point_drive: float
                   ) -> Tuple[AxisVector, AxisVector, float, AxisVector,
                              float, float]:
    """RHC 方向：旋转释放 + 可选绝对力矩 + 切向场混合，保 L2、守 L1、守允许轴。

    返回 ``(applied, orthogonal, theta, field_vector, field_weight,
    field_angle)``；后三项是螺旋场诊断，未注场时为零。
    """
    rhc = params.rhc
    length = _norm2(vector)
    if length < 1e-12:
        return (vector, (0.0, 0.0, 0.0), 0.0, (0.0, 0.0, 0.0), 0.0, 0.0)
    allowed_arr = ((1.0,) * AXIS_COUNT if allowed_axes is None
                   else tuple(1.0 if a else 0.0 for a in allowed_axes))
    used_torque = (_abs_torque(vector, params, inbound_drive,
                               outbound_drive, action_point_drive)
                   if rhc.abs_torque else torque)
    masked = tuple(used_torque[i] * allowed_arr[i]
                   for i in range(AXIS_COUNT))
    unit_vector = tuple(a / length for a in vector)
    projection = sum(masked[i] * unit_vector[i] for i in range(AXIS_COUNT))
    orthogonal = tuple(masked[i] - projection * unit_vector[i]
                       for i in range(AXIS_COUNT))
    orthogonal_norm = _norm2(orthogonal)
    theta = 0.0
    rotated = vector
    if orthogonal_norm > 1e-12 and rhc.release > 0.0:
        theta = min(math.radians(rhc.cap_deg), rhc.release * orthogonal_norm)
        unit_orthogonal = tuple(a / orthogonal_norm for a in orthogonal)
        cos_angle, sin_angle = math.cos(theta), math.sin(theta)
        rotated = tuple(
            length * (cos_angle * unit_vector[i]
                      + sin_angle * unit_orthogonal[i])
            for i in range(AXIS_COUNT))
        l1_before = sum(abs(a) for a in vector)
        l1_after = sum(abs(a) for a in rotated)
        if l1_after > l1_before and l1_after > 1e-12:
            rotated = tuple(a * l1_before / l1_after for a in rotated)
    applied = rotated
    field_vector, field_weight, field_angle = (0.0, 0.0, 0.0), 0.0, 0.0
    if rhc.blend > 0.0:
        h, radial_norm = _helix_field(coordinates, params, rhc)
        masked_h = tuple(h[i] * allowed_arr[i] for i in range(AXIS_COUNT))
        h_norm, rotated_norm = _norm2(masked_h), _norm2(rotated)
        envelope = (min(1.0, radial_norm / RHC_FIELD_CORE_RADIUS)
                    if RHC_FIELD_CORE_RADIUS > 0.0 else 1.0)
        weight = rhc.blend * envelope
        if weight > 0.0 and h_norm > 1e-12 and rotated_norm > 1e-12:
            unit_field = tuple(a / h_norm for a in masked_h)
            scaled_h = tuple(a * rotated_norm for a in unit_field)
            mixed = tuple((1.0 - weight) * rotated[i] + weight * scaled_h[i]
                          for i in range(AXIS_COUNT))
            if _norm2(mixed) > 1e-12:
                applied, field_angle = _field_direction(
                    rotated, mixed, allowed_arr)
                field_vector = unit_field
                field_weight = weight
    if allowed_axes is not None:
        applied = tuple(applied[i] * allowed_arr[i]
                        for i in range(AXIS_COUNT))
    l1_out = sum(abs(a) for a in applied)
    if l1_out > l1_norm and l1_out > 1e-12:
        applied = tuple(a * l1_norm / l1_out for a in applied)
    return applied, orthogonal, theta, field_vector, field_weight, field_angle


@dataclass(frozen=True)
class EventLog:
    """单步演化的完整可解释记录。"""

    rule: str
    mode: str
    allowed_axes: Optional[AxisMask]
    input_effect: AxisVector
    normalized_effect: AxisVector
    effect_l1_norm: float
    applied_effect: AxisVector
    step_size: float
    action_points: float
    coordinates_before: AxisVector
    coordinates_after: AxisVector
    destruction_before: float
    destruction_after: float
    inbound_weight: float
    outbound_weight: float
    inbound_drive: float
    outbound_drive: float
    action_point_drive: float
    inbound_activation: float
    outbound_activation: float
    action_point_activation: float
    positive_activation: float
    common_mode: float
    differential_mode: AxisVector
    torque: AxisVector
    orthogonal_component: AxisVector
    rotation_angle: float
    # RHC 螺旋场诊断：实际注入的场方向（掩码后单位向量）、混合权重与偏角。
    field_vector: AxisVector = (0.0, 0.0, 0.0)
    field_weight: float = 0.0
    field_angle: float = 0.0


@dataclass(frozen=True)
class EventResult:
    state: AxisState
    log: EventLog


def resolve_direction(effect: Sequence[float], params: AxisParams,
                      coordinates: Sequence[float],
                      action_points: float = NEUTRAL_ACTION_POINTS,
                      mode: str = MODE_NATURAL,
                      allowed_axes: Optional[Sequence[bool]] = None
                      ) -> DirectionResult:
    """公开的方向解析：效果向量 → 驱动、旋转与最终作用方向。

    供外层（浅层日常性格编排）在方向解析之后、位移之前插入逐轴调制；
    :func:`event_step` 保持“解析 → 位移”等价。
    """
    return _resolve_direction(
        _check_axis_vector(effect, "effect"), params,
        _check_axis_vector(coordinates, "coordinates"),
        action_points, mode, allowed_axes)


def step_from_direction(state: AxisState, params: AxisParams,
                        effect: Sequence[float], direction: DirectionResult,
                        step_size: float,
                        action_points: float = NEUTRAL_ACTION_POINTS,
                        rule: str = "event",
                        applied_effect: Optional[Sequence[float]] = None
                        ) -> EventResult:
    """按已解析的方向推进位移并生成完整日志。

    ``direction`` 来自 :func:`resolve_direction`；可选 ``applied_effect``
    在位移前替换作用方向（浅层逐轴阻尼与偏转上限），不重做驱动/旋转解析。
    """
    effect_vector = _check_axis_vector(effect, "effect")
    displacement_effect = (
        direction.applied_effect if applied_effect is None
        else _check_axis_vector(applied_effect, "applied_effect"))
    coordinates_before = state.coordinates
    moved = tuple(coordinates_before)
    for i, amount in enumerate(displacement_effect):
        if abs(amount) < 1e-12:
            continue
        coordinate = coordinates_before[i]
        if amount > 0:
            margin = min(1.0, max(
                0.0, (MAX_COORDINATE - coordinate) / EDGE_MARGIN))
        else:
            margin = min(1.0, max(
                0.0, (coordinate - MIN_COORDINATE) / EDGE_MARGIN))
        displacement = _clamp(
            step_size * amount * margin,
            -MAX_STEP_DISPLACEMENT, MAX_STEP_DISPLACEMENT)
        moved = (moved[:i]
                 + (_clamp(coordinate + displacement,
                           MIN_COORDINATE, MAX_COORDINATE),)
                 + moved[i + 1:])
    coordinates_after = moved
    new_state = AxisState(coordinates_after)

    log = EventLog(
        rule=rule, mode=direction.mode, allowed_axes=direction.allowed_axes,
        input_effect=effect_vector,
        normalized_effect=direction.normalized_effect,
        effect_l1_norm=direction.effect_l1_norm,
        applied_effect=displacement_effect, step_size=step_size,
        action_points=float(action_points),
        coordinates_before=coordinates_before,
        coordinates_after=coordinates_after,
        destruction_before=direction.destruction_before,
        destruction_after=derived_destruction(
            coordinates_after[0], coordinates_after[1],
            coordinates_after[2], params.outbound_feedback_gain),
        inbound_weight=direction.inbound_weight,
        outbound_weight=direction.outbound_weight,
        inbound_drive=direction.inbound_drive,
        outbound_drive=direction.outbound_drive,
        action_point_drive=direction.action_point_drive,
        inbound_activation=direction.inbound_activation,
        outbound_activation=direction.outbound_activation,
        action_point_activation=direction.action_point_activation,
        positive_activation=direction.positive_activation,
        common_mode=direction.common_mode,
        differential_mode=direction.differential_mode,
        torque=direction.torque,
        orthogonal_component=direction.orthogonal_component,
        rotation_angle=direction.rotation_angle,
        field_vector=direction.field_vector,
        field_weight=direction.field_weight,
        field_angle=direction.field_angle,
    )
    return EventResult(new_state, log)


def event_step(state: AxisState, params: AxisParams, effect: Sequence[float],
               step_size: float,
               action_points: float = NEUTRAL_ACTION_POINTS,
               mode: str = MODE_NATURAL,
               allowed_axes: Optional[Sequence[bool]] = None,
               rule: str = "event") -> EventResult:
    """推进一次事件：方向解析 → 位移。"""
    effect_vector = _check_axis_vector(effect, "effect")
    direction = _resolve_direction(
        effect_vector, params, state.coordinates, action_points, mode,
        allowed_axes)
    return step_from_direction(
        state, params, effect_vector, direction, step_size,
        action_points=action_points, rule=rule)


def idle_falloff_ratio() -> float:
    """闲置回落比例/拍的中性参考值（特质锚定参考点 3.0）。"""
    return IDLE_FALLOFF_RATIO


@dataclass(frozen=True)
class IdleLog:
    """单拍闲置回落的记录。"""

    rule: str
    coordinates_before: AxisVector
    coordinates_after: AxisVector
    baseline: Tuple[Optional[float], Optional[float], Optional[float]]
    falloff_ratio: float
    extra: bool


@dataclass(frozen=True)
class IdleResult:
    state: AxisState
    log: IdleLog


def _check_falloff_ratio(value: Optional[float]) -> float:
    if value is None:
        return idle_falloff_ratio()
    ratio = float(value)
    if not math.isfinite(ratio) or not (0.0 <= ratio <= 1.0):
        raise ValueError("falloff_ratio 须为 [0, 1] 内的有限数值")
    return ratio


def idle_tick(state: AxisState, params: AxisParams,
              rule: str = "idle_tick", extra: bool = False,
              falloff_ratio: Optional[float] = None) -> IdleResult:
    """一拍闲置回落：非 None 轴按比例向基线回落。

    ``falloff_ratio`` 缺省取中性参考常数；调用方按浅层日常性格的特质锚定
    传入逐角色速率（须在 [0, 1]）。
    """
    ratio = _check_falloff_ratio(falloff_ratio)
    next_coordinates = []
    for i, coordinate in enumerate(state.coordinates):
        base = params.baseline[i]
        if base is None:
            next_coordinates.append(coordinate)
        else:
            next_coordinates.append(_clamp(
                coordinate + (float(base) - coordinate) * ratio,
                MIN_COORDINATE, MAX_COORDINATE))
    coordinates_after = tuple(next_coordinates)
    new_state = AxisState(coordinates_after)
    log = IdleLog(
        rule=rule, coordinates_before=state.coordinates,
        coordinates_after=coordinates_after,
        baseline=params.baseline, falloff_ratio=ratio, extra=extra,
    )
    return IdleResult(new_state, log)


@dataclass(frozen=True)
class IdleSettlement:
    state: AxisState
    ticks: Tuple[IdleLog, ...]


def settle_idle(state: AxisState, params: AxisParams, minutes: int,
                action_points: float = NEUTRAL_ACTION_POINTS,
                falloff_ratio: Optional[float] = None
                ) -> IdleSettlement:
    """结算闲置：每分钟一拍；行动点低于 50 时额外执行一次回落。"""
    ratio = _check_falloff_ratio(falloff_ratio)
    current = state
    ticks = []
    for _ in range(max(0, int(minutes))):
        result = idle_tick(current, params, rule="idle_tick",
                           falloff_ratio=ratio)
        current, tick = result.state, result.log
        ticks.append(tick)
    if float(action_points) < NEUTRAL_ACTION_POINTS:
        result = idle_tick(current, params, rule="idle_extra", extra=True,
                           falloff_ratio=ratio)
        current, tick = result.state, result.log
        ticks.append(tick)
    return IdleSettlement(current, tuple(ticks))
