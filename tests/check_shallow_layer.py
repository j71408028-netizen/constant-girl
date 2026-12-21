# -*- coding: utf-8 -*-
"""日常性格（浅层）纯函数层自检：Phase 1 口径回归。

用法：``python tests/check_shallow_layer.py``
只跑纯数值与登记表，不建窗口、不联网、不碰 data/。
"""

import itertools
import math
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core import shallow_layer as sl  # noqa: E402
from core.models import Personality  # noqa: E402

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


def close(a, b, tol=1e-9):
    return abs(a - b) <= tol


def vec_close(a, b, tol=1e-9):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def _neutral():
    return sl.ShallowTraits.neutral()


# ---------------- 1. 字段登记表 ----------------

ids = tuple(spec.field_id for spec in sl.TRAIT_FIELD_SPECS)
check("四格字段 id 与顺序",
      ids == ("interpersonal_need", "tolerance", "public_restraint",
              "trait_anchor"), ids)
check("登记表与 TRAIT_FIELDS 一致",
      set(sl.TRAIT_FIELDS) == set(ids)
      and all(sl.TRAIT_FIELDS[i] is s for i, s in zip(ids, sl.TRAIT_FIELD_SPECS)))
check("前三格值域 [0,1]、中性/默认 0.5",
      all((s.value_min, s.value_max, s.neutral, s.default)
          == (0.0, 1.0, 0.5, 0.5)
          for s in sl.TRAIT_FIELD_SPECS if s.axis_index is not None))
anchor = sl.TRAIT_FIELDS["trait_anchor"]
check("特质锚定沿用 skip_base_prob、值域 [0,5]、参考点 3.0",
      (anchor.storage_key, anchor.value_min, anchor.value_max,
       anchor.neutral, anchor.default) == ("skip_base_prob", 0.0, 5.0, 3.0, 3.0))
check("三根轴各且仅有一根主字段",
      sorted(s.axis_index for s in sl.TRAIT_FIELD_SPECS
             if s.axis_index is not None) == [0, 1, 2]
      and sl._AXIS_FIELD_IDS
      == ("tolerance", "public_restraint", "interpersonal_need"))
check("轴极向：接触 +1，示人/俯视 -1",
      (sl.TRAIT_FIELDS["tolerance"].axis_pole,
       sl.TRAIT_FIELDS["public_restraint"].axis_pole,
       sl.TRAIT_FIELDS["interpersonal_need"].axis_pole) == (1, -1, -1))
check("统一常数基线",
      (sl.R_MAX, sl.DEFLECTION_CAP_DEG, sl.AP_COST_BIAS,
       sl.TENSION_IDENTITY_BIAS, sl.OPTION_WEIGHT_BIAS)
      == (0.30, 10.0, 0.25, 0.10, 0.25))

# ---------------- 2. 初值解析（推荐 → 覆盖） ----------------

neutral = _neutral()
check("中性快照就是默认值",
      (neutral.interpersonal_need, neutral.tolerance,
       neutral.public_restraint, neutral.trait_anchor) == (0.5, 0.5, 0.5, 3.0))
rec = sl.resolve_initial_traits(
    {"interpersonal_need": 0.7, "tolerance": 1.5, "trait_anchor": -2.0})
check("推荐值夹取到值域",
      (rec.interpersonal_need, rec.tolerance,
       rec.public_restraint, rec.trait_anchor) == (0.7, 1.0, 0.5, 0.0))
rec2 = sl.resolve_initial_traits(rec, {"tolerance": 0.25})
check("角色卡/玩家覆盖优先于推荐",
      rec2.interpersonal_need == 0.7 and rec2.tolerance == 0.25)
try:
    sl.resolve_initial_traits({"unknown_field": 1.0})
    bad_key = False
except KeyError:
    bad_key = True
check("未登记的推荐字段拒绝", bad_key)
check("推荐可传 ShallowTraits",
      sl.resolve_initial_traits(rec2) == rec2)

# ---------------- 3. 事件载荷（类型驱动） ----------------


