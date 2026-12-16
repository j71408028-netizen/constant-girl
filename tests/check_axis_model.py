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
    base = dict(baseline=(2.5, 2.5, 2.5), r_in=0.0, r_out=0.0,
                strength=2.0, p0=1.0, gamma=0.0)
    base.update(kw)
    return am.AxisParams(**base)


# ---------------- 1. 初始状态与未定基线 ----------------

init = am.initial_state(am.AxisParams())
check("全未定轴出生在中性坐标 2.5", init.x == (2.5, 2.5, 2.5), init.x)
check("初始推进率为 P0", init.p == 1.0, init.p)
part = am.initial_state(am.AxisParams(
    baseline=(1.0, None, 4.0), p0=0.0))
check("未定轴取 2.5、已定轴取基线", part.x == (1.0, 2.5, 4.0), part.x)
check("P0=0 的静态角色初始 P=0", part.p == 0.0, part.p)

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
check("r_out 放大超出 1 的部分",
      close(am.derived_destruction(3, 2.5, 2, 2.0),
            1.0 + 1.7 * 1.3))
check("r_out 负向放大有 0.55 下限",
      close(am.derived_destruction(3, 2.5, 2, -5.0),
            1.0 + 1.7 * 0.55))

# ---------------- 3. 有界、确定、日志可复算 ----------------

bounded = True
deterministic = True
recomputable = True
worst = None
for (r_in, r_out, gamma, step, mode) in itertools.product(
        (-3.0, 2.0), (-3.0, 2.0), (0.0, 0.6), (0.05, 1.05),
        ("natural", "exclusive")):
    params = _params(r_in=r_in, r_out=r_out, gamma=gamma)
    state = am.AxisState((2.5, 2.5, 2.5), 1.0)
    for effect in ((1, 0, 0), (0.4, -0.3, 0.3), (0, 0, 0), (0.6, 0.6, 0.6)):
        r1 = am.event_step(state, params, effect, step, 80.0, mode)
        r2 = am.event_step(state, params, effect, step, 80.0, mode)
        if r1 != r2:
            deterministic = False
        if not all(am.AXIS_LO - 1e-12 <= v <= am.AXIS_HI + 1e-12
                   for v in r1.state.x):
            bounded = False
        floor = am.P_FLOOR_RATIO * params.p0 if params.p0 > 0 else 0.0
        if not (floor - 1e-12 <= r1.state.p <= am.P_MAX + 1e-12):
            bounded = False
            worst = (r1.state.p, floor)
        if not close(r1.log.d_after, am.derived_destruction(
                r1.state.x[0], r1.state.x[1], r1.state.x[2], r_out)):
            recomputable = False
check("事件步进结果有界（坐标与 P）", bounded, worst)
check("同输入重放完全一致（无 RNG）", deterministic)
check("历史行派生破坏可由坐标与 r_out 复算", recomputable)

# ---------------- 4. 反馈连续性（弱正向分量） ----------------

cont_params = _params(r_in=-2.0, r_out=2.0, gamma=0.5)
ref = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), cont_params,
                    (0.5, 0.0, -0.5), 0.55, 50.0)
fbs = []
thetas = []
for eps in (0.0, 1e-6, 1e-3, 0.1, 0.5):
    res = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), cont_params,
                        (eps, 0.0, -(1.0 - eps)), 0.55, 50.0)
    fbs.append(res.log.fb)
    thetas.append(res.log.theta)
check("ε=0 时反馈与偏转为 0", fbs[0] == 0.0 and thetas[0] == 0.0,
      (fbs[0], thetas[0]))
check("ε→0 时反馈连续趋零", abs(fbs[1]) < 1e-6 and abs(thetas[1]) < 1e-6,
      (fbs[1], thetas[1]))
check("fb 随正向激活量近似线性", close(fbs[2] / fbs[1], 1000.0, 1e-3),
      fbs[2] / fbs[1])
check("弱正向分量不触发整步反馈（ε=1e-6 远小于 ε=0.5）",
      abs(fbs[1]) < abs(fbs[4]) * 1e-4, (fbs[1], fbs[4]))

# ---------------- 5. γ=0 退化 ----------------

