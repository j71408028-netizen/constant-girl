# -*- coding: utf-8 -*-
"""三轴状态模型（core/axis_model.py）自检：机制不变量与验证结论回归。

用法：``python tests/check_axis_model.py``
只跑纯数值，不建窗口、不联网、不碰 data/。
"""

import itertools
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402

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


def _vec_close(a, b, tol=1e-9):
    return all(close(x, y, tol) for x, y in zip(a, b))


def _angle_deg(a, b):
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na < 1e-12 or nb < 1e-12:
        return 0.0
    cosv = max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b)) / (na * nb)))
    return math.degrees(math.acos(cosv))


def _plain_rhc():
    """无场基准夹具：旧旋转旋钮、无螺旋场，供内核不变量断言隔离方向改写。

    内核默认已是 RHC 采纳配置（带场），方向会随坐标被螺旋场改写；第 1–10 节
    验证的是内核的数学不变量（保 L2、守 L1、贴边、拆分一致等），须在无场条件下测。
    """
    return am.RhcParams(release=am.ROTATION_GAIN,
                        cap_deg=math.degrees(am.MAX_ROTATION_ANGLE),
                        alpha_t=0.0, alpha_a=0.0, blend=0.0)


def _release_only_rhc(**kw):
    """采纳旋转旋钮但无螺旋场：隔离「场注入」单项作用时的对照夹具。"""
    base = dict(release=7.5, cap_deg=110.0, alpha_t=0.0, blend=0.0)
    base.update(kw)
    return am.RhcParams(**base)


def _params(**kw):
    base = dict(
        baseline=(2.5, 2.5, 2.5),
        inbound_feedback_gain=0.0,
        outbound_feedback_gain=0.0,
        action_point_strength=0.0,
        rhc=_plain_rhc(),
    )
    base.update(kw)
    return am.AxisParams(**base)


# ---------------- 1. 初始状态与未定基线 ----------------

init = am.initial_state(am.AxisParams())
check("全未定轴出生在中性坐标 2.5",
      init.coordinates == (2.5, 2.5, 2.5), init.coordinates)
part = am.initial_state(am.AxisParams(baseline=(1.0, None, 4.0)))
check("未定轴取 2.5、已定轴取基线",
      part.coordinates == (1.0, 2.5, 4.0), part.coordinates)
lowest = am.initial_state(am.AxisParams(baseline=(0.0, None, 4.5)))
check("基线 0 是合法活动下界而非未定",
      lowest.coordinates == (0.0, 2.5, 4.5), lowest.coordinates)
check("状态空间下界为 0、观测下界为 0.5",
      am.MIN_COORDINATE == 0.0 and am.OBSERVATION_MIN_COORDINATE == 0.5,
      (am.MIN_COORDINATE, am.OBSERVATION_MIN_COORDINATE))
check("观测分档仍从 0.5 起算",
      (am.axis_level(0.0), am.axis_level(0.5), am.axis_level(1.5),
       am.axis_level(4.5)) == (1, 1, 2, 4),
      tuple(am.axis_level(v) for v in (0.0, 0.5, 1.5, 4.5)))

# ---------------- 2. AP 反馈权重门控 ----------------

check("派生破坏函数已退役",
      not hasattr(am, "derived_destruction"))
check("AP=50 中性权重 .5/.5",
      am.gate_weights(50.0) == (0.5, 0.5), am.gate_weights(50.0))
check("AP=0 入射 0.25/出射 0.75",
      close(am.gate_weights(0.0)[0], 0.25)
      and close(am.gate_weights(0.0)[1], 0.75), am.gate_weights(0.0))
check("AP=100 入射 0.75/出射 0.25",
      close(am.gate_weights(100.0)[0], 0.75)
      and close(am.gate_weights(100.0)[1], 0.25), am.gate_weights(100.0))
check("AP 门控权重和为 1 且区间 [0.25,0.75]",
      all(close(sum(am.gate_weights(ap)), 1.0)
          and all(0.25 <= w <= 0.75 for w in am.gate_weights(ap))
          for ap in (-100.0, 0.0, 25.0, 50.0, 75.0, 100.0, 200.0)))
