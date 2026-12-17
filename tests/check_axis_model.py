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
        personality_strength=2.0,
        resting_rate=1.0,
        action_point_strength=0.0,
    )
    base.update(kw)
    return am.AxisParams(**base)


# ---------------- 1. 初始状态与未定基线 ----------------

init = am.initial_state(am.AxisParams())
check("全未定轴出生在中性坐标 2.5",
      init.coordinates == (2.5, 2.5, 2.5), init.coordinates)
check("初始推进率为静息值", init.progress_rate == 1.0, init.progress_rate)
part = am.initial_state(am.AxisParams(
    baseline=(1.0, None, 4.0), resting_rate=0.0))
check("未定轴取 2.5、已定轴取基线",
      part.coordinates == (1.0, 2.5, 4.0), part.coordinates)
check("静息值为 0 的静态角色初始推进率为 0",
      part.progress_rate == 0.0, part.progress_rate)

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

# ---------------- 3. 有界、确定、日志可复算 ----------------

bounded = True
deterministic = True
recomputable = True
worst = None
for (inbound, outbound, ap_strength, step_size, mode) in itertools.product(
        (-3.0, 2.0), (-3.0, 2.0), (0.0, 0.6), (0.05, 1.05),
        ("natural", "exclusive")):
    params = _params(
        inbound_feedback_gain=inbound,
        outbound_feedback_gain=outbound,
        action_point_strength=ap_strength)
    state = am.AxisState((2.5, 2.5, 2.5), 1.0)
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
        floor = (am.MIN_PROGRESS_RATE_RATIO * params.resting_rate
                 if params.resting_rate > 0 else 0.0)
        if not (floor - 1e-12 <= r1.state.progress_rate
                <= am.MAX_PROGRESS_RATE + 1e-12):
            bounded = False
            worst = (r1.state.progress_rate, floor)
        if not close(r1.log.destruction_after, am.derived_destruction(
                r1.state.coordinates[0], r1.state.coordinates[1],
                r1.state.coordinates[2], outbound)):
            recomputable = False
check("事件步进结果有界（坐标与推进率）", bounded, worst)
check("同输入重放完全一致（无 RNG）", deterministic)
check("历史行派生破坏可由坐标与出射增益复算", recomputable)

# ---------------- 4. 反馈连续性（弱正向分量） ----------------

cont_params = _params(
    inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
    action_point_strength=0.5)
feedbacks = []
angles = []
for eps in (0.0, 1e-6, 1e-3, 0.1, 0.5):
    res = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), cont_params,
                        (eps, 0.0, -(1.0 - eps)), 0.55, 50.0)
    feedbacks.append(res.log.rate_feedback)
    angles.append(res.log.rotation_angle)
check("ε=0 时反馈与偏转为 0",
      feedbacks[0] == 0.0 and angles[0] == 0.0,
      (feedbacks[0], angles[0]))
check("ε→0 时反馈连续趋零",
      abs(feedbacks[1]) < 1e-6 and abs(angles[1]) < 1e-6,
      (feedbacks[1], angles[1]))
check("反馈量随正向激活量近似线性",
      close(feedbacks[2] / feedbacks[1], 1000.0, 1e-3),
      feedbacks[2] / feedbacks[1])
check("弱正向分量不触发整步反馈（ε=1e-6 远小于 ε=0.5）",
      abs(feedbacks[1]) < abs(feedbacks[4]) * 1e-4,
      (feedbacks[1], feedbacks[4]))

# ---------------- 5. 行动点驱动关闭时的退化 ----------------

for ap in (50.0, 80.0, 20.0):
    res = am.event_step(
        am.AxisState((2.5, 2.5, 2.5), 1.0),
        _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
                action_point_strength=0.0),
        (1.0, 0.0, 0.0), 0.55, ap)
    ref0 = am.event_step(
        am.AxisState((2.5, 2.5, 2.5), 1.0),
        _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
                action_point_strength=0.0),
        (1.0, 0.0, 0.0), 0.55, 50.0)
    check(f"行动点驱动强度=0 时 AP={ap:g} 不参与反馈",
          res.log.rate_feedback == ref0.log.rate_feedback
          and res.log.rotation_angle == 0.0,
          (res.log.rate_feedback, res.log.rotation_angle))
ap_on_50 = am.event_step(
    am.AxisState((2.5, 2.5, 2.5), 1.0),
    _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
            action_point_strength=0.5),
    (1.0, 0.0, 0.0), 0.55, 50.0, "natural")
ap_off = am.event_step(
    am.AxisState((2.5, 2.5, 2.5), 1.0),
    _params(inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
            action_point_strength=0.0),
    (1.0, 0.0, 0.0), 0.55, 50.0, "natural")
check("行动点驱动强度>0 时 AP=50 仍是参与驱动（产生偏转）",
      ap_on_50.log.rotation_angle > 0.0
      and ap_off.log.rotation_angle == 0.0,
      (ap_on_50.log.rotation_angle, ap_off.log.rotation_angle))

# ---------------- 6. natural / exclusive ----------------

nat_params = _params(
    inbound_feedback_gain=-2.0, outbound_feedback_gain=2.0,
    action_point_strength=0.5)
nat = am.AxisState((2.5, 2.5, 2.5), 1.0)
exc = am.AxisState((2.5, 2.5, 2.5), 1.0)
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
flip = am.AxisState((2.5, 2.5, 2.5), 1.0)
for _ in range(20):
    flip = am.event_step(
        flip, _params(inbound_feedback_gain=-2.0,
                      outbound_feedback_gain=-2.0,
                      action_point_strength=0.5),
        (1.0, 0.0, 0.0), 0.55, 80.0, "natural").state