def _registry(extra=None):
    table = dict(sl.EVENT_TYPES)
    if extra:
        table.update(extra)
    return table


def test_event_payload():
    ok = True
    details = []
    spec = sl.EVENT_TYPES["intimacy.advance"]
    resolved = sl.resolve_event(sl.EventInput(type="intimacy.advance"))
    ok = ok and resolved.type_id == "intimacy.advance"
    ok = ok and resolved.category == "intimate"
    ok = ok and resolved.base_effect == spec.base_effect
    ok = ok and resolved.step_size == spec.default_step
    ok = ok and resolved.effective_step == spec.default_step
    ok = ok and resolved.repeat_count == 1 and resolved.repeat_ratio == 1.0
    ok = ok and resolved.mode == am.MODE_NATURAL
    ok = ok and resolved.allowed_axes is None
    if not ok:
        details.append("基本解析")
    # 显式强度覆盖与夹取
    r = sl.resolve_event(sl.EventInput(type="contact.advance", step_size=0.8))
    if r.step_size != 0.8 or r.effective_step != 0.8:
        ok = False
        details.append("step 覆盖")
    r = sl.resolve_event(sl.EventInput(type="contact.advance", step_size=9.0))
    if r.step_size != sl.STEP_SIZE_MAX or not r.warnings:
        ok = False
        details.append("step 上夹取")
    r = sl.resolve_event(sl.EventInput(type="contact.advance", step_size=0.0))
    if r.step_size != sl.STEP_SIZE_MIN or not r.warnings:
        ok = False
        details.append("step 下夹取")
    # 未知类型回落 general，零方向 + 警告
    r = sl.resolve_event(sl.EventInput(type="not.registered"))
    if (r.type_id != "general" or r.base_effect != (0.0, 0.0, 0.0)
            or r.requested_type != "not.registered" or not r.warnings):
        ok = False
        details.append("未知类型")
    # 缺失 type 也走 general
    r = sl.resolve_event(sl.EventInput(type=None))
    if r.type_id != "general" or r.requested_type != "general":
        ok = False
        details.append("空类型")
    # tags 不参与方向/强度/重复
    a = sl.resolve_event(sl.EventInput(
        type="exposure.reveal", tags=("旅行", "daily")))
    b = sl.resolve_event(sl.EventInput(type="exposure.reveal"))
    if (a.base_effect, a.step_size, a.effective_step, a.repeat_ratio) != (
            b.base_effect, b.step_size, b.effective_step, b.repeat_ratio):
        ok = False
        details.append("tags 隔离")
    # exclusive：缺省取 base_effect 非零轴；显式掩码优先
    r = sl.resolve_event(sl.EventInput(type="intimacy.advance",
                                       mode=am.MODE_EXCLUSIVE))
    if r.mode != am.MODE_EXCLUSIVE or r.allowed_axes != (True, True, False):
        ok = False
        details.append("exclusive 默认掩码")
    r = sl.resolve_event(sl.EventInput(
        type="general", mode=am.MODE_EXCLUSIVE,
        allowed_axes=(False, True, False)))
    if r.allowed_axes != (False, True, False):
        ok = False
        details.append("exclusive 显式掩码")
    # natural 忽略掩码
    r = sl.resolve_event(sl.EventInput(
        type="contact.advance", mode=am.MODE_NATURAL,
        allowed_axes=(False, True, False)))
    if r.allowed_axes is not None:
        ok = False
        details.append("natural 忽略掩码")
    # 合法性
    try:
        sl.EventInput(source="unknown")
        ok = False
        details.append("source 校验")
    except ValueError:
        pass
    try:
        sl.EventInput(type="contact.advance", mode="weird")
        ok = False
        details.append("mode 校验")
    except ValueError:
        pass
    try:
        sl.EventTypeSpec("bad", "坏", (1.0, 1.0, 0.0))
        ok = False
        details.append("base_effect L1 校验")
    except ValueError:
        pass
    return ok, details


ok, details = test_event_payload()
check("事件载荷：类型方向、强度覆盖、未知回落、掩码与校验", ok, details)

# ---------------- 4. 类型重复响应 ----------------

