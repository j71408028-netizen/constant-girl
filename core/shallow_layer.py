# -*- coding: utf-8 -*-
"""日常性格（浅层）事件响应：类型驱动事件载荷与纯函数调制。

本模块只做纯数值计算，不读写存档、不依赖界面与服务层：

- ``EventInput``（v2 事件载荷）：内容只给事件类型 ``type``，方向与默认强度
  集中在 ``EVENT_TYPES`` 登记表；可选显式 ``step_size`` 覆盖。
- 同类型在近期窗口内反复出现时，可按 ``repeat_policy`` 有界减弱（习惯化）
  或增强（敏化）；计数由调用方从既有事件日志派生后传入，不在本模块存状态。
- ``ShallowTraits``（日常性格四格）：人际需求 / 身心耐受 / 人前约束为
  ``[0, 1]`` 静态角色卡字段（中性 0.5），特质锚定为既有 ``skip_base_prob``
  （``[0, 5]``，参考点 3.0）。前三格各管一根轴的“逆她当前性格偏向阻尼”，
  特质锚定只管归性回落速度；它不是前三格的乘数。
- ``apply_shallow_damping`` 对内核解析后的方向向量逐轴阻尼并限制浅层造成的
  额外偏转（``DEFLECTION_CAP_DEG``）；不改方向符号、不放大、不翻号。
- ``apply_shallow_event`` 串联“事件载荷解析 → 内核方向解析 → 逐轴阻尼 →
  位移”，供服务层编排调用，产出合成日志便于回放复算。
- 副通道纯函数：AP 消耗系数、聊天紧张身份基座、已许可高示人档的表态选项
  偏向；条件不满足时严格为 1 / 0。
- ``resolve_initial_traits``：心智模型条目可携带一套推荐日常性格，创建角色
  时按“中性 → 心智模型推荐 → 角色卡/玩家覆盖”解析初值；此后运行期只读角色卡。

常数与字段归属见 ``.workbuddy/next-version/shallow-layer-phase0.md``。
"""

import math
from dataclasses import dataclass, field
from typing import Dict, Mapping, Optional, Sequence, Tuple

from core import axis_model as am
from core.content_rating import normalize_rating
from core.resource_spec import DEFAULT_CONTENT_RATING

# ---------------------------------------------------------------------------
# 字段登记表（唯一登记处）
# ---------------------------------------------------------------------------

R_MAX = 0.30                 # 极值处阻尼系数下限 = 1 - R_MAX = 0.70
DEFLECTION_CAP_DEG = 10.0    # 浅层导致的额外偏转上限（度）
AP_COST_BIAS = 0.25          # 身心耐受副通道：AP 消耗 ±25%
TENSION_IDENTITY_BIAS = 0.10  # 人际需求副通道：身份戒备基座 ±0.10（未乘权重）
OPTION_WEIGHT_BIAS = 0.25    # 人前约束副通道：表态选项权重 ±25%

FALLOFF_BASE = 0.015         # f(σ) = FALLOFF_BASE + FALLOFF_SLOPE · σ
FALLOFF_SLOPE = 0.015
FALLOFF_MIN = 0.015
FALLOFF_MAX = 0.09
TRAIT_ANCHOR_REFERENCE = 3.0  # 对应现行固定 6%/拍

# 事件载荷
EVENT_SOURCES = ("report", "dungeon", "landmark", "world", "chat", "system")
DEFAULT_EVENT_TYPE = "general"
STEP_SIZE_MIN = 0.05
STEP_SIZE_MAX = 1.05

REPEAT_POLICY_NONE = "none"
REPEAT_POLICY_ATTENUATE = "attenuate"
REPEAT_POLICY_AMPLIFY = "amplify"
REPEAT_POLICIES = (
    REPEAT_POLICY_NONE, REPEAT_POLICY_ATTENUATE, REPEAT_POLICY_AMPLIFY)
REPEAT_FLOOR_DEFAULT = 0.5
REPEAT_CEIL_DEFAULT = 1.5
REPEAT_HALF_DEFAULT = 3.0
REPEAT_WINDOW_HOURS_DEFAULT = 24.0

# 表态选项偏向
EXPOSURE_HIGH_MIN_LEVEL = 3   # axis_level(x_e) >= 3（x_e >= 2.5）
OPTION_POLARITY_EXTEND = 1    # 外放 / 顺势
OPTION_POLARITY_WITHDRAW = -1  # 退避 / 内敛
OPTION_POLARITY_NONE = 0

# 示人观测重映射与示人锁
OBSERVATION_BASE_HEIGHT = 1.6   # 基准身高（米）：不超过它时观测示人恒等于内在示人
OBSERVATION_REMAP_K = 0.35      # L = min(CAP, K · log10(h / 1.6))
OBSERVATION_REMAP_CAP = 2.5     # 体型抬升下界的上限
EXPOSURE_UNLOCK_SCALE = 1.0     # 示人锁突破概率的整体缩放