check("低 AP 削弱入射、增强出射（权重随 AP 单调）",
      am.gate_weights(20.0)[0] < am.gate_weights(50.0)[0]
      and am.gate_weights(20.0)[1] > am.gate_weights(50.0)[1])

# ---------------- 3. 有界、确定、日志可复算 ----------------

bounded = True
deterministic = True
gate_recomputable = True
for (inbound, outbound, ap_strength, step_size, mode) in itertools.product(
        (-3.0, 2.0), (-3.0, 2.0), (0.0, 0.6), (0.05, 1.05),
        ("natural", "exclusive")):
    params = _params(
        inbound_feedback_gain=inbound,
        outbound_feedback_gain=outbound,
        action_point_strength=ap_strength)
    state = am.AxisState((2.5, 2.5, 2.5))
    for effect in ((1, 0, 0), (0.4, -0.3, 0.3), (0, 0, 0),
                   (0.6, 0.6, 0.6)):
        r1 = am.event_step(state, params, effect, step_size, 80.0, mode)
        r2 = am.event_step(state, params, effect, step_size, 80.0, mode)
        if r1 != r2:
            deterministic = False
        if not all(am.MIN_COORDINATE - 1e-12 <= v
                   <= am.MAX_COORDINATE + 1e-12
                   for v in r1.state.coordinates):
            bounded = False
        expected_in, expected_out = am.gate_weights(80.0)
        if not (close(r1.log.inbound_weight, expected_in)
                and close(r1.log.outbound_weight, expected_out)):
            gate_recomputable = False
check("事件步进结果有界（坐标）", bounded)
check("同输入重放完全一致（无 RNG）", deterministic)
check("门控权重可由 AP 复算且不受 action_point_strength 影响",
      gate_recomputable)

# ---------------- 4. AP 门控驱动方向，第三驱动强度退役 ----------------

# action_point_strength 是旧档兼容字段，内核不再读取：取值不同结果逐位一致。
for ap in (50.0, 80.0, 20.0):
    res_on = am.event_step(
        am.AxisState((2.5, 2.5, 2.5)),
        _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
                action_point_strength=0.6),
        (1.0, 0.0, 0.0), 0.55, ap)
    res_off = am.event_step(
        am.AxisState((2.5, 2.5, 2.5)),
        _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
                action_point_strength=0.0),
        (1.0, 0.0, 0.0), 0.55, ap)
    check(f"AP={ap:g} 时 action_point_strength 退役不再影响结果",
          res_on == res_off)

# AP 只通过门控权重影响方向：同一多维事件在低/中/高 AP 下权重驱动不同。
# 纯接触轴没有入射激活，需带俯视分量才能同时激活入射/出射两路。
probe_effect = (1.0, 0.0, 1.0)
ap_low = am.event_step(
    am.AxisState((2.5, 2.5, 2.5)),
    _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0),
    probe_effect, 0.55, 0.0, "natural")
ap_mid = am.event_step(
    am.AxisState((2.5, 2.5, 2.5)),
    _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0),
    probe_effect, 0.55, 50.0, "natural")
ap_high = am.event_step(
    am.AxisState((2.5, 2.5, 2.5)),
    _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0),
    probe_effect, 0.55, 100.0, "natural")
check("AP 门控确实改变入射/出射权重驱动",
      ap_low.log.inbound_weight != ap_mid.log.inbound_weight
      and ap_mid.log.inbound_weight != ap_high.log.inbound_weight)
check("门控日志第三分量与第三驱动字段已移除",
      all(not hasattr(ap_mid.log, f) for f in (
          "action_point_drive", "action_point_activation",
          "destruction_before", "destruction_after")))

# ---------------- 5. natural / exclusive ----------------

# 第三驱动退役后，纯单轴事件不再自带偏转；用接触+俯视双轴事件同时激活
# 入射（俯视）与出射（接触/俯视）两路，验证差模旋转与 exclusive 锁轴。
nat_params = _params(
    inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0)