for ap in (50.0, 80.0, 20.0):
    res = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0),
                        _params(r_in=-2.0, r_out=2.0, gamma=0.0),
                        (1.0, 0.0, 0.0), 0.55, ap)
    ref0 = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0),
                         _params(r_in=-2.0, r_out=2.0, gamma=0.0),
                         (1.0, 0.0, 0.0), 0.55, 50.0)
    check(f"γ=0 时 AP={ap:g} 不参与反馈",
          res.log.fb == ref0.log.fb and res.log.theta == 0.0,
          (res.log.fb, res.log.theta))
g05_50 = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0),
                       _params(r_in=-2.0, r_out=2.0, gamma=0.5),
                       (1.0, 0.0, 0.0), 0.55, 50.0, "natural")
g0 = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0),
                   _params(r_in=-2.0, r_out=2.0, gamma=0.0),
                   (1.0, 0.0, 0.0), 0.55, 50.0, "natural")
check("γ>0 时 AP=50 仍是参与驱动（产生偏转）",
      g05_50.log.theta > 0.0 and g0.log.theta == 0.0,
      (g05_50.log.theta, g0.log.theta))

# ---------------- 6. natural / exclusive ----------------

nat_params = _params(r_in=-2.0, r_out=2.0, gamma=0.5)
nat = am.AxisState((2.5, 2.5, 2.5), 1.0)
exc = am.AxisState((2.5, 2.5, 2.5), 1.0)
for _ in range(20):
    nat = am.event_step(nat, nat_params, (1.0, 0.0, 0.0), 0.55, 80.0,
                        "natural").state
    exc = am.event_step(exc, nat_params, (1.0, 0.0, 0.0), 0.55, 80.0,
                        "exclusive").state
check("natural 纯接触由差模带出其他轴变化",
      nat.x[1] < 2.5 - 0.05 and nat.x[2] > 2.5 + 0.05, nat.x)
check("exclusive 纯接触严格锁定未指定轴",
      close(exc.x[1], 2.5, 1e-12) and close(exc.x[2], 2.5, 1e-12),
      exc.x)
flip = am.AxisState((2.5, 2.5, 2.5), 1.0)
for _ in range(20):
    flip = am.event_step(
        flip, _params(r_in=-2.0, r_out=-2.0, gamma=0.5),
        (1.0, 0.0, 0.0), 0.55, 80.0, "natural").state
check("r_out 变号翻转自然偏转方向", flip.x[1] > 2.5 and flip.x[2] < 2.5,
      flip.x)

# ---------------- 7. 严格旋转几何 ----------------

rot_params = _params(r_in=2.0, r_out=2.0, gamma=0.5)
rot = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), rot_params,
                    (0.5, 0.5, 0.0), 0.55, 80.0, "exclusive",
                    (True, True, False))
v = (0.5, 0.5, 0.0)
va = rot.log.effect_applied
n2_before = math.sqrt(sum(a * a for a in v))
n2_after = math.sqrt(sum(a * a for a in va))
l1_before = sum(abs(a) for a in v)
l1_after = sum(abs(a) for a in va)
check("严格旋转保 L2 范数", close(n2_after, n2_before, 1e-12),
      (n2_after, n2_before))
check("严格旋转不超 L1 预算", l1_after <= l1_before + 1e-12,
      (l1_after, l1_before))
check("严格旋转在 exclusive 子空间内", close(va[2], 0.0, 1e-12), va[2])
check("旋转角等于 θ 且不为零",
      rot.log.theta > 0.0
      and close(_angle_deg(v, va), math.degrees(rot.log.theta), 1e-7),
      (rot.log.theta, _angle_deg(v, va)))
check("正交分量与 v 垂直",
      abs(sum(rot.log.orthogonal[i] * v[i] for i in range(3))) < 1e-12,
      rot.log.orthogonal)
max_theta = max(am.event_step(
    am.AxisState((2.5, 2.5, 2.5), 1.0),
    _params(r_in=-3.0, r_out=3.0, gamma=1.0), (1.0, 1.0, 1.0), 0.55,
    80.0, "natural").log.theta for _ in range(1))
check("单步旋转角不超过 θ_max", max_theta <= am.THETA_MAX + 1e-12,
      max_theta)

# ---------------- 8. 拆分不变性 ----------------

dir_wide = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), rot_params,
                         (1.0, 0.0, 0.0), 0.4, 80.0, "natural")
dir_split = am.event_step(am.AxisState((2.5, 2.5, 2.5), 1.0), rot_params,
                          (1.0, 0.0, 0.0), 0.1, 80.0, "natural")