@dataclass(frozen=True)
class TraitFieldSpec:
    """日常性格单格登记项。"""

    field_id: str
    display_name: str
    storage_key: str
    value_min: float
    value_max: float
    neutral: float
    default: float
    axis_index: Optional[int]
    axis_pole: int
    r_max: float
    low_label: str = ""
    high_label: str = ""
    hint: str = ""


#: 前三格 ``[0,1]`` 中性 0.5；第四格沿用既有 ``skip_base_prob``。
TRAIT_FIELD_SPECS: Tuple[TraitFieldSpec, ...] = (
    TraitFieldSpec(
        field_id="interpersonal_need", display_name="人际需求",
        storage_key="interpersonal_need", value_min=0.0, value_max=1.0,
        neutral=0.5, default=0.5, axis_index=2, axis_pole=-1, r_max=R_MAX,
        low_label="不往心里去", high_label="很在乎关系",
        hint="越高越需要把他人作为关系对象留在眼里；只让逆她偏向的位移变慢，不锁档位。"),
    TraitFieldSpec(
        field_id="tolerance", display_name="身心耐受",
        storage_key="tolerance", value_min=0.0, value_max=1.0,
        neutral=0.5, default=0.5, axis_index=0, axis_pole=1, r_max=R_MAX,
        low_label="禁不起就不碰", high_label="主动取用",
        hint="只指接触与取用的耐受；不是生命值、减伤、耐久或伤亡判定。"),
    TraitFieldSpec(
        field_id="public_restraint", display_name="人前约束",
        storage_key="public_restraint", value_min=0.0, value_max=1.0,
        neutral=0.5, default=0.5, axis_index=1, axis_pole=-1, r_max=R_MAX,
        low_label="坦然外放", high_label="内敛克制",
        hint="是自我克制，不是内容许可、外部规则或礼教惩罚。"),
    TraitFieldSpec(
        field_id="trait_anchor", display_name="特质锚定",
        storage_key="skip_base_prob", value_min=0.0, value_max=5.0,
        neutral=TRAIT_ANCHOR_REFERENCE, default=TRAIT_ANCHOR_REFERENCE,
        axis_index=None, axis_pole=0, r_max=0.0,
        low_label="慢慢归性", high_label="快速归性",
        hint="锚定她的兴趣与特质：越高，越快回到她本来的样子；不是前三格的乘数。"),
)

TRAIT_FIELDS: Dict[str, TraitFieldSpec] = {
    spec.field_id: spec for spec in TRAIT_FIELD_SPECS
}

SINGLE_AXIS_FIELDS: Tuple[str, ...] = (
    "interpersonal_need", "tolerance", "public_restraint")

#: 轴下标 → 该轴的主通道字段（由登记表派生，避免两处手写）。
_AXIS_FIELD_IDS: Tuple[str, ...] = tuple(
    spec.field_id for spec in sorted(
        (spec for spec in TRAIT_FIELD_SPECS if spec.axis_index is not None),
        key=lambda spec: spec.axis_index))


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def trait_field(field_id: str) -> TraitFieldSpec:
    """按字段 id 取登记项；未登记时抛 ``KeyError``。"""
    try:
        return TRAIT_FIELDS[field_id]
    except KeyError:
        raise KeyError(f"未登记的日常性格字段：{field_id!r}")