nat = am.AxisState((2.5, 2.5, 2.5))
exc = am.AxisState((2.5, 2.5, 2.5))
for _ in range(20):
    nat = am.event_step(nat, nat_params, (1.0, 0.0, 1.0), 0.55, 80.0,
                        "natural").state
    exc = am.event_step(exc, nat_params, (1.0, 0.0, 1.0), 0.55, 80.0,
                        "exclusive", (True, False, True)).state
check("natural 双轴事件由差模带出未指定轴变化",
      abs(nat.coordinates[1] - 2.5) > 0.05, nat.coordinates)
check("exclusive 严格锁定未指定轴",
      close(exc.coordinates[1], 2.5, 1e-12), exc.coordinates)
flip = am.AxisState((2.5, 2.5, 2.5))
for _ in range(20):
    flip = am.event_step(
        flip, _params(inbound_feedback_gain=-2.0,
                      outbound_feedback_gain=-2.0),
        (1.0, 0.0, 1.0), 0.55, 80.0, "natural").state
flip_single = am.event_step(
    am.AxisState((2.5, 2.5, 2.5)),
    _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=-2.0),
    (1.0, 0.0, 1.0), 0.55, 80.0, "natural")
nat_single = am.event_step(
    am.AxisState((2.5, 2.5, 2.5)), nat_params,
    (1.0, 0.0, 1.0), 0.55, 80.0, "natural")
check("出射增益符号决定自然偏转方向（变号则方向不同）",
      flip_single.log.applied_effect != nat_single.log.applied_effect
      and flip_single.log.rotation_angle > 0.0,
      (nat_single.log.applied_effect, flip_single.log.applied_effect))

# ---------------- 6. 严格旋转几何 ----------------

rot_params = _params(
    inbound_feedback_gain=2.0, outbound_feedback_gain=2.0,
    action_point_strength=0.5)
rot = am.event_step(am.AxisState((2.5, 2.5, 2.5)), rot_params,
                    (0.5, 0.5, 0.0), 0.55, 80.0, "exclusive",
                    (True, True, False))
vector = (0.5, 0.5, 0.0)
applied = rot.log.applied_effect
n2_before = math.sqrt(sum(a * a for a in vector))
n2_after = math.sqrt(sum(a * a for a in applied))
l1_before = sum(abs(a) for a in vector)
l1_after = sum(abs(a) for a in applied)
check("严格旋转保 L2 范数", close(n2_after, n2_before, 1e-12),
      (n2_after, n2_before))
check("严格旋转不超 L1 预算", l1_after <= l1_before + 1e-12,
      (l1_after, l1_before))
check("严格旋转在 exclusive 子空间内", close(applied[2], 0.0, 1e-12),
      applied[2])
check("旋转角等于方向夹角且不为零",
      rot.log.rotation_angle > 0.0
      and close(_angle_deg(vector, applied),
                math.degrees(rot.log.rotation_angle), 1e-7),
      (rot.log.rotation_angle, _angle_deg(vector, applied)))
check("正交分量与方向向量垂直",
      abs(sum(rot.log.orthogonal_component[i] * vector[i]
              for i in range(3))) < 1e-12,
      rot.log.orthogonal_component)
max_angle = am.event_step(
    am.AxisState((2.5, 2.5, 2.5)),
    _params(inbound_feedback_gain=-3.0, outbound_feedback_gain=3.0,
            action_point_strength=1.0),
    (1.0, 1.0, 1.0), 0.55, 80.0, "natural").log.rotation_angle
check("单步旋转角不超过上限",
      max_angle <= am.MAX_ROTATION_ANGLE + 1e-12, max_angle)

# ---------------- 7. 拆分不变性 ----------------

dir_wide = am.event_step(am.AxisState((2.5, 2.5, 2.5)), rot_params,
                         (1.0, 0.0, 0.0), 0.4, 80.0, "natural")
dir_split = am.event_step(am.AxisState((2.5, 2.5, 2.5)), rot_params,
                          (1.0, 0.0, 0.0), 0.1, 80.0, "natural")