check("出射增益变号翻转自然偏转方向",
      flip.coordinates[1] > 2.5 and flip.coordinates[2] < 2.5,
      flip.coordinates)

# ---------------- 7. 严格旋转几何 ----------------

rot_params = _params(
    inbound_feedback_gain=2.0, outbound_feedback_gain=2.0,
    action_point_strength=0.5)
rot = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), rot_params,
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
    am.AxisState((2.5, 2.5, 2.5), 1.0),
    _params(inbound_feedback_gain=-3.0, outbound_feedback_gain=3.0,
            action_point_strength=1.0),
    (1.0, 1.0, 1.0), 0.55, 80.0, "natural").log.rotation_angle
check("单步旋转角不超过上限",
      max_angle <= am.MAX_ROTATION_ANGLE + 1e-12, max_angle)

# ---------------- 8. 拆分不变性 ----------------

dir_wide = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), rot_params,
                         (1.0, 0.0, 0.0), 0.4, 80.0, "natural")
dir_split = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), rot_params,
                          (1.0, 0.0, 0.0), 0.1, 80.0, "natural")
check("方向旋转角与作用方向量与步长无关",
      dir_wide.log.rotation_angle == dir_split.log.rotation_angle
      and dir_wide.log.applied_effect == dir_split.log.applied_effect)
neutral = _params()
ends = []
for n in (1, 2, 4):
    st = am.AxisState((2.5, 2.5, 2.5), 1.0)
    for _ in range(n):
        st = am.event_step(st, neutral, (1.0, 0.0, 0.0),
                           0.4 / n, 50.0).state
    ends.append(st.coordinates)
check("无反馈时段落拆分位移完全一致",
      _vec_close(ends[0], ends[1], 1e-12)
      and _vec_close(ends[0], ends[2], 1e-12), ends)

# ---------------- 9. 位移上限、贴边余量 ----------------

cap_state = am.AxisState((2.5, 2.5, 2.5), 3.0)
cap_res = am.event_step(
    cap_state,
    _params(personality_strength=0.0, inbound_feedback_gain=-3.0),
    (1.0, 0.0, 0.0), 1.05, 50.0)
check("单轴单步位移受上限 0.5 限制",
      close(cap_res.state.coordinates[0] - 2.5, 0.5, 1e-12),
      cap_res.state.coordinates[0] - 2.5)
edge_state = am.AxisState((4.3, 2.5, 2.5), 1.0)
edge_res = am.event_step(
    edge_state, _params(), (1.0, 0.0, 0.0), 1.0, 50.0)
check("贴近上限时按余量线性减速",
      close(edge_res.state.coordinates[0] - 4.3, 0.2, 1e-12),
      edge_res.state.coordinates[0] - 4.3)

# ---------------- 10. 推进率不冻结 ----------------

freeze_params = _params(
    inbound_feedback_gain=3.0, outbound_feedback_gain=0.0,
    personality_strength=0.0, resting_rate=1.0)
st = am.AxisState((2.5, 2.5, 2.5), 1.0)
min_rate = st.progress_rate
for _ in range(200):
    res = am.event_step(st, freeze_params, (0.0, 1.0, 1.0), 1.05, 50.0)
    st = res.state
    min_rate = min(min_rate, st.progress_rate)
check("持续负反馈下推进率不冻结且守住下限",
      min_rate >= am.MIN_PROGRESS_RATE_RATIO - 1e-12
      and st.progress_rate > 0.0,
      (min_rate, st.progress_rate))

# ---------------- 11. 闲置回落与低行动点增强 ----------------

idle_params = am.AxisParams(
    baseline=(1.0, None, 4.0), personality_strength=2.0,
    resting_rate=1.0)
idle_state = am.AxisState((3.5, 1.2, 2.0), 0.5)
tick = am.idle_tick(idle_state, idle_params)
falloff = am.idle_falloff_ratio(2.0)
check("闲置按回落比例向已定基线回落",
      close(tick.state.coordinates[0],
            3.5 + (1.0 - 3.5) * falloff, 1e-12)
      and close(tick.state.coordinates[2],
                2.0 + (4.0 - 2.0) * falloff, 1e-12),
      tick.state.coordinates)
check("未定轴闲置不动", tick.state.coordinates[1] == 1.2,
      tick.state.coordinates[1])
check("闲置推进率向静息值恢复 20%",
      close(tick.state.progress_rate, 0.5 + (1.0 - 0.5) * 0.2, 1e-12),
      tick.state.progress_rate)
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
static_params = am.AxisParams(
    baseline=(None, None, None), resting_rate=0.0)
static_settle = am.settle_idle(
    am.AxisState((3.0, 3.0, 3.0), 0.0), static_params, 5, 50.0)
check("全未定且静息值为 0 的静态角色闲置不动",
      static_settle.state == am.AxisState((3.0, 3.0, 3.0), 0.0),
      static_settle.state)

# ---------------- 12. 参数校验 ----------------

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

# ---------------- 13. RHC：旋转释放 + 切向螺旋场 ----------------

def _rhc_params(**kw):
    return _params(rhc=am.RhcParams(**kw))

# 默认关闭：与无 rhc 的同参数逐位一致
base_p = _params()
off_p = _rhc_params()
st = am.AxisState((2.2, 3.1, 1.4), 1.2)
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
field_st = am.AxisState((3.6, 2.4, 1.1), 1.5)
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

print(f"\n通过 {total - len(failures)}/{total}")
if failures:
    print("失败: " + ", ".join(failures))
    sys.exit(1)