check("重复倍率：首次出现恒为 1",
      all(sl.repeat_ratio(p, 0) == 1.0
          for p in (sl.REPEAT_POLICY_NONE, sl.REPEAT_POLICY_ATTENUATE,
                    sl.REPEAT_POLICY_AMPLIFY)))
check("重复倍率：none 恒 1",
      all(sl.repeat_ratio(sl.REPEAT_POLICY_NONE, k) == 1.0
          for k in range(0, 50)))
atten = [sl.repeat_ratio(sl.REPEAT_POLICY_ATTENUATE, k)
         for k in range(0, 40)]
ampl = [sl.repeat_ratio(sl.REPEAT_POLICY_AMPLIFY, k)
        for k in range(0, 40)]
check("attenuate 单调不增且有界 [0.5, 1]",
      all(atten[i] >= atten[i + 1] > 0.5 for i in range(len(atten) - 1))
      and atten[0] == 1.0 and close(atten[3], 0.75))
check("amplify 单调不减且有界 [1, 1.5]",
      all(ampl[i] <= ampl[i + 1] < 1.5 for i in range(len(ampl) - 1))
      and ampl[0] == 1.0 and close(ampl[3], 1.25))
check("重复倍率大计数渐近仍严格有界",
      sl.REPEAT_FLOOR_DEFAULT <= sl.repeat_ratio(
          sl.REPEAT_POLICY_ATTENUATE, 10 ** 6) <= 1.0
      and 1.0 <= sl.repeat_ratio(sl.REPEAT_POLICY_AMPLIFY, 10 ** 6)
      <= sl.REPEAT_CEIL_DEFAULT)
try:
    sl.repeat_ratio(sl.REPEAT_POLICY_ATTENUATE, -1)
    bad_neg = False
except ValueError:
    bad_neg = True
check("重复计数不能为负", bad_neg)

custom = dict(sl.EVENT_TYPES)
custom["contact.advance"] = sl.EventTypeSpec(
    "contact.advance", "接触推进", (1.0, 0.0, 0.0),
    category="daily", default_step=0.5,
    repeat_policy=sl.REPEAT_POLICY_ATTENUATE)
e0 = sl.resolve_event(sl.EventInput(type="contact.advance"),
                      prior_same_type_count=0, registry=custom)
e3 = sl.resolve_event(sl.EventInput(type="contact.advance"),
                      prior_same_type_count=3, registry=custom)
check("类型策略只改有效强度，不改方向",
      e0.base_effect == e3.base_effect == (1.0, 0.0, 0.0)
      and e0.repeat_count == 1 and e3.repeat_count == 4
      and e0.repeat_ratio == 1.0 and close(e3.repeat_ratio, 0.75)
      and close(e3.effective_step, 0.5 * 0.75))
e3b = sl.resolve_event(sl.EventInput(type="contact.advance"),
                       prior_same_type_count=3, registry=custom)
check("同日志计数可复算", e3 == e3b)

# ---------------- 5. 中性即恒等（逐位） ----------------

neutral_identity = True
for (inbound, outbound, ap_strength, step_size, mode) in itertools.product(
        (-3.0, 0.0, 2.0), (-3.0, 0.0, 2.0), (0.0, 0.6),
        (0.05, 0.5, 1.05), (am.MODE_NATURAL, am.MODE_EXCLUSIVE)):
    params = am.AxisParams(
        baseline=(2.5, 2.5, 2.5), inbound_feedback_gain=inbound,
        outbound_feedback_gain=outbound,
        action_point_strength=ap_strength)
    state = am.AxisState((2.5, 2.5, 2.5))
    for effect in ((1, 0, 0), (0.4, -0.3, 0.3), (0, 0, 0),
                   (0.6, 0.6, 0.6)):
        log = am.event_step(
            state, params, effect, step_size, 80.0, mode).log
        response = sl.apply_shallow_damping(neutral, log.applied_effect)
        if (response.effect != log.applied_effect
                or any(item.coefficient != 1.0 for item in response.damping)
                or response.deflection_deg != 0.0
                or response.deflection_cap_applied):
            neutral_identity = False