check("方向旋转角与作用方向量与步长无关",
      dir_wide.log.rotation_angle == dir_split.log.rotation_angle
      and dir_wide.log.applied_effect == dir_split.log.applied_effect)
neutral = _params()
ends = []
for n in (1, 2, 4):
    st = am.AxisState((2.5, 2.5, 2.5))
    for _ in range(n):
        st = am.event_step(st, neutral, (1.0, 0.0, 0.0),
                           0.4 / n, 50.0).state
    ends.append(st.coordinates)
check("无反馈时段落拆分位移完全一致",
      _vec_close(ends[0], ends[1], 1e-12)
      and _vec_close(ends[0], ends[2], 1e-12), ends)

# ---------------- 8. 位移上限、贴边余量 ----------------

cap_state = am.AxisState((2.5, 2.5, 2.5))
cap_res = am.event_step(
    cap_state,
    _params(inbound_feedback_gain=-3.0),
    (1.0, 0.0, 0.0), 1.05, 50.0)
check("单轴单步位移受上限 0.5 限制",
      close(cap_res.state.coordinates[0] - 2.5, 0.5, 1e-12),
      cap_res.state.coordinates[0] - 2.5)
edge_state = am.AxisState((4.3, 2.5, 2.5))
edge_res = am.event_step(
    edge_state, _params(), (1.0, 0.0, 0.0), 1.0, 50.0)
check("贴近上限时按余量线性减速",
      close(edge_res.state.coordinates[0] - 4.3, 0.2, 1e-12),
      edge_res.state.coordinates[0] - 4.3)
lower_state = am.AxisState((0.2, 2.5, 2.5))
lower_res = am.event_step(
    lower_state, _params(), (-1.0, 0.0, 0.0), 0.2, 50.0)
check("贴近下界时按余量线性减速",
      close(lower_res.state.coordinates[0], 0.12, 1e-12),
      lower_res.state.coordinates[0])
lower_up = am.event_step(
    am.AxisState((0.8, 2.5, 2.5)), _params(), (1.0, 0.0, 0.0),
    0.2, 50.0)
check("离开下界方向的位移不额外减速",
      close(lower_up.state.coordinates[0], 1.0, 1e-12),
      lower_up.state.coordinates[0])
bottom = am.event_step(
    am.AxisState((0.3, 2.5, 2.5)), _params(), (-1.0, 0.0, 0.0),
    1.0, 50.0)
check("下界 0 可达并被夹取",
      close(bottom.state.coordinates[0], 0.0, 1e-12),
      bottom.state.coordinates[0])

# ---------------- 9. 闲置回落（AP 不参与） ----------------

idle_params = am.AxisParams(baseline=(1.0, None, 4.0))
idle_state = am.AxisState((3.5, 1.2, 2.0))
tick = am.idle_tick(idle_state, idle_params)
falloff = am.idle_falloff_ratio()
check("闲置回落比例缺省取中性参考常数",
      close(falloff, am.IDLE_FALLOFF_RATIO, 1e-12), falloff)
check("闲置按回落比例向已定基线回落",
      close(tick.state.coordinates[0],
            3.5 + (1.0 - 3.5) * falloff, 1e-12)
      and close(tick.state.coordinates[2],
                2.0 + (4.0 - 2.0) * falloff, 1e-12),
      tick.state.coordinates)
check("未定轴闲置不动", tick.state.coordinates[1] == 1.2,
      tick.state.coordinates[1])
slow_tick = am.idle_tick(idle_state, idle_params, falloff_ratio=0.015)
fast_tick = am.idle_tick(idle_state, idle_params, falloff_ratio=0.09)
check("回落比例可由调用方传入且单调生效",
      close(slow_tick.log.falloff_ratio, 0.015)
      and close(fast_tick.log.falloff_ratio, 0.09)
      and close(slow_tick.state.coordinates[0],
                3.5 + (1.0 - 3.5) * 0.015, 1e-12)
      and close(fast_tick.state.coordinates[0],
                3.5 + (1.0 - 3.5) * 0.09, 1e-12))