# ---------------------------------------------------------------------------
# 事件类型登记表与载荷
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EventTypeSpec:
    """事件类型登记项：方向与默认值的唯一维护处。

    ``rating`` 是展示边界元数据，不参与方向、强度、重复策略或任何结算。
    """

    type_id: str
    display_name: str
    base_effect: am.AxisVector
    category: str = "general"
    default_step: float = 0.5
    default_mode: str = am.MODE_NATURAL
    allowed_axes: Optional[am.AxisMask] = None
    repeat_policy: str = REPEAT_POLICY_NONE
    repeat_floor: float = REPEAT_FLOOR_DEFAULT
    repeat_ceil: float = REPEAT_CEIL_DEFAULT
    repeat_half: float = REPEAT_HALF_DEFAULT
    repeat_window_hours: float = REPEAT_WINDOW_HOURS_DEFAULT
    requires_exposure_unlock: bool = False  # 示人高档族：事件资格由示人锁门控
    rating: str = DEFAULT_CONTENT_RATING  # 仅展示边界，不进仿真

    def __post_init__(self) -> None:
        if not isinstance(self.type_id, str) or not self.type_id:
            raise ValueError("事件类型 id 须为非空字符串")
        vector = tuple(float(a) for a in self.base_effect)
        if len(vector) != am.AXIS_COUNT:
            raise ValueError(f"AxisCount 须为 {am.AXIS_COUNT} 元")
        if any(abs(a) > 1.0 + 1e-12 for a in vector):
            raise ValueError(f"{self.type_id}: base_effect 每轴须在 [-1, 1]")
        if sum(abs(a) for a in vector) > 1.0 + 1e-12:
            raise ValueError(f"{self.type_id}: base_effect 须满足 Σ|v_i| ≤ 1")
        if not (STEP_SIZE_MIN <= float(self.default_step) <= STEP_SIZE_MAX):
            raise ValueError(f"{self.type_id}: default_step 须在 [0.05, 1.05]")
        if self.default_mode not in (am.MODE_NATURAL, am.MODE_EXCLUSIVE):
            raise ValueError(f"{self.type_id}: 未知 default_mode {self.default_mode!r}")
        if self.allowed_axes is not None:
            mask = tuple(bool(a) for a in self.allowed_axes)
            if len(mask) != am.AXIS_COUNT:
                raise ValueError(f"{self.type_id}: allowed_axes 须为 {am.AXIS_COUNT} 元")
            object.__setattr__(self, "allowed_axes", mask)
        if self.repeat_policy not in REPEAT_POLICIES:
            raise ValueError(f"{self.type_id}: 未知 repeat_policy {self.repeat_policy!r}")
        if not (0.0 < float(self.repeat_floor) <= 1.0):
            raise ValueError(f"{self.type_id}: repeat_floor 须在 (0, 1]")
        if float(self.repeat_ceil) < 1.0:
            raise ValueError(f"{self.type_id}: repeat_ceil 须 ≥ 1")
        if float(self.repeat_half) <= 0.0:
            raise ValueError(f"{self.type_id}: repeat_half 须 > 0")
        if float(self.repeat_window_hours) <= 0.0:
            raise ValueError(f"{self.type_id}: repeat_window_hours 须 > 0")
        object.__setattr__(self, "requires_exposure_unlock",
                           bool(self.requires_exposure_unlock))
        object.__setattr__(self, "rating", normalize_rating(self.rating))
        object.__setattr__(self, "base_effect", vector)


#: 首批种子类型（方向可按叙事校准后集中修改）。
EVENT_TYPES: Dict[str, EventTypeSpec] = {
    "general": EventTypeSpec(
        "general", "一般（无推动）", (0.0, 0.0, 0.0),
        category="general", default_step=0.5),
    "contact.advance": EventTypeSpec(
        "contact.advance", "接触推进", (1.0, 0.0, 0.0),
        category="daily", default_step=0.5),
    "contact.retreat": EventTypeSpec(
        "contact.retreat", "接触回撤", (-1.0, 0.0, 0.0),
        category="daily", default_step=0.5),
    "exposure.reveal": EventTypeSpec(
        "exposure.reveal", "示人外放", (0.0, 1.0, 0.0),
        category="daily", default_step=0.5,
        requires_exposure_unlock=True),
    "exposure.conceal": EventTypeSpec(
        "exposure.conceal", "示人收敛", (0.0, -1.0, 0.0),
        category="daily", default_step=0.5),
    "regard.press": EventTypeSpec(
        "regard.press", "俯视施压", (0.0, 0.0, 1.0),
        category="daily", default_step=0.5),
    "regard.level": EventTypeSpec(
        "regard.level", "俯视平视", (0.0, 0.0, -1.0),
        category="daily", default_step=0.5),
    "intimacy.advance": EventTypeSpec(
        "intimacy.advance", "亲密推进", (0.5, 0.5, 0.0),
        category="intimate", default_step=0.4),
}


@dataclass(frozen=True)
class EventInput:
    """v2 事件载荷：只有 ``type`` 是语义输入，方向由类型登记表维护。"""

    type: Optional[str] = DEFAULT_EVENT_TYPE
    step_size: Optional[float] = None
    source: str = "system"
    tags: Tuple[str, ...] = field(default_factory=tuple)
    mode: Optional[str] = None
    allowed_axes: Optional[am.AxisMask] = None
    rule: str = ""

    def __post_init__(self) -> None:
        if self.type is not None and not isinstance(self.type, str):
            raise ValueError("type 须为字符串或 None")
        if self.source not in EVENT_SOURCES:
            raise ValueError(f"未知事件来源：{self.source!r}")
        if self.mode is not None and self.mode not in (
                am.MODE_NATURAL, am.MODE_EXCLUSIVE):
            raise ValueError(f"未知事件意图：{self.mode!r}")
        if isinstance(self.tags, str):
            raise ValueError("tags 须为字符串序列，不能直接是单个字符串")
        tags = tuple(str(t) for t in self.tags)
        object.__setattr__(self, "tags", tags)
        if self.allowed_axes is not None:
            mask = tuple(bool(a) for a in self.allowed_axes)
            if len(mask) != am.AXIS_COUNT:
                raise ValueError(f"allowed_axes 须为 {am.AXIS_COUNT} 元")
            object.__setattr__(self, "allowed_axes", mask)


