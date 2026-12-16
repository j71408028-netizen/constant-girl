# -*- coding: utf-8 -*-
"""StateService 三轴门面自检：委托一致性、迁移口径与行为包覆盖链路。

用法：``python tests/check_state_service_axes.py``
只跑纯数值与注册表，不建窗口、不联网、不碰 data/。

门面方法各自委托 core.axis_model；本检查确保两者逐项等价（没有在门面层
偷改数值语义），旧性格迁移口径符合设计稿 §7，且五个新 key 可被行为包覆盖、
覆盖实现能读到 args、reset 后回落到默认实现。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core.behavior_runtime import get_runtime, reset_runtime  # noqa: E402
from core.models import Personality  # noqa: E402
from services.state_service import StateService as SS  # noqa: E402

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


def close(a, b, tol=1e-12):
    return abs(a - b) <= tol


# ---------------- 1. 性格迁移 ----------------

p = Personality(name="t", init_intrusion=2.0, depth_intrusion=0.0,
                init_destruction=3.0, depth_destruction=0.0,
                sensitivity=-1.5, gravity=2.0, skip_base_prob=4.0)
migrated = SS.axis_params_from_personality(p)
check("接触/示人取介入潜质、俯视取破坏潜质",
      migrated.baseline == (2.0, 2.0, 3.0), migrated.baseline)
check("入射增益=敏感值、出射增益=-重力",
      close(migrated.inbound_feedback_gain, -1.5)
      and close(migrated.outbound_feedback_gain, -2.0),
      (migrated.inbound_feedback_gain, migrated.outbound_feedback_gain))
check("个性强度沿用 skip_base_prob、P0=1、γ=0",
      close(migrated.personality_strength, 4.0)
      and migrated.resting_rate == 1.0
      and migrated.action_point_strength == 0.0)
check("None 性格返回全默认参数",
      SS.axis_params_from_personality(None) == am.AxisParams())

zero = Personality(name="z", init_intrusion=0.0, depth_intrusion=0.0,
                   init_destruction=0.0, depth_destruction=0.0,
                   sensitivity=0.0)
check("潜质为 0 迁移为未定基线 None",
      SS.axis_params_from_personality(zero).baseline == (None, None, None))

# ---------------- 2. 初始状态委托 ----------------

params = am.AxisParams(baseline=(1.0, None, 4.0), resting_rate=0.5)
check("axis_initial_state 与核心模型一致",
      SS.axis_initial_state(params) == am.initial_state(params),
      SS.axis_initial_state(params))

# ---------------- 3. 事件步进逐项委托 ----------------

state = am.AxisState((2.5, 2.5, 2.5), 1.0)
effect = (0.5, 0.3, -0.2)
step = 0.55
ap = 80.0
mismatch = []
for (rin, rout, gamma, mode, allowed) in [
        (0.0, 0.0, 0.0, "natural", None),
        (-2.0, 2.0, 0.5, "natural", None),
        (2.0, -2.0, 1.0, "exclusive", (True, True, False)),
        (3.0, 3.0, 0.5, "exclusive", (True, False, True))]:
    cfg = am.AxisParams(
        baseline=(2.5, 2.5, 2.5), inbound_feedback_gain=rin,
        outbound_feedback_gain=rout, action_point_strength=gamma)
    via_facade = SS.axis_event_step(
        state, cfg, effect, step, ap, mode, allowed)
    direct = am.event_step(state, cfg, effect, step, ap, mode, allowed)
    if via_facade != direct:
        mismatch.append((rin, rout, gamma, mode))
check("axis_event_step 全参数组合与核心模型逐项相等",
      not mismatch, str(mismatch))
check("axis_event_step 默认 AP/mode 与核心模型一致",
      SS.axis_event_step(state, params, effect, step)
      == am.event_step(state, params, effect, step))

# 有界性通过门面仍成立
bounded = True
for (rin, rout) in [(-3.0, 3.0), (3.0, -3.0), (0.0, 0.0)]:
    cfg = am.AxisParams(baseline=(2.5, 2.5, 2.5),
                        inbound_feedback_gain=rin,
                        outbound_feedback_gain=rout)
    st = state
    for _ in range(50):
        st = SS.axis_event_step(st, cfg, (1.0, 0.0, 0.0), 1.05, 20.0).state
        if not (am.MIN_COORDINATE - 1e-12 <= st.coordinates[0]
                <= am.MAX_COORDINATE + 1e-12):
            bounded = False
        if not (0.0 - 1e-12 <= st.progress_rate
                <= am.MAX_PROGRESS_RATE + 1e-12):
            bounded = False
check("门面长程步进保持坐标与推进率有界", bounded)

# ---------------- 4. 闲置结算委托 ----------------

idle_params = am.AxisParams(baseline=(1.0, None, 4.0), resting_rate=1.0)
idle_state = am.AxisState((3.5, 1.2, 2.0), 0.5)
check("axis_settle_idle 与核心模型逐项相等（AP≥50）",
      SS.axis_settle_idle(idle_state, idle_params, 2, 50.0)
      == am.settle_idle(idle_state, idle_params, 2, 50.0))
check("axis_settle_idle 与核心模型逐项相等（AP<50 额外拍）",
      SS.axis_settle_idle(idle_state, idle_params, 2, 49.0)
      == am.settle_idle(idle_state, idle_params, 2, 49.0))
check("axis_settle_idle 默认 AP 与核心模型一致",
      SS.axis_settle_idle(idle_state, idle_params, 2)
      == am.settle_idle(idle_state, idle_params, 2))

# ---------------- 5. 派生破坏委托 ----------------

coords = (4.0, 3.0, 1.0)
out_cfg = am.AxisParams(outbound_feedback_gain=2.0)
check("axis_derived_destruction 与核心模型一致",
      close(SS.axis_derived_destruction(coords, out_cfg),
            am.derived_destruction(4.0, 3.0, 1.0, 2.0)))

# ---------------- 6. 行为包覆盖链路 ----------------

rt = get_runtime()
new_keys = [
    "StateService.axis_params_from_personality",
    "StateService.axis_initial_state",
    "StateService.axis_event_step",
    "StateService.axis_settle_idle",
    "StateService.axis_derived_destruction",
]
registered = {entry["key"]: entry for entry in rt.catalog()}
all_infra = all(registered[k]["layer"] == "infra" for k in new_keys)
check("五个新 key 均为 infra 层且已注册", all_infra)

try:
    # 用默认实现自身注册覆盖：验证签名校验与 resolve 链路对门面可用
    for key in new_keys:
        rt.override(key, rt.default(key))
    covered = all(rt.resolve(key) is not None for key in new_keys)
    check("五个新 key 覆盖注册后 resolve 命中", covered)

    # 覆盖实现确实被调用：拦截 axis_initial_state 返回固定状态
    sentinel = am.AxisState((4.0, 4.0, 4.0), 3.0)
    rt.override("StateService.axis_initial_state",
                lambda params: sentinel)
    check("门面调用命中行为包覆盖实现",
          SS.axis_initial_state(params) == sentinel)
finally:
    reset_runtime()

restored = SS.axis_initial_state(params) == am.initial_state(params)
check("reset 后门面回落到默认实现", restored)

print(f"\n通过 {total - len(failures)}/{total}")
if failures:
    print("失败: " + ", ".join(failures))
    sys.exit(1)