bad_falloff = 0
for bad_ratio in (-0.1, 1.1, float("nan")):
    try:
        am.idle_tick(idle_state, idle_params, falloff_ratio=bad_ratio)
    except ValueError:
        bad_falloff += 1
check("回落比例越界拒绝", bad_falloff == 3, bad_falloff)
settled_fast = am.settle_idle(
    idle_state, idle_params, 2, 50.0, falloff_ratio=0.09)
check("settle_idle 透传回落比例",
      len(settled_fast.ticks) == 2
      and all(close(t.falloff_ratio, 0.09) for t in settled_fast.ticks)
      and close(settled_fast.state.coordinates[0],
                1.0 + (3.5 - 1.0) * (1.0 - 0.09) ** 2, 1e-12)
      and close(settled_fast.state.coordinates[2],
                4.0 + (2.0 - 4.0) * (1.0 - 0.09) ** 2, 1e-12))
settle_hi = am.settle_idle(
    idle_state, idle_params, 2, action_points=50.0)
settle_lo = am.settle_idle(
    idle_state, idle_params, 2, action_points=20.0)
check("AP 高低不改变回落拍数与结果",
      settle_hi == settle_lo and len(settle_hi.ticks) == 2)
check("闲置拍无 extra 字段与额外回落",
      all(not hasattr(t, "extra") for t in settle_hi.ticks)
      and all(t.rule == "idle_tick" for t in settle_hi.ticks))
zero_min = am.settle_idle(
    idle_state, idle_params, 0, action_points=20.0)
check("0 分钟无回落拍", len(zero_min.ticks) == 0)
static_params = am.AxisParams(baseline=(None, None, None))
static_settle = am.settle_idle(
    am.AxisState((3.0, 3.0, 3.0)), static_params, 5, 50.0)
check("全未定轴闲置不动",
      static_settle.state == am.AxisState((3.0, 3.0, 3.0)),
      static_settle.state)

# ---------------- 10. 参数校验 ----------------

bad = 0
try:
    am.event_step(am.AxisState(), _params(), (1.0, 0.0), 0.5)
except ValueError:
    bad += 1
try:
    am.event_step(am.AxisState(), _params(), (1.0, 0.0, 0.0), 0.5,
                  mode="random")
except ValueError:
    bad += 1
try:
    am.event_step(am.AxisState(), _params(), (1.0, 0.0, 0.0), 0.5,
                  mode="exclusive", allowed_axes=(True, False))
except ValueError:
    bad += 1
check("非法向量长度/模式/允许轴掩码均报错", bad == 3, bad)

# ---------------- 11. RHC：旋转释放 + 切向螺旋场 ----------------

def _rhc_params(**kw):
    """基于内核采纳配置构造 RHC 参数（无 enabled 开关）。"""
    return _params(rhc=am.RhcParams(**kw))

# 内核默认即采纳配置：RHC 是唯一方向解析，无关闭开关
default_rhc = am.RhcParams()
st = am.AxisState((2.2, 3.1, 1.4))
check("RhcParams 默认即采纳配置",
      close(default_rhc.release, 7.5) and close(default_rhc.cap_deg, 110.0)
      and close(default_rhc.alpha_t, 1.0) and close(default_rhc.blend, 0.6)
      and not hasattr(default_rhc, "enabled"),
      default_rhc)
check("内核默认(AxisParams)走 RHC：离基线处与无场夹具方向不同",
      am.event_step(am.AxisState((3.6, 2.4, 1.1)), am.AxisParams(),
                    (0.5, 0.4, 0.3), 0.4).log.applied_effect
      != am.event_step(am.AxisState((3.6, 2.4, 1.1)),
                       am.AxisParams(rhc=_plain_rhc()),
                       (0.5, 0.4, 0.3), 0.4).log.applied_effect)

# 旋转释放：非零反馈增益产生力矩，同输入下采纳配置旋转角严格大于无场基准
torque_p = _params(inbound_feedback_gain=1.0)
torque_effect = (0.5, 0.4, 0.3)
plain = am.event_step(st, torque_p, torque_effect, 0.4)
released = am.event_step(st, _params(
    inbound_feedback_gain=1.0,
    rhc=_release_only_rhc()),
    torque_effect, 0.4)