def repeat_ratio(policy: str, prior_count: int, *,
                 floor: float = REPEAT_FLOOR_DEFAULT,
                 ceil: float = REPEAT_CEIL_DEFAULT,
                 half: float = REPEAT_HALF_DEFAULT) -> float:
    """同类型重复响应倍率 ρ。

    ``prior_count`` 为近期窗口内同类型历史出现次数（本次之前）；首次出现
    时为 0 → ρ=1。三种策略均为有界单调：
    ``none`` 恒 1；``attenuate`` 单调降到 ``floor``；``amplify`` 单调升到 ``ceil``。
    """
    if policy not in REPEAT_POLICIES:
        raise ValueError(f"未知 repeat_policy：{policy!r}")
    if prior_count < 0:
        raise ValueError("prior_count 不能为负")
    if policy == REPEAT_POLICY_NONE:
        return 1.0
    if not (0.0 < floor <= 1.0):
        raise ValueError("repeat_floor 须在 (0, 1]")
    if ceil < 1.0:
        raise ValueError("repeat_ceil 须 ≥ 1")
    if half <= 0.0:
        raise ValueError("repeat_half 须 > 0")
    u = float(int(prior_count))
    progress = u / (float(half) + u)
    if policy == REPEAT_POLICY_ATTENUATE:
        return _clamp(1.0 - (1.0 - float(floor)) * progress,
                      float(floor), 1.0)
    return _clamp(1.0 + (float(ceil) - 1.0) * progress, 1.0, float(ceil))


@dataclass(frozen=True)
class ResolvedEvent:
    """事件载荷解析结果：方向、默认/覆盖强度与重复倍率均已显式。"""

    requested_type: str
    type_id: str
    display_name: str
    category: str
    base_effect: am.AxisVector
    mode: str
    allowed_axes: Optional[am.AxisMask]
    step_size: float
    repeat_count: int
    repeat_policy: str
    repeat_ratio: float
    effective_step: float
    source: str
    tags: Tuple[str, ...]
    rule: str
    warnings: Tuple[str, ...] = ()

    def log_fields(self) -> Dict[str, object]:
        """写入事件日志的载荷字段（供回放复算）。"""
        return {
            "requested_type": self.requested_type,
            "event_type": self.type_id,
            "category": self.category,
            "base_effect": self.base_effect,
            "normalized_mode": self.mode,
            "allowed_axes": self.allowed_axes,
            "step_size": self.step_size,
            "repeat_count": self.repeat_count,
            "repeat_policy": self.repeat_policy,
            "repeat_ratio": self.repeat_ratio,
            "effective_step": self.effective_step,
            "source": self.source,
            "tags": self.tags,
            "rule": self.rule,
            "warnings": self.warnings,
        }


def _effective_allowed_axes(spec: EventTypeSpec, mode: str,
                            input_mask: Optional[am.AxisMask]
                            ) -> Optional[am.AxisMask]:
    if mode != am.MODE_EXCLUSIVE:
        return None
    if input_mask is not None:
        return input_mask
    if spec.allowed_axes is not None:
        return spec.allowed_axes
    return tuple(abs(a) > 1e-12 for a in spec.base_effect)


def resolve_event(event: EventInput, *,
                  prior_same_type_count: int = 0,
                  registry: Optional[Mapping[str, EventTypeSpec]] = None
                  ) -> ResolvedEvent:
    """解析事件载荷：类型 → 方向 / 类别 / 默认值，显式化强度与重复倍率。"""
    types = EVENT_TYPES if registry is None else registry
    requested = event.type if event.type not in (None, "") else DEFAULT_EVENT_TYPE
    warnings = []
    spec = types.get(requested)
    if spec is None:
        spec = types.get(DEFAULT_EVENT_TYPE)
        if spec is None:
            raise ValueError(
                f"事件类型表缺少默认类型 {DEFAULT_EVENT_TYPE!r}")
        warnings.append(
            f"未登记事件类型 {requested!r}，按 {DEFAULT_EVENT_TYPE} 处理")
        requested_type = requested
    else:
        requested_type = requested

    step = float(spec.default_step if event.step_size is None
                 else event.step_size)
    if not math.isfinite(step):
        raise ValueError("step_size 须为有限数值")
    raw_step = step
    step = _clamp(step, STEP_SIZE_MIN, STEP_SIZE_MAX)
    if step != raw_step:
        warnings.append(
            f"step_size={raw_step} 越界，夹取到 [{STEP_SIZE_MIN}, {STEP_SIZE_MAX}]")

    mode = event.mode if event.mode is not None else spec.default_mode
    if mode not in (am.MODE_NATURAL, am.MODE_EXCLUSIVE):
        raise ValueError(f"未知事件意图：{mode!r}")
    allowed = _effective_allowed_axes(spec, mode, event.allowed_axes)

    ratio = repeat_ratio(
        spec.repeat_policy, prior_same_type_count,
        floor=spec.repeat_floor, ceil=spec.repeat_ceil, half=spec.repeat_half)
    normalized, _ = am.normalize_effect(spec.base_effect)
    return ResolvedEvent(
        requested_type=requested_type, type_id=spec.type_id,
        display_name=spec.display_name, category=spec.category,
        base_effect=normalized, mode=mode, allowed_axes=allowed,
        step_size=step, repeat_count=int(prior_same_type_count) + 1,
        repeat_policy=spec.repeat_policy, repeat_ratio=ratio,
        effective_step=step * ratio, source=event.source, tags=event.tags,
        rule=event.rule, warnings=tuple(warnings))


