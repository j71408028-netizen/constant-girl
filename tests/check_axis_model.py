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


def _params(**kw):
    base = dict(
        baseline=(2.5, 2.5, 2.5),
        inbound_feedback_gain=0.0,
        outbound_feedback_gain=0.0,
        action_point_strength=0.0,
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

# ---------------- 2. 派生破坏 ----------------

check("派生破坏 (1,1)->1.0",
      close(am.derived_destruction(1, 2.5, 1, 0.0), 1.0))
check("派生破坏 (4,4)->4.5 封顶",
      close(am.derived_destruction(4, 2.5, 4, 0.0), 4.5))
check("派生破坏 (4,1)->2.65",
      close(am.derived_destruction(4, 2.5, 1, 0.0), 2.65))
check("派生破坏 (3,2)->2.70",
      close(am.derived_destruction(3, 2.5, 2, 0.0), 2.70))
check("派生破坏与示人无关",
      close(am.derived_destruction(3, 1.0, 2, 0.5),
            am.derived_destruction(3, 4.5, 2, 0.5)))
check("出射反馈增益放大超出 1 的部分",
      close(am.derived_destruction(3, 2.5, 2, 2.0),
            1.0 + 1.7 * 1.3))
check("出射反馈增益负向放大有 0.55 下限",
      close(am.derived_destruction(3, 2.5, 2, -5.0),
            1.0 + 1.7 * 0.55))
check("派生破坏下限保持观测下界 0.5",
      close(am.derived_destruction(0, 2.5, 0, 0.0), 0.5),
      am.derived_destruction(0, 2.5, 0, 0.0))

# ---------------- 3. 有界、确定、日志可复算 ----------------

bounded = True
deterministic = True
recomputable = True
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
        if not close(r1.log.destruction_after, am.derived_destruction(
                r1.state.coordinates[0], r1.state.coordinates[1],
                r1.state.coordinates[2], outbound)):
            recomputable = False
check("事件步进结果有界（坐标）", bounded)
check("同输入重放完全一致（无 RNG）", deterministic)
check("历史行派生破坏可由坐标与出射增益复算", recomputable)

# ---------------- 4. 行动点驱动关闭时的退化 ----------------

for ap in (50.0, 80.0, 20.0):
    res = am.event_step(
        am.AxisState((2.5, 2.5, 2.5)),
        _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
                action_point_strength=0.0),
        (1.0, 0.0, 0.0), 0.55, ap)
    ref0 = am.event_step(
        am.AxisState((2.5, 2.5, 2.5)),
        _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
                action_point_strength=0.0),
        (1.0, 0.0, 0.0), 0.55, 50.0)
    check(f"行动点驱动强度=0 时 AP={ap:g} 不参与驱动",
          res.log.common_mode == ref0.log.common_mode
          and res.log.rotation_angle == 0.0,
          (res.log.common_mode, res.log.rotation_angle))
ap_on_50 = am.event_step(
    am.AxisState((2.5, 2.5, 2.5)),
    _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
            action_point_strength=0.5),
    (1.0, 0.0, 0.0), 0.55, 50.0, "natural")
ap_off = am.event_step(
    am.AxisState((2.5, 2.5, 2.5)),
    _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
            action_point_strength=0.0),
    (1.0, 0.0, 0.0), 0.55, 50.0, "natural")
check("行动点驱动强度>0 时 AP=50 仍是参与驱动（产生偏转）",
      ap_on_50.log.rotation_angle > 0.0
      and ap_off.log.rotation_angle == 0.0,
      (ap_on_50.log.rotation_angle, ap_off.log.rotation_angle))

# ---------------- 5. natural / exclusive ----------------

nat_params = _params(
    inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
    action_point_strength=0.5)
nat = am.AxisState((2.5, 2.5, 2.5))
exc = am.AxisState((2.5, 2.5, 2.5))
for _ in range(20):
    nat = am.event_step(nat, nat_params, (1.0, 0.0, 0.0), 0.55, 80.0,
                        "natural").state
    exc = am.event_step(exc, nat_params, (1.0, 0.0, 0.0), 0.55, 80.0,
                        "exclusive").state