check("旋转释放放大正交旋转角",
      released.log.rotation_angle > plain.log.rotation_angle + 1e-6,
      (plain.log.rotation_angle, released.log.rotation_angle))
# cap 封顶：release 极大时旋转角不超 cap
capped = am.event_step(st, _params(
    inbound_feedback_gain=1.0,
    rhc=_release_only_rhc(release=1e6)),
    torque_effect, 0.4)
check("旋转角被 cap_deg 封顶",
      capped.log.rotation_angle <= math.radians(110.0) + 1e-9,
      capped.log.rotation_angle)

# abs_torque：负向事件在无场基准下不旋转、启用 abs 后参与旋转
neg_effect = (-0.5, -0.4, -0.3)
no_abs = am.event_step(st, _params(
    inbound_feedback_gain=1.0,
    rhc=_release_only_rhc()),
    neg_effect, 0.4)
with_abs = am.event_step(st, _params(
    inbound_feedback_gain=1.0,
    rhc=_release_only_rhc(abs_torque=True)), neg_effect, 0.4)
check("abs_torque 让负向事件参与旋转",
      with_abs.log.rotation_angle > no_abs.log.rotation_angle + 1e-6,
      (no_abs.log.rotation_angle, with_abs.log.rotation_angle))

# 切向场：注入后 applied_effect 偏离纯旋转方向，且仍守 L1 / 边界 / 独占轴
field_p = _params(rhc=am.RhcParams(alpha_t=1.0, alpha_a=0.15, blend=0.6))
field_st = am.AxisState((3.6, 2.4, 1.1))
field_res = am.event_step(field_st, field_p, torque_effect, 0.4)
check("切向场改变作用方向",
      _angle_deg(field_res.log.applied_effect,
                 am.event_step(field_st, _params(rhc=_release_only_rhc()),
                               torque_effect, 0.4).log.applied_effect) > 1.0)
check("RHC 守 L1 预算",
      sum(abs(a) for a in field_res.log.applied_effect)
      <= field_res.log.effect_l1_norm + 1e-9)
check("RHC 坐标不越界",
      all(am.MIN_COORDINATE - 1e-9 <= a <= am.MAX_COORDINATE + 1e-9
          for a in field_res.state.coordinates), field_res.state.coordinates)

# 独占轴：允许轴外的 applied_effect 分量为零
excl = am.event_step(field_st, field_p, torque_effect, 0.4,
                     mode="exclusive", allowed_axes=(True, False, True))
check("RHC exclusive 下允许轴外分量为零",
      abs(excl.log.applied_effect[1]) < 1e-12, excl.log.applied_effect)

# role 手性：反馈不对称符号为负时 chir=role 与 fixed 产生不同方向
role_p = _params(inbound_feedback_gain=1.0, outbound_feedback_gain=-2.0,
                 rhc=am.RhcParams(alpha_t=1.0, blend=0.6, chir="role"))
fixed_p = _params(inbound_feedback_gain=1.0, outbound_feedback_gain=-2.0,
                  rhc=am.RhcParams(alpha_t=1.0, blend=0.6, chir="fixed"))
check("chir=role 与 fixed 方向不同",
      _angle_deg(am.event_step(field_st, role_p, torque_effect, 0.4
                 ).log.applied_effect,
                 am.event_step(field_st, fixed_p, torque_effect, 0.4
                 ).log.applied_effect) > 1e-3)

# 确定性：同输入重复调用逐位一致
again = am.event_step(field_st, field_p, torque_effect, 0.4)
check("RHC 确定性（同输入逐位一致）", again == field_res)

# ---------------- 12. RHC 场注入：基线淡出与方向保真 ----------------

protect_p = _rhc_params(alpha_t=1.0, blend=0.6)
no_field_p = _params(rhc=_release_only_rhc())
base_coords = (2.0, 1.6, 2.2)