# ---------------------------------------------------------------------------
# 日常性格快照与主通道阻尼
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ShallowTraits:
    """日常性格四格静态快照（值域外的输入在计算与 ``clamped`` 时夹取）。"""

    interpersonal_need: float = 0.5
    tolerance: float = 0.5
    public_restraint: float = 0.5
    trait_anchor: float = TRAIT_ANCHOR_REFERENCE

    @classmethod
    def neutral(cls) -> "ShallowTraits":
        """中性参考点：前三格 0.5、特质锚定 3.0。"""
        return cls()

    def clamped(self) -> "ShallowTraits":
        values = {}
        for spec in TRAIT_FIELD_SPECS:
            values[spec.field_id] = _clamp(
                float(getattr(self, spec.field_id)),
                spec.value_min, spec.value_max)
        return ShallowTraits(**values)

    def normalized(self, field_id: str) -> float:
        """取该字段夹取到登记值域后的值。"""
        spec = trait_field(field_id)
        return _clamp(float(getattr(self, field_id)),
                      spec.value_min, spec.value_max)

    def bias(self, field_id: str) -> float:
        """偏性 ``b = 2n − 1 ∈ [-1, 1]``（仅前三格）；第四格抛 ``ValueError``。"""
        spec = trait_field(field_id)
        if spec.axis_index is None:
            raise ValueError(f"{field_id} 无轴偏性")
        return 2.0 * self.normalized(field_id) - 1.0

    def pole_bias(self, field_id: str) -> float:
        """她在这根轴上的性格偏向 ``t = p · b``（正=偏坐标高端）。"""
        spec = trait_field(field_id)
        return spec.axis_pole * self.bias(field_id)


def resolve_initial_traits(recommended: Optional[object] = None,
                           overrides: Optional[Mapping[str, float]] = None
                           ) -> ShallowTraits:
    """新建角色的日常性格初值：中性 → 心智模型推荐 → 角色卡/玩家覆盖。

    ``recommended`` 可为 ``ShallowTraits`` 或字段 id → 数值的映射；缺省/越界
    按登记值域夹取。心智模型只在此刻提供推荐初值，之后角色卡是唯一来源。
    """
    values = {spec.field_id: spec.neutral for spec in TRAIT_FIELD_SPECS}
    if recommended is not None:
        if isinstance(recommended, ShallowTraits):
            source = {spec.field_id: getattr(recommended, spec.field_id)
                      for spec in TRAIT_FIELD_SPECS}
        elif isinstance(recommended, Mapping):
            unknown = [key for key in recommended
                       if key not in TRAIT_FIELDS]
            if unknown:
                raise KeyError(
                    "未登记的日常性格推荐字段：" + "、".join(map(str, unknown)))
            source = recommended
        else:
            raise TypeError("recommended 须为 ShallowTraits 或映射")
        for key, value in source.items():
            spec = TRAIT_FIELDS[key]
            values[key] = _clamp(float(value),
                                 spec.value_min, spec.value_max)
    if overrides is not None:
        unknown = [key for key in overrides if key not in TRAIT_FIELDS]
        if unknown:
            raise KeyError(
                "未登记的日常性格覆盖字段：" + "、".join(map(str, unknown)))
        for key, value in overrides.items():
            spec = TRAIT_FIELDS[key]
            values[key] = _clamp(float(value),
                                 spec.value_min, spec.value_max)
    return ShallowTraits(**values)


def traits_from_personality(personality) -> ShallowTraits:
    """角色卡 → 日常性格快照（旧档缺字段按中性默认补齐，值域夹取）。

    前三格读同名角色卡字段；特质锚定沿用 ``skip_base_prob``。``None`` 返回
    中性快照。
    """
    if personality is None:
        return ShallowTraits.neutral()
    values = {}
    for spec in TRAIT_FIELD_SPECS:
        raw = getattr(personality, spec.storage_key, spec.neutral)
        try:
            number = float(raw)
        except (TypeError, ValueError):
            number = spec.neutral
        if not math.isfinite(number):
            number = spec.neutral
        values[spec.field_id] = _clamp(number, spec.value_min, spec.value_max)
    return ShallowTraits(**values)