check("中性浅层：事件方向逐位等于内核解析结果（全参数组合）",
      neutral_identity)
check("中性浅层：回落比例逐位等于现行固定 6%/拍",
      sl.falloff_ratio(3.0) == am.IDLE_FALLOFF_RATIO
      and sl.falloff_ratio(3.0) == 0.06)
check("中性浅层：AP 消耗系数 1、基座 0、选项系数 1",
      sl.action_point_cost_factor(neutral) == 1.0
      and sl.effective_action_point_cost(neutral, 7) == 7
      and sl.tension_identity_offset(neutral) == 0.0
      and all(sl.statement_option_factor(
          neutral, licensed=True, exposure_coordinate=4.0, polarity=p) == 1.0
          for p in (1, -1, 0)))

# ---------------- 6. 单调性、极值有界、保号 ----------------


def _step_range(start, stop, count=11):
    return [start + (stop - start) * i / (count - 1) for i in range(count)]


monotonic = True
for field_id in sl.SINGLE_AXIS_FIELDS:
    spec = sl.TRAIT_FIELDS[field_id]
    axis = spec.axis_index
    against_vector = [0.0, 0.0, 0.0]
    against_vector[axis] = -spec.axis_pole
    toward_vector = [0.0, 0.0, 0.0]
    toward_vector[axis] = spec.axis_pole
    coeffs = []
    for n in _step_range(0.5, 1.0):
        traits = sl.ShallowTraits(**{field_id: n})
        d_against = sl.axis_damping(traits, against_vector)[axis]
        d_toward = sl.axis_damping(traits, toward_vector)[axis]
        coeffs.append(d_against.coefficient)
        if d_toward.coefficient != 1.0:
            monotonic = False
        if n > 0.5 and d_against.relation != "against":
            monotonic = False
    if not all(coeffs[i] > coeffs[i + 1] for i in range(len(coeffs) - 1)):
        monotonic = False
    if not close(coeffs[-1], 1.0 - sl.R_MAX):
        monotonic = False
    # 0.5 -> 0 时反向同样严格单调到 0.70
    coeffs_low = []
    for n in _step_range(0.5, 0.0):
        traits = sl.ShallowTraits(**{field_id: n})
        d = sl.axis_damping(traits, toward_vector)[axis]
        d_opposite = sl.axis_damping(traits, against_vector)[axis]
        coeffs_low.append(d.coefficient)
        if d_opposite.coefficient != 1.0:
            monotonic = False
        if n < 0.5 and d.relation != "against":
            monotonic = False
    if not all(coeffs_low[i] > coeffs_low[i + 1]
               for i in range(len(coeffs_low) - 1)):
        monotonic = False
    if not close(coeffs_low[-1], 1.0 - sl.R_MAX):
        monotonic = False
check("逐轴单调：逆偏向系数从 1 严格降到 0.70，顺偏向恒 1",
      monotonic)

bounded = True
sign_preserved = True
no_amplify = True
for combo in itertools.product(
        (0.0, 0.25, 0.5, 0.75, 1.0), repeat=3):
    traits = sl.ShallowTraits(
        interpersonal_need=combo[0], tolerance=combo[1],
        public_restraint=combo[2], trait_anchor=3.0)
    for effect in ((1, 0, 0), (-1, 0, 0), (0, 1, 0),
                   (0.3, -0.4, 0.3), (0.5, 0.5, 0.5),
                   (-0.2, -0.6, 0.2), (0, 0, 0)):
        response = sl.apply_shallow_damping(traits, effect)
        for i, item in enumerate(response.damping):
            if not (0.70 - 1e-12 <= item.coefficient <= 1.0):
                bounded = False
            if effect[i] != 0.0:
                if response.effect[i] * effect[i] <= 0.0:
                    sign_preserved = False
            elif response.effect[i] != 0.0:
                sign_preserved = False
            if abs(response.effect[i]) > abs(effect[i]) + 1e-12:
                no_amplify = False
        if response.capped_deflection_deg > sl.DEFLECTION_CAP_DEG + 1e-9:
            bounded = False
        if abs(sum(response.effect)) > sum(abs(a) for a in effect) + 1e-12:
            no_amplify = False