# 基线处投影半径为零：场强淡出，结果与 blend=0（纯反馈旋转）一致
same_at_base = True
for eff in ((0.0, 0.0, 1.0), (-1.0, 0.0, 0.0), (1.0, 0.0, 0.5)):
    for feedback in ((0.0, 0.0), (1.5, -1.0)):
        p_field = _params(baseline=base_coords,
                          inbound_feedback_gain=feedback[0],
                          outbound_feedback_gain=feedback[1],
                          rhc=am.RhcParams(alpha_t=1.0, blend=0.6))
        p_none = _params(baseline=base_coords,
                         inbound_feedback_gain=feedback[0],
                         outbound_feedback_gain=feedback[1],
                         rhc=_release_only_rhc())
        if am.event_step(am.AxisState(base_coords), p_field, eff, 0.4) \
                != am.event_step(am.AxisState(base_coords), p_none, eff, 0.4):
            same_at_base = False
check("RHC 基线处场强淡出为零（等价无场旋转）", same_at_base)

# 同侧/异侧/对角轴附近：单轴与双轴事件各轴不变号，偏角不超场限幅
sign_bad = []
angle_over = 0.0
probe_coords = [
    base_coords, (3.2, 1.2, 2.8), (1.2, 2.4, 1.4),
    (4.0, 4.0, 4.0), (0.8, 3.0, 1.5),
]
probe_effects = [
    (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
    (0.0, 1.0, 0.0), (0.0, -1.0, 0.0),
    (0.0, 0.0, 1.0), (0.0, 0.0, -1.0),
    (0.5, 0.5, 0.0), (1.0, 0.0, 0.5),
]
for coords in probe_coords:
    for eff in probe_effects:
        for mode in ("natural", "exclusive"):
            res = am.event_step(
                am.AxisState(coords), protect_p, eff, 0.4, 50.0, mode)
            applied = res.log.applied_effect
            source = res.log.normalized_effect
            for i in range(am.AXIS_COUNT):
                if abs(source[i]) > 1e-12 \
                        and applied[i] * source[i] < -1e-12:
                    sign_bad.append((coords, eff, mode, i, applied))
            if mode == "natural":
                angle = _angle_deg(applied, source)
                if angle > angle_over:
                    angle_over = angle
check("RHC 场混合后非零轴分量不翻号",
      not sign_bad, str(sign_bad[:2]))
check("RHC 场偏转角不超过限幅",
      angle_over <= math.degrees(am.RHC_FIELD_MAX_ANGLE) + 1e-6,
      angle_over)

# exclusive 单轴事件：严格只动该轴，且保持原符号与幅度
excl_single = []
for coords in probe_coords:
    for axis_index, sign in ((0, 1.0), (0, -1.0), (2, 1.0), (2, -1.0)):
        eff = tuple(sign if i == axis_index else 0.0
                    for i in range(am.AXIS_COUNT))
        res = am.event_step(
            am.AxisState(coords), protect_p, eff, 0.4, 50.0, "exclusive")
        if not _vec_close(res.log.applied_effect, eff, 1e-9):
            excl_single.append((coords, eff, res.log.applied_effect))
check("RHC exclusive 单轴事件保持方向与符号",
      not excl_single, str(excl_single[:2]))

# 反馈通道与场通道分离：有反馈旋转时，场只在旋转后方向上偏转，不再翻号
feedback_field_p = _params(
    baseline=base_coords, inbound_feedback_gain=1.5,
    outbound_feedback_gain=-1.0,
    rhc=am.RhcParams(alpha_t=1.0, blend=0.6))
feedback_ref_p = _params(
    baseline=base_coords, inbound_feedback_gain=1.5,
    outbound_feedback_gain=-1.0,
    rhc=_release_only_rhc())
feedback_bad = []
feedback_angle = 0.0
for coords in probe_coords:
    for eff in ((0.0, 0.0, 1.0), (-1.0, 0.0, 0.0), (0.5, 0.4, 0.3)):
        ref = am.event_step(
            am.AxisState(coords), feedback_ref_p, eff, 0.4
        ).log.applied_effect
        out = am.event_step(
            am.AxisState(coords), feedback_field_p, eff, 0.4
        ).log.applied_effect
        for i in range(am.AXIS_COUNT):
            if abs(ref[i]) > 1e-12 and out[i] * ref[i] < -1e-12:
                feedback_bad.append((coords, eff, i, ref, out))
        feedback_angle = max(feedback_angle, _angle_deg(out, ref))
check("RHC 有反馈旋转时场不再翻号",
      not feedback_bad, str(feedback_bad[:2]))
check("RHC 有反馈旋转时场偏角仍受限幅",
      feedback_angle <= math.degrees(am.RHC_FIELD_MAX_ANGLE) + 1e-6,
      feedback_angle)

# 切向场在离轴足够远处仍然生效（保留环流机制本身）
field_active = any(
    _angle_deg(am.event_step(
        am.AxisState(coords), protect_p, eff, 0.4).log.applied_effect,
        am.event_step(
            am.AxisState(coords), no_field_p, eff, 0.4
        ).log.applied_effect) > 1.0
    for coords in ((3.2, 1.2, 2.8), (1.2, 2.4, 1.4))
    for eff in ((0.0, 0.0, 1.0), (-1.0, 0.0, 0.0)))
check("RHC 离基线远处切向场仍改变方向", field_active)

# 场诊断日志：场方向（单位）/权重/偏角随注入与淡出对应
far_log = am.event_step(
    am.AxisState((3.2, 1.2, 2.8)), protect_p, (0.0, 0.0, 1.0), 0.4).log
far_norm = math.sqrt(sum(a * a for a in far_log.field_vector))
check("RHC 日志记录场方向（单位）、权重与限幅内偏角",
      close(far_norm, 1.0, 1e-9)
      and 0.0 < far_log.field_weight <= 0.6 + 1e-12
      and 0.0 < far_log.field_angle <= am.RHC_FIELD_MAX_ANGLE + 1e-12,
      (far_log.field_vector, far_log.field_weight, far_log.field_angle))
base_log = am.event_step(
    am.AxisState(base_coords),
    _params(baseline=base_coords,
            rhc=am.RhcParams(alpha_t=1.0, blend=0.6)),
    (0.0, 0.0, 1.0), 0.4).log
check("RHC 基线淡出处日志无场权重与偏角",
      base_log.field_weight == 0.0 and base_log.field_angle == 0.0
      and base_log.field_vector == (0.0, 0.0, 0.0),
      (base_log.field_vector, base_log.field_weight, base_log.field_angle))
off_log = am.event_step(
    am.AxisState((3.2, 1.2, 2.8)), _params(rhc=_release_only_rhc()),
    (0.0, 0.0, 1.0), 0.4).log
check("RHC 无场夹具时日志场诊断为零",
      off_log.field_weight == 0.0 and off_log.field_angle == 0.0
      and off_log.field_vector == (0.0, 0.0, 0.0),
      (off_log.field_weight, off_log.field_angle))

# exclusive 单轴硬断言：全轴、全符号、全位置、含反馈旋转，输出严格等于输入
exclusive_bad = []
exclusive_positions = probe_coords + [(0.2, 2.5, 2.5), (2.5, 2.5, 4.4)]
for coords in exclusive_positions:
    for axis_index in range(am.AXIS_COUNT):
        for sign in (1.0, -1.0):
            eff = tuple(sign if i == axis_index else 0.0
                        for i in range(am.AXIS_COUNT))
            for param_set in (protect_p, feedback_field_p):
                applied = am.event_step(
                    am.AxisState(coords), param_set, eff, 0.4, 50.0,
                    "exclusive").log.applied_effect
                if not _vec_close(applied, eff, 1e-12):
                    exclusive_bad.append(
                        (coords, axis_index, sign, applied))
check("exclusive 单轴指令符号与输入严格一致（全轴/位置/含反馈）",
      not exclusive_bad, str(exclusive_bad[:2]))

print(f"\n通过 {total - len(failures)}/{total}")
if failures:
    print("失败: " + ", ".join(failures))
    sys.exit(1)