check("natural 纯接触由差模带出其他轴变化",
      nat.coordinates[1] < 2.5 - 0.05
      and nat.coordinates[2] > 2.5 + 0.05, nat.coordinates)
check("exclusive 纯接触严格锁定未指定轴",
      close(exc.coordinates[1], 2.5, 1e-12)
      and close(exc.coordinates[2], 2.5, 1e-12),
      exc.coordinates)
flip = am.AxisState((2.5, 2.5, 2.5))
for _ in range(20):
    flip = am.event_step(
        flip, _params(inbound_feedback_gain=-2.0,
                      outbound_feedback_gain=-2.0,
                      action_point_strength=0.5),
        (1.0, 0.0, 0.0), 0.55, 80.0, "natural").state
check("出射增益变号翻转自然偏转方向",
      flip.coordinates[1] > 2.5 and flip.coordinates[2] < 2.5,
      flip.coordinates)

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

# ---------------- 9. 闲置回落与低行动点增强 ----------------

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
    idle_state, idle_params, 2, action_points=49.0)
check("AP≥50 不多做回落", len(settle_hi.ticks) == 2
      and not any(t.extra for t in settle_hi.ticks))
check("AP<50 额外一次回落并标记",
      len(settle_lo.ticks) == 3 and settle_lo.ticks[-1].extra
      and settle_lo.ticks[-1].rule == "idle_extra")
zero_min = am.settle_idle(
    idle_state, idle_params, 0, action_points=20.0)
check("0 分钟且 AP<50 仍执行一次额外回落",
      len(zero_min.ticks) == 1 and zero_min.ticks[0].extra)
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
    return _params(rhc=am.RhcParams(**kw))

# 默认关闭：与无 rhc 的同参数逐位一致
base_p = _params()
off_p = _rhc_params()
st = am.AxisState((2.2, 3.1, 1.4))
for eff, step, ap, mode, allowed in [
        ((0.5, 0.3, -0.2), 0.4, 80.0, "natural", None),
        ((-0.4, 0.7, 0.0), 0.55, 20.0, "exclusive", (True, False, True))]:
    check("rhc 默认关闭时事件步逐位恒等",
          am.event_step(st, base_p, eff, step, ap, mode, allowed)
          == am.event_step(st, off_p, eff, step, ap, mode, allowed))
check("rhc 关闭态参数取旧行为等价",
      (not off_p.rhc.enabled) and close(off_p.rhc.release, am.ROTATION_GAIN)
      and close(math.radians(off_p.rhc.cap_deg), am.MAX_ROTATION_ANGLE, 1e-2)
      and off_p.rhc.blend == 0.0)

# 旋转释放：非零反馈增益产生力矩，同输入下启用后旋转角严格大于旧档
torque_p = _params(inbound_feedback_gain=1.0)
torque_effect = (0.5, 0.4, 0.3)
plain = am.event_step(st, torque_p, torque_effect, 0.4)
released = am.event_step(st, _params(
    inbound_feedback_gain=1.0,
    rhc=am.RhcParams(enabled=True, release=7.5, cap_deg=110.0)),
    torque_effect, 0.4)
check("旋转释放放大正交旋转角",
      released.log.rotation_angle > plain.log.rotation_angle + 1e-6,
      (plain.log.rotation_angle, released.log.rotation_angle))
# cap 封顶：release 极大时旋转角不超 cap
capped = am.event_step(st, _params(
    inbound_feedback_gain=1.0,
    rhc=am.RhcParams(enabled=True, release=1e6, cap_deg=110.0)),
    torque_effect, 0.4)
check("旋转角被 cap_deg 封顶",
      capped.log.rotation_angle <= math.radians(110.0) + 1e-9,
      capped.log.rotation_angle)

# abs_torque：负向事件在关闭时不旋转、启用 abs 后参与旋转
neg_effect = (-0.5, -0.4, -0.3)
no_abs = am.event_step(st, _params(
    inbound_feedback_gain=1.0,
    rhc=am.RhcParams(enabled=True, release=7.5, cap_deg=110.0)),
    neg_effect, 0.4)
with_abs = am.event_step(st, _params(
    inbound_feedback_gain=1.0,
    rhc=am.RhcParams(enabled=True, release=7.5, cap_deg=110.0,
                     abs_torque=True)), neg_effect, 0.4)