check("有界：系数 ∈ [0.70, 1]、偏转 ≤ 10°", bounded)
check("保号：每个非零轴分量不翻号、零轴保持零", sign_preserved)
check("只减不增：不放大分量或 L1 预算", no_amplify)
source_effect = [-0.4, 0.0, 0.0]
snapshot = list(source_effect)
sl.apply_shallow_damping(sl.ShallowTraits(tolerance=1.0), source_effect)
check("输入向量不被修改（纯函数）", source_effect == snapshot)

# ---------------- 7. 多轴偏转上限 ----------------

max_ratio = math.sqrt(1.0 - sl.R_MAX)
scale = 1.0 / (1.0 + max_ratio)
u = (scale, scale * max_ratio, 0.0)
traits = sl.ShallowTraits(tolerance=0.0, public_restraint=0.5,
                          interpersonal_need=0.5)
resp = sl.apply_shallow_damping(traits, u)
check("最大角点：原偏转约 10.16°、超过 10° 上限",
      resp.deflection_deg > sl.DEFLECTION_CAP_DEG
      and close(resp.deflection_deg, math.degrees(math.atan(
          sl.R_MAX * max_ratio / (2.0 * (1.0 - sl.R_MAX)))), 0.02)
      and resp.deflection_cap_applied)
check("偏转上限：回拉后夹角 ≤ 10° 且贴近上限",
      resp.capped_deflection_deg <= sl.DEFLECTION_CAP_DEG + 1e-9
      and resp.capped_deflection_deg >= sl.DEFLECTION_CAP_DEG - 1e-6)
check("偏转上限：凸组合落在阻尼向量与原向量之间",
      all(min(resp.damped_effect[i], u[i]) - 1e-12
          <= resp.effect[i] <= max(resp.damped_effect[i], u[i]) + 1e-12
          for i in range(3))
      and 0.0 <= resp.cap_weight <= 1.0)
check("偏转上限：符号与 L1 预算仍不越界",
      all(resp.effect[i] * u[i] > 0.0 for i in range(2))
      and sum(abs(a) for a in resp.effect) <= sum(abs(a) for a in u) + 1e-12)
small = sl.apply_shallow_damping(
    sl.ShallowTraits(tolerance=1.0, public_restraint=0.5,
                     interpersonal_need=0.5), (-0.4, 0.0, 0.0))
check("单轴阻尼不产生偏转、不触发上限",
      small.deflection_deg == 0.0 and not small.deflection_cap_applied
      and close(small.effect[0], -0.4 * 0.70))
three_axis = sl.apply_shallow_damping(
    sl.ShallowTraits(tolerance=0.0, public_restraint=1.0,
                     interpersonal_need=1.0),
    (0.34, 0.33, -0.33))
check("三轴事件逐轴独立判定、符号保持、偏转 ≤ 10°",
      all(three_axis.damping[i].axis == i for i in range(3))
      and all(three_axis.effect[i] * (0.34, 0.33, -0.33)[i] > 0
              for i in range(3))
      and three_axis.capped_deflection_deg <= sl.DEFLECTION_CAP_DEG + 1e-9)
# 各轴系数只依赖本轴字段
base_resp = sl.apply_shallow_damping(
    sl.ShallowTraits(tolerance=0.2, public_restraint=0.5,
                     interpersonal_need=0.5), (0.3, 0.3, 0.3))
other_resp = sl.apply_shallow_damping(
    sl.ShallowTraits(tolerance=0.2, public_restraint=0.9,
                     interpersonal_need=0.1), (0.3, 0.3, 0.3))
check("单轴系数不受其他字段影响",
      base_resp.damping[0].coefficient == other_resp.damping[0].coefficient
      and base_resp.damping[1].coefficient == base_resp.damping[1].coefficient)

# ---------------- 8. 特质锚定与归性曲线 ----------------