check("方向旋转角与方向作用量与步长无关",
      dir_wide.log.theta == dir_split.log.theta
      and dir_wide.log.effect_applied == dir_split.log.effect_applied)
neutral = _params()
end_all = []
for n in (1, 2, 4):
    st = am.AxisState((2.5, 2.5, 2.5), 1.0)
    for _ in range(n):
        st = am.event_step(st, neutral, (1.0, 0.0, 0.0),
                           0.4 / n, 50.0).state
    end_all.append(st.x)
check("无反馈时段落拆分位移完全一致",
      _vec_close(end_all[0], end_all[1], 1e-12)
      and _vec_close(end_all[0], end_all[2], 1e-12), end_all)

# ---------------- 9. 位移上限、贴边余量 ----------------

cap_state = am.AxisState((2.5, 2.5, 2.5), 3.0)
cap_res = am.event_step(cap_state, _params(strength=0.0, r_in=-3.0),
                        (1.0, 0.0, 0.0), 1.05, 50.0)
check("单轴单步位移受 CAP=0.5 限制",
      close(cap_res.state.x[0] - 2.5, 0.5, 1e-12),
      cap_res.state.x[0] - 2.5)
edge_state = am.AxisState((4.3, 2.5, 2.5), 1.0)
edge_res = am.event_step(edge_state, _params(), (1.0, 0.0, 0.0), 1.0, 50.0)
check("贴近上限时按余量线性减速",
      close(edge_res.state.x[0] - 4.3, 0.2, 1e-12),
      edge_res.state.x[0] - 4.3)

# ---------------- 10. 推进率不冻结 ----------------

freeze_params = _params(r_in=3.0, r_out=0.0, strength=0.0, p0=1.0)
st = am.AxisState((2.5, 2.5, 2.5), 1.0)
min_p = st.p
for _ in range(200):
    res = am.event_step(st, freeze_params, (0.0, 1.0, 1.0), 1.05, 50.0)
    st = res.state
    min_p = min(min_p, st.p)
check("持续负反馈下 P 不冻结且守住下限",
      min_p >= am.P_FLOOR_RATIO - 1e-12 and st.p > 0.0,
      (min_p, st.p))

# ---------------- 11. 闲置回落与低行动点增强 ----------------

idle_params = am.AxisParams(baseline=(1.0, None, 4.0), strength=2.0,
                            p0=1.0)
idle_state = am.AxisState((3.5, 1.2, 2.0), 0.5)
tick = am.idle_tick(idle_state, idle_params)
alpha = am.IDLE_ALPHA_BASE + am.IDLE_ALPHA_SIG * 2.0
check("闲置按 α 向已定基线回落",
      close(tick.state.x[0], 3.5 + (1.0 - 3.5) * alpha, 1e-12)
      and close(tick.state.x[2], 2.0 + (4.0 - 2.0) * alpha, 1e-12),
      tick.state.x)
check("未定轴闲置不动", tick.state.x[1] == 1.2, tick.state.x[1])
check("闲置推进率向 P0 恢复 20%",
      close(tick.state.p, 0.5 + (1.0 - 0.5) * 0.2, 1e-12), tick.state.p)
settle_hi = am.settle_idle(idle_state, idle_params, 2, action_points=50.0)
settle_lo = am.settle_idle(idle_state, idle_params, 2, action_points=49.0)
check("AP≥50 不多做回落", len(settle_hi.ticks) == 2
      and not any(t.extra for t in settle_hi.ticks))
check("AP<50 额外一次回落并标记",
      len(settle_lo.ticks) == 3 and settle_lo.ticks[-1].extra
      and settle_lo.ticks[-1].rule == "idle_extra")
zero_min = am.settle_idle(idle_state, idle_params, 0, action_points=20.0)
check("0 分钟且 AP<50 仍执行一次额外回落",
      len(zero_min.ticks) == 1 and zero_min.ticks[0].extra)
static_params = am.AxisParams(baseline=(None, None, None), p0=0.0)
static_settle = am.settle_idle(
    am.AxisState((3.0, 3.0, 3.0), 0.0), static_params, 5, 50.0)
check("全未定且 P0=0 的静态角色闲置不动",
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
                  mode="exclusive", mask=(True, False))
except ValueError:
    bad += 1
check("非法向量长度/模式/mask 均报错", bad == 3, bad)

print(f"\n通过 {total - len(failures)}/{total}")
if failures:
    print("失败: " + ", ".join(failures))
    sys.exit(1)