check("abs_torque 让负向事件参与旋转",
      with_abs.log.rotation_angle > no_abs.log.rotation_angle + 1e-6,
      (no_abs.log.rotation_angle, with_abs.log.rotation_angle))

# 切向场：启用后 applied_effect 偏离纯旋转方向，且仍守 L1 / 边界 / 独占轴
field_p = _rhc_params(enabled=True, release=7.5, cap_deg=110.0,
                      alpha_t=1.0, alpha_a=0.15, blend=0.6)
field_st = am.AxisState((3.6, 2.4, 1.1))
field_res = am.event_step(field_st, field_p, torque_effect, 0.4)
check("切向场改变作用方向",
      _angle_deg(field_res.log.applied_effect,
                 am.event_step(field_st, _rhc_params(enabled=True,
                     release=7.5, cap_deg=110.0), torque_effect, 0.4
                     ).log.applied_effect) > 1.0)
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
                 rhc=am.RhcParams(enabled=True, release=7.5, cap_deg=110.0,
                                  alpha_t=1.0, blend=0.6, chir="role"))
fixed_p = _params(inbound_feedback_gain=1.0, outbound_feedback_gain=-2.0,
                  rhc=am.RhcParams(enabled=True, release=7.5, cap_deg=110.0,
                                   alpha_t=1.0, blend=0.6, chir="fixed"))
check("chir=role 与 fixed 方向不同",
      _angle_deg(am.event_step(field_st, role_p, torque_effect, 0.4
                 ).log.applied_effect,
                 am.event_step(field_st, fixed_p, torque_effect, 0.4
                 ).log.applied_effect) > 1e-3)

# 确定性：同输入重复调用逐位一致
again = am.event_step(field_st, field_p, torque_effect, 0.4)
check("RHC 确定性（同输入逐位一致）", again == field_res)

# ---------------- 12. RHC 场注入：基线淡出与方向保真 ----------------

protect_p = _rhc_params(enabled=True, release=7.5, cap_deg=110.0,
                        alpha_t=1.0, blend=0.6)
no_field_p = _rhc_params(enabled=True, release=7.5, cap_deg=110.0)
base_coords = (2.0, 1.6, 2.2)

# 基线处投影半径为零：场强淡出，结果与 blend=0（纯反馈旋转）一致
same_at_base = True
for eff in ((0.0, 0.0, 1.0), (-1.0, 0.0, 0.0), (1.0, 0.0, 0.5)):
    for feedback in ((0.0, 0.0), (1.5, -1.0)):
        p_field = _params(baseline=base_coords,
                          inbound_feedback_gain=feedback[0],
                          outbound_feedback_gain=feedback[1],
                          rhc=am.RhcParams(enabled=True, release=7.5,
                                           cap_deg=110.0, alpha_t=1.0,
                                           blend=0.6))
        p_none = _params(baseline=base_coords,
                         inbound_feedback_gain=feedback[0],
                         outbound_feedback_gain=feedback[1],
                         rhc=am.RhcParams(enabled=True, release=7.5,
                                          cap_deg=110.0))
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
    rhc=am.RhcParams(enabled=True, release=7.5, cap_deg=110.0,
                     alpha_t=1.0, blend=0.6))
feedback_ref_p = _params(
    baseline=base_coords, inbound_feedback_gain=1.5,
    outbound_feedback_gain=-1.0,
    rhc=am.RhcParams(enabled=True, release=7.5, cap_deg=110.0))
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
            rhc=am.RhcParams(enabled=True, release=7.5, cap_deg=110.0,
                             alpha_t=1.0, blend=0.6)),
    (0.0, 0.0, 1.0), 0.4).log
check("RHC 基线淡出处日志无场权重与偏角",
      base_log.field_weight == 0.0 and base_log.field_angle == 0.0
      and base_log.field_vector == (0.0, 0.0, 0.0),
      (base_log.field_vector, base_log.field_weight, base_log.field_angle))
off_log = am.event_step(
    am.AxisState((3.2, 1.2, 2.8)), _rhc_params(), (0.0, 0.0, 1.0), 0.4).log
check("RHC 关闭时日志场诊断为零",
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