check("回落曲线端点与参考点",
      sl.falloff_ratio(0.0) == 0.015
      and sl.falloff_ratio(3.0) == 0.06
      and close(sl.falloff_ratio(5.0), 0.09))
check("回落曲线越界夹取到 [0,5]",
      sl.falloff_ratio(-10.0) == sl.falloff_ratio(0.0)
      and sl.falloff_ratio(99.0) == sl.falloff_ratio(5.0))
vals = [sl.falloff_ratio(s) for s in _step_range(0.0, 5.0, 26)]
check("回落曲线严格单调增、有正下限",
      all(vals[i] < vals[i + 1] for i in range(len(vals) - 1))
      and vals[0] > 0.0)
residuals = []
for sigma in (0.0, 1.0, 2.0, 3.0, 4.0, 5.0):
    ratio = sl.falloff_ratio(sigma)
    residuals.append(abs(4.0 - 1.0) * (1.0 - ratio) ** 30)
check("固定闲置拍数下残留距离随 σ 严格递减",
      all(residuals[i] > residuals[i + 1]
          for i in range(len(residuals) - 1)))
anchor_a = sl.ShallowTraits(trait_anchor=0.0)
anchor_b = sl.ShallowTraits(trait_anchor=5.0)
effect = (0.4, -0.3, 0.2)
ra = sl.apply_shallow_damping(anchor_a, effect)
rb = sl.apply_shallow_damping(anchor_b, effect)
check("特质锚定不改变事件位移与阻尼幅度",
      ra == rb and ra.damping == rb.damping)

# ---------------- 9. 副通道：AP / 紧张 / 选项 ----------------

ap_ok = True
for n in _step_range(0.0, 1.0, 21):
    traits = sl.ShallowTraits(tolerance=n)
    factor = sl.action_point_cost_factor(traits)
    if not (0.75 - 1e-12 <= factor <= 1.25 + 1e-12):
        ap_ok = False
    if not close(factor, 1.25 - 0.5 * n):
        ap_ok = False
factors = [sl.action_point_cost_factor(sl.ShallowTraits(tolerance=n))
           for n in _step_range(0.0, 1.0, 21)]
if not all(factors[i] > factors[i + 1] for i in range(len(factors) - 1)):
    ap_ok = False
if (sl.action_point_cost_factor(sl.ShallowTraits(tolerance=1.0)) != 0.75
        or sl.action_point_cost_factor(sl.ShallowTraits(tolerance=0.0)) != 1.25):
    ap_ok = False
check("AP 消耗系数：中性 1、范围 [0.75,1.25]、随耐受单调降", ap_ok)
check("AP 有效消耗按四舍五入（0.5 向上）且 0 保持 0",
      sl.effective_action_point_cost(
          sl.ShallowTraits(tolerance=0.0), 0) == 0
      and sl.effective_action_point_cost(
          sl.ShallowTraits(tolerance=1.0), 1) == 1
      and sl.effective_action_point_cost(
          sl.ShallowTraits(tolerance=1.0), 3) == 2
      and sl.effective_action_point_cost(
          sl.ShallowTraits(tolerance=1.0), 10) == 8
      and sl.effective_action_point_cost(
          sl.ShallowTraits(tolerance=0.0), 2) == 3
      and sl.effective_action_point_cost(_neutral(), 7) == 7)
check("聊天身份基座：中性 0、极值 ±0.10、单调",
      sl.tension_identity_offset(_neutral()) == 0.0
      and close(sl.tension_identity_offset(
          sl.ShallowTraits(interpersonal_need=1.0)), 0.10)
      and close(sl.tension_identity_offset(
          sl.ShallowTraits(interpersonal_need=0.0)), -0.10))
base_kw = dict(world_stance=0.4, relationship_offset=0.0,
               event_pressure=0.2)
t_neutral = sl.tension_value(_neutral(), **base_kw)
t_high = sl.tension_value(
    sl.ShallowTraits(interpersonal_need=1.0), **base_kw)
t_low = sl.tension_value(
    sl.ShallowTraits(interpersonal_need=0.0), **base_kw)