@dataclass(frozen=True)
class AxisDamping:
    """单轴阻尼解释记录。"""

    field_id: str
    axis: int
    normalized: float
    bias: float
    pole_bias: float
    component: float
    relation: str          # "toward" / "against" / "neutral"
    coefficient: float


@dataclass(frozen=True)
class ShallowResponse:
    """一次事件在浅层作用后的结果与解释记录。"""

    input_effect: am.AxisVector
    damped_effect: am.AxisVector      # 逐轴阻尼后、偏转上限前
    effect: am.AxisVector             # 最终浅层作用向量
    damping: Tuple[AxisDamping, ...]
    deflection_deg: float             # 原方向与阻尼向量的夹角
    capped_deflection_deg: float      # 回拉后的实际夹角
    deflection_cap_applied: bool
    cap_weight: float                 # 回拉凸组合中向原方向靠拢的权重 λ

    def log_fields(self) -> Dict[str, object]:
        """写入事件日志的浅层字段（供回放复算）。"""
        return {
            "shallow_damping": tuple(item.coefficient
                                     for item in self.damping),
            "shallow_effect": self.effect,
            "shallow_deflection_deg": self.capped_deflection_deg,
            "shallow_deflection_raw_deg": self.deflection_deg,
            "shallow_cap_applied": self.deflection_cap_applied,
            "shallow_cap_weight": self.cap_weight,
            "shallow_axes": tuple({
                "field_id": item.field_id,
                "axis": item.axis,
                "normalized": item.normalized,
                "bias": item.bias,
                "pole_bias": item.pole_bias,
                "component": item.component,
                "relation": item.relation,
                "coefficient": item.coefficient,
            } for item in self.damping),
        }


def angle_deg(a: Sequence[float], b: Sequence[float]) -> float:
    """两向量的夹角（度）；任一为零向量时返回 0。"""
    va = tuple(float(x) for x in a)
    vb = tuple(float(x) for x in b)
    norm_a = math.sqrt(sum(x * x for x in va))
    norm_b = math.sqrt(sum(x * x for x in vb))
    if norm_a < 1e-12 or norm_b < 1e-12:
        return 0.0
    dot = sum(x * y for x, y in zip(va, vb))
    cross = (
        va[1] * vb[2] - va[2] * vb[1],
        va[2] * vb[0] - va[0] * vb[2],
        va[0] * vb[1] - va[1] * vb[0],
    )
    cross_norm = math.sqrt(sum(x * x for x in cross))
    return math.degrees(math.atan2(cross_norm, dot))


def axis_damping(traits: ShallowTraits,
                 effect: Sequence[float]) -> Tuple[AxisDamping, ...]:
    """逐轴逆性格偏向阻尼系数与解释项。

    对每根轴：``u·t < 0``（位移逆她当前偏向）时系数为
    ``1 − r_max·|b|``，否则为 1；顺偏向不放大、中性恒等、保号。
    """
    vector = tuple(float(a) for a in effect)
    if len(vector) != am.AXIS_COUNT:
        raise ValueError(f"effect 须为 {am.AXIS_COUNT} 元")
    records = []
    for axis, field_id in enumerate(_AXIS_FIELD_IDS):
        spec = TRAIT_FIELDS[field_id]
        normalized = traits.normalized(field_id)
        bias = 2.0 * normalized - 1.0
        pole_bias = spec.axis_pole * bias
        component = vector[axis]
        if component == 0.0 or bias == 0.0 or pole_bias == 0.0:
            relation = "neutral"
            coefficient = 1.0
        elif component * pole_bias < 0.0:
            relation = "against"
            coefficient = 1.0 - spec.r_max * abs(bias)
        else:
            relation = "toward"
            coefficient = 1.0
        records.append(AxisDamping(
            field_id=field_id, axis=axis, normalized=normalized,
            bias=bias, pole_bias=pole_bias, component=component,
            relation=relation, coefficient=coefficient))
    return tuple(records)


def _cap_deflection(direction: Sequence[float], damped: Sequence[float],
                    cap_deg: float
                    ) -> Tuple[Tuple[float, ...], bool, float]:
    """把阻尼向量在 ``direction`` 与 ``damped`` 张成的平面内转回上限内。"""
    raw_angle = angle_deg(direction, damped)
    if raw_angle <= cap_deg + 1e-12:
        return tuple(damped), False, 0.0
    base = tuple(float(a) for a in direction)
    target = tuple(float(a) for a in damped)

    def blend(weight: float) -> Tuple[float, ...]:
        return tuple(
            (1.0 - weight) * target[i] + weight * base[i]
            for i in range(am.AXIS_COUNT))

    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if angle_deg(base, blend(mid)) > cap_deg:
            lo = mid
        else:
            hi = mid
    mix = blend(hi)
    # 兜底：极少数浮点边界下仍超上限时直接取原向量（λ=1，夹角 0）。
    if angle_deg(base, mix) > cap_deg + 1e-9:
        return base, True, 1.0
    return mix, True, hi