check("聊天紧张度：中性逐位保持原式，高/+0.04、低/-0.04",
      close(t_neutral, 0.6 * 0.4 + 0.4 * 0.0 + 0.3 * 0.2)
      and close(t_high - t_neutral, 0.04)
      and close(t_low - t_neutral, -0.04))
check("聊天紧张度夹在 [0,1]",
      sl.tension_value(_neutral(), world_stance=9.0,
                       relationship_offset=9.0, event_pressure=9.0) == 1.0
      and sl.tension_value(_neutral(), world_stance=-9.0,
                           relationship_offset=-9.0,
                           event_pressure=-9.0) == 0.0)
opt_ok = True
for licensed in (False, True):
    for coord in (0.0, 1.4, 2.4, 2.5, 3.5, 4.5):
        for restraint in (0.0, 0.5, 1.0):
            traits = sl.ShallowTraits(public_restraint=restraint)
            for polarity in (-1, 0, 1):
                factor = sl.statement_option_factor(
                    traits, licensed=licensed,
                    exposure_coordinate=coord, polarity=polarity)
                if not licensed or am.axis_level(coord) < 3 or polarity == 0:
                    if factor != 1.0:
                        opt_ok = False
                else:
                    expected = 1.0 - 0.25 * (2 * restraint - 1) * polarity
                    if not close(factor, expected):
                        opt_ok = False
check("表态选项偏向：未许可或示人低档严格为 1，条件内 ±25%", opt_ok)
check("表态选项方向：高约束压外放、抬退避",
      close(sl.statement_option_factor(
          sl.ShallowTraits(public_restraint=1.0), licensed=True,
          exposure_coordinate=2.5, polarity=1), 0.75)
      and close(sl.statement_option_factor(
          sl.ShallowTraits(public_restraint=1.0), licensed=True,
          exposure_coordinate=2.5, polarity=-1), 1.25)
      and close(sl.statement_option_factor(
          sl.ShallowTraits(public_restraint=0.0), licensed=True,
          exposure_coordinate=2.5, polarity=1), 1.25))
try:
    sl.statement_option_factor(_neutral(), licensed=True,
                               exposure_coordinate=4.0, polarity=2)
    bad_polarity = False
except ValueError:
    bad_polarity = True
check("表态选项未知极性拒绝", bad_polarity)

# ---------------- 10. 日志可复算 ----------------

log_fields = resp.log_fields()
required = {
    "shallow_damping", "shallow_effect", "shallow_deflection_deg",
    "shallow_deflection_raw_deg", "shallow_cap_applied",
    "shallow_cap_weight", "shallow_axes"}
check("浅层日志含阻尼系数、最终向量、偏转与逐轴贡献",
      required <= set(log_fields)
      and log_fields["shallow_effect"] == resp.effect
      and log_fields["shallow_damping"] == tuple(
          item.coefficient for item in resp.damping))
event_fields = sl.resolve_event(
    sl.EventInput(type="intimacy.advance", step_size=0.6,
                  source="report", rule="report.quip")).log_fields()
check("事件日志含类型、重复倍率、类型方向与有效步长",
      {"event_type", "repeat_count", "repeat_ratio",
       "base_effect", "effective_step", "category"} <= set(event_fields)
      and event_fields["event_type"] == "intimacy.advance"
      and event_fields["effective_step"] == 0.6)

# ---------------- 11. 角色卡读取与事件编排 ----------------

card = Personality(
    name="卡", init_intrusion=1.0, depth_intrusion=0.0,
    init_destruction=1.0, depth_destruction=0.0, sensitivity=0.0,
    skip_base_prob=4.5, interpersonal_need=0.8, tolerance=0.2,
    public_restraint=1.0)
card_traits = sl.traits_from_personality(card)
check("角色卡 → 浅层快照：前三格读同名字段、锚定读 skip_base_prob",
      (card_traits.interpersonal_need, card_traits.tolerance,
       card_traits.public_restraint, card_traits.trait_anchor)
      == (0.8, 0.2, 1.0, 4.5), card_traits)
check("无性格返回中性快照",
      sl.traits_from_personality(None) == sl.ShallowTraits.neutral())
legacy_obj = types.SimpleNamespace(skip_base_prob=2.0)
legacy_traits = sl.traits_from_personality(legacy_obj)
check("旧对象缺前三格按中性 0.5 补齐、仍读 σ",
      (legacy_traits.interpersonal_need, legacy_traits.tolerance,
       legacy_traits.public_restraint, legacy_traits.trait_anchor)
      == (0.5, 0.5, 0.5, 2.0))
bad_obj = types.SimpleNamespace(
    skip_base_prob=float("nan"), interpersonal_need=-3.0,
    tolerance=9.0, public_restraint="坏值")
bad_traits = sl.traits_from_personality(bad_obj)
check("非法/越界角色卡值夹取或回落中性",
      (bad_traits.interpersonal_need, bad_traits.tolerance,
       bad_traits.public_restraint, bad_traits.trait_anchor)
      == (0.0, 1.0, 0.5, 3.0), bad_traits)

ev_state = am.AxisState((2.5, 2.5, 2.5))
ev_params = am.AxisParams(
    baseline=(2.5, 2.5, 2.5), inbound_feedback_gain=-2.0,
    outbound_feedback_gain=1.5)
event_cases = (
    sl.EventInput("contact.advance", step_size=0.5, source="report",
                  rule="report.event"),
    sl.EventInput("intimacy.advance", step_size=0.4, source="chat"),
    sl.EventInput("regard.press", step_size=0.6, source="dungeon",
                  mode=am.MODE_EXCLUSIVE, allowed_axes=(False, False, True)),
)
identity_ok = True
for ev in event_cases:
    res = sl.apply_shallow_event(
        ev_state, ev_params, _neutral(), ev, action_points=80.0)
    direct = am.event_step(
        ev_state, ev_params, res.resolved.base_effect,
        res.resolved.effective_step, 80.0, res.resolved.mode,
        res.resolved.allowed_axes)
    if not (res.state == direct.state
            and res.kernel.log.applied_effect
            == direct.log.applied_effect
            and res.response.deflection_deg == 0.0):
        identity_ok = False
check("中性快照下编排与 event_step 逐位等价（含 exclusive）",
      identity_ok)
damped = sl.apply_shallow_event(
    ev_state, ev_params,
    sl.ShallowTraits(tolerance=0.0, public_restraint=0.0,
                     interpersonal_need=0.5),
    sl.EventInput("intimacy.advance", step_size=0.6, source="report"),
    action_points=80.0)
neutral_same = sl.apply_shallow_event(
    ev_state, ev_params, _neutral(),
    sl.EventInput("intimacy.advance", step_size=0.6, source="report"),
    action_points=80.0)
check("非中性：接触轴被阻尼 / 示人轴不放大，偏转 ≤ 上限",
      close(damped.response.damping[0].coefficient, 0.70)
      and close(damped.response.damping[1].coefficient, 1.0)
      and damped.response.capped_deflection_deg
      <= sl.DEFLECTION_CAP_DEG + 1e-9
      and damped.state.coordinates[0] < neutral_same.state.coordinates[0]
      and close(damped.state.coordinates[1],
                neutral_same.state.coordinates[1]))
slog = damped.log_fields()
check("合成日志可复算：类型/方向/阻尼/坐标/有效步长",
      {"event_type", "category", "repeat_count", "repeat_ratio",
       "effective_step", "source", "base_effect",
       "kernel_applied_effect", "applied_effect", "shallow_damping",
       "shallow_effect", "shallow_deflection_deg",
       "coordinates_before", "coordinates_after", "rule"} <= set(slog)
      and "destruction_before" not in slog
      and "destruction_after" not in slog
      and slog["event_type"] == "intimacy.advance"
      and slog["kernel_applied_effect"] == damped.direction.applied_effect
      and slog["applied_effect"] == damped.response.effect
      and slog["shallow_effect"] == damped.response.effect
      and slog["coordinates_after"] == damped.state.coordinates)

# ---------------- 汇总 ----------------

print(f"\n浅层纯函数层自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "；".join(failures))
    sys.exit(1)