def apply_shallow_damping(traits: ShallowTraits,
                          effect: Sequence[float],
                          cap_deg: float = DEFLECTION_CAP_DEG
                          ) -> ShallowResponse:
    """主通道：内核解析后的方向向量 → 逐轴阻尼 → 偏转上限回拉。

    只减不增、不改符号、不重新归一化抬回 L1 预算；不修改输入向量。
    """
    vector = tuple(float(a) for a in effect)
    if len(vector) != am.AXIS_COUNT:
        raise ValueError(f"effect 须为 {am.AXIS_COUNT} 元")
    damping = axis_damping(traits, vector)
    damped = tuple(damping[i].coefficient * vector[i]
                   for i in range(am.AXIS_COUNT))
    final, applied, weight = _cap_deflection(vector, damped, float(cap_deg))
    return ShallowResponse(
        input_effect=vector, damped_effect=damped, effect=final,
        damping=damping, deflection_deg=angle_deg(vector, damped),
        capped_deflection_deg=angle_deg(vector, final),
        deflection_cap_applied=applied, cap_weight=weight)


@dataclass(frozen=True)
class ShallowEventResult:
    """一次三轴事件经日常性格调制后的结果与合成日志。"""

    state: am.AxisState
    resolved: ResolvedEvent
    direction: am.DirectionResult
    response: ShallowResponse
    kernel: am.EventResult

    def log_fields(self) -> Dict[str, object]:
        """合成日志：事件载荷、内核方向、浅层阻尼与最终坐标统一可复算。"""
        fields = dict(self.resolved.log_fields())
        fields.update(self.response.log_fields())
        log = self.kernel.log
        fields.update({
            "input_effect": log.input_effect,
            "applied_effect": log.applied_effect,
            "kernel_applied_effect": self.direction.applied_effect,
            "mode": log.mode,
            "allowed_axes": log.allowed_axes,
            "step_size": log.step_size,
            "action_points": log.action_points,
            "coordinates_before": log.coordinates_before,
            "coordinates_after": log.coordinates_after,
            "destruction_before": log.destruction_before,
            "destruction_after": log.destruction_after,
            "rotation_angle": log.rotation_angle,
        })
        return fields


def apply_shallow_event(state: am.AxisState, params: am.AxisParams,
                        traits: ShallowTraits, event: EventInput, *,
                        action_points: float = am.NEUTRAL_ACTION_POINTS,
                        prior_same_type_count: int = 0,
                        registry: Optional[Mapping[str, EventTypeSpec]] = None
                        ) -> ShallowEventResult:
    """三轴事件编排：类型载荷解析 → 内核方向解析 → 逐轴阻尼 → 位移。

    逐轴阻尼与偏转上限发生在内核方向解析之后、贴边余量与单步上限之前；
    有效步长含重复倍率，只改位移幅度，不改方向。
    """
    resolved = resolve_event(
        event, prior_same_type_count=prior_same_type_count, registry=registry)
    direction = am.resolve_direction(
        resolved.base_effect, params, state.coordinates,
        action_points=action_points, mode=resolved.mode,
        allowed_axes=resolved.allowed_axes)
    response = apply_shallow_damping(traits, direction.applied_effect)
    kernel = am.step_from_direction(
        state, params, resolved.base_effect, direction,
        resolved.effective_step, action_points=action_points,
        rule=event.rule or resolved.type_id, applied_effect=response.effect)
    return ShallowEventResult(
        state=kernel.state, resolved=resolved, direction=direction,
        response=response, kernel=kernel)


# ---------------------------------------------------------------------------
# 副通道：归性回落、AP 消耗、聊天紧张基座、表态选项偏向
# ---------------------------------------------------------------------------

def falloff_ratio(trait_anchor: float) -> float:
    """归性回落比例/拍：``f(σ) = 0.015 · (1 + σ)``，σ 夹在 [0, 5]。"""
    sigma = _clamp(float(trait_anchor), 0.0, 5.0)
    return _clamp(FALLOFF_BASE + FALLOFF_SLOPE * sigma,
                  FALLOFF_MIN, FALLOFF_MAX)


def action_point_cost_factor(traits: ShallowTraits) -> float:
    """身心耐受副通道：AP 消耗系数 ``1 − 0.25·b``，范围 [0.75, 1.25]。"""
    return 1.0 - AP_COST_BIAS * traits.bias("tolerance")


def effective_action_point_cost(traits: ShallowTraits,
                                nominal_cost: float) -> int:
    """四舍五入（0.5 向上）后的有效 AP 消耗；0 成本保持 0。"""
    cost = float(nominal_cost)
    if cost <= 0.0:
        return 0
    return int(math.floor(cost * action_point_cost_factor(traits) + 0.5))


def tension_identity_offset(traits: ShallowTraits) -> float:
    """人际需求副通道：聊天紧张度的身份戒备基座（未乘身份权重）。"""
    return TENSION_IDENTITY_BIAS * traits.bias("interpersonal_need")


def tension_value(traits: ShallowTraits, *, world_stance: float,
                  relationship_offset: float, event_pressure: float,
                  identity_weight: float = 0.4,
                  world_weight: float = 0.6,
                  pressure_weight: float = 0.3) -> float:
    """含人际需求基座的聊天紧张度（纯派生，夹在 [0, 1]）。"""
    identity = float(relationship_offset) + tension_identity_offset(traits)
    return _clamp(world_weight * float(world_stance)
                  + identity_weight * identity
                  + pressure_weight * float(event_pressure), 0.0, 1.0)


def statement_option_factor(traits: ShallowTraits, *,
                            licensed: bool,
                            exposure_coordinate: float,
                            polarity: int) -> float:
    """人前约束副通道：已许可且示人高档时，既有表态选项的权重系数。

    ``exposure_coordinate`` 为观测示人坐标：调用方先经 :func:`exposure_observed`
    重映射，与示人锁、解锁触发共用观测 e 口径。条件不满足（未许可或示人档位
    低于 3）时严格为 1；不产生新选项。
    """
    if polarity not in (OPTION_POLARITY_EXTEND, OPTION_POLARITY_WITHDRAW,
                        OPTION_POLARITY_NONE):
        raise ValueError(f"未知选项极性：{polarity!r}")
    if not licensed or polarity == OPTION_POLARITY_NONE:
        return 1.0
    if am.axis_level(float(exposure_coordinate)) < EXPOSURE_HIGH_MIN_LEVEL:
        return 1.0
    factor = 1.0 - OPTION_WEIGHT_BIAS * (
        traits.bias("public_restraint") * polarity)
    return _clamp(factor, 1.0 - OPTION_WEIGHT_BIAS,
                  1.0 + OPTION_WEIGHT_BIAS)


def exposure_observed(exposure: float, height: float) -> float:
    """示人观测重映射：体型抬升观测下界，上界恒定，正常身高逐位恒等。

    ``L = min(CAP, K · log10(h / 1.6))``；``e_obs`` 把内在区间 ``[0, 4.5]``
    线性压缩到 ``[L, 4.5]``。``height <= 1.6`` 时直接返回夹取后的 ``exposure``；
    ``e=0`` 返回 ``L``，``e=4.5`` 恒为 4.5。纯派生，不落库、不进内核。
    """
    try:
        e = float(exposure)
    except (TypeError, ValueError):
        e = 0.0
    if not math.isfinite(e):
        e = 0.0
    e = _clamp(e, am.MIN_COORDINATE, am.MAX_COORDINATE)
    try:
        h = float(height)
    except (TypeError, ValueError):
        h = OBSERVATION_BASE_HEIGHT
    if not math.isfinite(h) or h <= OBSERVATION_BASE_HEIGHT:
        return e
    t = math.log10(h / OBSERVATION_BASE_HEIGHT)
    lift = min(OBSERVATION_REMAP_CAP, OBSERVATION_REMAP_K * t)
    if lift <= 0.0:
        return e
    if e <= am.MIN_COORDINATE:
        return lift
    if e >= am.MAX_COORDINATE:
        return am.MAX_COORDINATE
    observed = lift + e * (am.MAX_COORDINATE - lift) / am.MAX_COORDINATE
    return _clamp(observed, am.MIN_COORDINATE, am.MAX_COORDINATE)


def exposure_unlock_prob(restraint: float, attempts: int, *,
                         scale: float = EXPOSURE_UNLOCK_SCALE) -> float:
    """示人锁突破概率：``min(1, scale · max(0, 1 − 2·restraint) · (attempts+1))``。

    ``restraint`` 为人前约束（0 坦然外放 → 因子 1，0.25 → 0.5，≥0.5 → 0）。
    不触发随机数；掷骰由调用方完成并记录结果。
    """
    try:
        r = float(restraint)
    except (TypeError, ValueError):
        r = 0.5
    if not math.isfinite(r):
        r = 0.5
    r = _clamp(r, 0.0, 1.0)
    factor = max(0.0, 1.0 - 2.0 * r)
    try:
        n = int(attempts)
    except (TypeError, ValueError):
        n = 0
    if n < 0:
        n = 0
    try:
        s = float(scale)
    except (TypeError, ValueError):
        s = EXPOSURE_UNLOCK_SCALE
    if not math.isfinite(s) or s < 0.0:
        s = 0.0
    return min(1.0, s * factor * (n + 1))
