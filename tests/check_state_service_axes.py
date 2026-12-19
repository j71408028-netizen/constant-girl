# -*- coding: utf-8 -*-
"""StateService 三轴门面自检：委托一致性、迁移口径、浅层接线与行为包覆盖链路。

用法：``python tests/check_state_service_axes.py``
只跑纯数值与注册表，不建窗口、不联网、不碰 data/。

门面方法各自委托 core.axis_model / core.shallow_layer；本检查确保委托逐项
等价（没有在门面层偷改数值语义），旧性格迁移口径符合设计稿 §7（σ 不进内核、
由浅层读取），AP 消耗与闲置回落接浅层系数，且六个新 key 可被行为包覆盖、
覆盖实现能读到 args、reset 后回落到默认实现。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core import shallow_layer as sl  # noqa: E402
from core.behavior_runtime import get_runtime, reset_runtime  # noqa: E402
from core.models import CharacterSnapshot, Personality  # noqa: E402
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
check("γ=0 且迁移不带特质锚定（σ 归浅层）",
      migrated.action_point_strength == 0.0
      and not hasattr(migrated, "personality_strength"))
traits = sl.traits_from_personality(p)
check("浅层从角色卡读 σ 与中性前三格",
      traits.trait_anchor == 4.0
      and (traits.interpersonal_need, traits.tolerance,
           traits.public_restraint) == (0.5, 0.5, 0.5), traits)
check("无性格时浅层快照为中性",
      sl.traits_from_personality(None) == sl.ShallowTraits.neutral())
check("None 性格返回全默认参数",
      SS.axis_params_from_personality(None) == am.AxisParams())

zero = Personality(name="z", init_intrusion=0.0, depth_intrusion=0.0,
                   init_destruction=0.0, depth_destruction=0.0,
                   sensitivity=0.0)
check("潜质为 0 迁移为未定基线 None",
      SS.axis_params_from_personality(zero).baseline == (None, None, None))

# ---------------- 2. 初始状态委托 ----------------

params = am.AxisParams(baseline=(1.0, None, 4.0))
check("axis_initial_state 与核心模型一致",
      SS.axis_initial_state(params) == am.initial_state(params),
      SS.axis_initial_state(params))

# ---------------- 3. 事件步进逐项委托 ----------------

state = am.AxisState((2.5, 2.5, 2.5))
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
check("门面长程步进保持坐标有界", bounded)

# ---------------- 4. 闲置结算委托 ----------------

idle_params = am.AxisParams(baseline=(1.0, None, 4.0))
idle_state = am.AxisState((3.5, 1.2, 2.0))
check("axis_settle_idle 与核心模型逐项相等（AP≥50）",
      SS.axis_settle_idle(idle_state, idle_params, 2, 50.0)
      == am.settle_idle(idle_state, idle_params, 2, 50.0))
check("axis_settle_idle 与核心模型逐项相等（AP<50 额外拍）",
      SS.axis_settle_idle(idle_state, idle_params, 2, 49.0)
      == am.settle_idle(idle_state, idle_params, 2, 49.0))
check("axis_settle_idle 默认 AP 与核心模型一致",
      SS.axis_settle_idle(idle_state, idle_params, 2)
      == am.settle_idle(idle_state, idle_params, 2))
neutral_p = Personality(name="n", init_intrusion=1.0, depth_intrusion=0.0,
                        init_destruction=1.0, depth_destruction=0.0,
                        sensitivity=0.0)
check("axis_settle_idle 特质锚定参考点与默认逐项相等",
      SS.axis_settle_idle(idle_state, idle_params, 2, 50.0,
                          traits=sl.traits_from_personality(neutral_p))
      == am.settle_idle(idle_state, idle_params, 2, 50.0))
fast_p = Personality(name="f", init_intrusion=1.0, depth_intrusion=0.0,
                     init_destruction=1.0, depth_destruction=0.0,
                     sensitivity=0.0, skip_base_prob=5.0)
slow_p = Personality(name="s", init_intrusion=1.0, depth_intrusion=0.0,
                     init_destruction=1.0, depth_destruction=0.0,
                     sensitivity=0.0, skip_base_prob=0.0)
fast_settle = SS.axis_settle_idle(
    idle_state, idle_params, 2, 50.0,
    traits=sl.traits_from_personality(fast_p))
slow_settle = SS.axis_settle_idle(
    idle_state, idle_params, 2, 50.0,
    traits=sl.traits_from_personality(slow_p))
dist_fast = abs(fast_settle.state.coordinates[0] - 1.0)
dist_slow = abs(slow_settle.state.coordinates[0] - 1.0)
check("axis_settle_idle 按特质锚定取回落速率且单调",
      all(close(t.falloff_ratio, sl.falloff_ratio(5.0))
          for t in fast_settle.ticks)
      and all(close(t.falloff_ratio, sl.falloff_ratio(0.0))
              for t in slow_settle.ticks)
      and dist_slow > dist_fast > 0.0)

# ---------------- 4b. 三轴事件浅层编排 ----------------

param_mid = am.AxisParams(baseline=(2.5, 2.5, 2.5))
event_state = am.AxisState((2.5, 2.5, 2.5))
event_input = sl.EventInput(
    type="contact.advance", step_size=0.5, source="report",
    rule="report.test")
neutral_res = SS.axis_apply_event(
    event_state, param_mid, sl.ShallowTraits.neutral(), event_input,
    action_points=80.0)
direct_res = am.event_step(
    event_state, param_mid, neutral_res.resolved.base_effect,
    neutral_res.resolved.effective_step, 80.0,
    neutral_res.resolved.mode, neutral_res.resolved.allowed_axes)
check("中性浅层编排与 axis_event_step 逐项等价",
      neutral_res.state == direct_res.state
      and neutral_res.kernel.log.applied_effect
      == direct_res.log.applied_effect
      and neutral_res.response.deflection_deg == 0.0)
log = neutral_res.log_fields()
check("axis_apply_event 合成日志含类型、阻尼、坐标与偏转",
      {"event_type", "effective_step", "shallow_damping",
       "shallow_effect", "kernel_applied_effect",
       "coordinates_before", "coordinates_after",
       "shallow_deflection_deg", "repeat_ratio"} <= set(log)
      and log["event_type"] == "contact.advance"
      and log["coordinates_before"] == (2.5, 2.5, 2.5)
      and log["coordinates_after"] == neutral_res.state.coordinates)
high_need = sl.ShallowTraits(interpersonal_need=1.0)
press = SS.axis_apply_event(
    event_state, param_mid, high_need,
    sl.EventInput(type="regard.press", step_size=0.5), action_points=80.0)
level = SS.axis_apply_event(
    event_state, param_mid, high_need,
    sl.EventInput(type="regard.level", step_size=0.5), action_points=80.0)
press_delta = press.state.coordinates[2] - 2.5
level_delta = 2.5 - level.state.coordinates[2]
check("高人际需求：朝低俯视（己极）恒等、朝高俯视被阻尼但不归零",
      close(press.response.damping[2].coefficient, 0.70)
      and press.response.damping[2].relation == "against"
      and close(level.response.damping[2].coefficient, 1.0)
      and press_delta > 0.0 and level_delta > 0.0
      and close(press_delta, 0.70 * level_delta, 1e-12))
low_tol = sl.ShallowTraits(tolerance=0.0)
advance_low = SS.axis_apply_event(
    event_state, param_mid, low_tol,
    sl.EventInput(type="contact.advance", step_size=0.5), action_points=80.0)
retreat_low = SS.axis_apply_event(
    event_state, param_mid, low_tol,
    sl.EventInput(type="contact.retreat", step_size=0.5), action_points=80.0)
check("低身心耐受：主动取用被阻尼，撤回收敛恒等",
      close(advance_low.response.damping[0].coefficient, 0.70)
      and close(retreat_low.response.damping[0].coefficient, 1.0))
unknown_res = SS.axis_apply_event(
    event_state, param_mid, sl.ShallowTraits.neutral(),
    sl.EventInput(type="未登记类型"), action_points=80.0)
check("未知事件类型回落 general 并记录警告",
      unknown_res.resolved.type_id == "general"
      and bool(unknown_res.resolved.warnings)
      and unknown_res.state == event_state)
custom_registry = {
    "contact.advance": sl.EventTypeSpec(
        "contact.advance", "接触推进", (1.0, 0.0, 0.0),
        category="daily", default_step=0.5,
        repeat_policy=sl.REPEAT_POLICY_ATTENUATE),
}
repeat_res = SS.axis_apply_event(
    event_state, param_mid, sl.ShallowTraits.neutral(),
    sl.EventInput(type="contact.advance"), action_points=80.0,
    prior_same_type_count=3, registry=custom_registry)
check("重复倍率只降有效步长、不改方向",
      repeat_res.resolved.repeat_count == 4
      and close(repeat_res.resolved.repeat_ratio, 0.75)
      and close(repeat_res.resolved.effective_step, 0.375)
      and repeat_res.response.effect == (1.0, 0.0, 0.0)
      and all(d.coefficient == 1.0 for d in repeat_res.response.damping))

# ---------------- 4c. AP 消耗接身心耐受系数 ----------------


def _snap(personality, action_points=20):
    return CharacterSnapshot(
        giantess_id="g", name="t", action_points=action_points,
        personality=personality)


neutral_ap = _snap(None, 20)
ok = SS.consume_action_points(neutral_ap, 7)
check("AP 消耗中性（无性格）与原值一致",
      ok and neutral_ap.action_points == 13)
default_ap = _snap(neutral_p, 20)
ok = SS.consume_action_points(default_ap, 8)
check("AP 消耗中性角色卡默认值与原值一致",
      ok and default_ap.action_points == 12)
high_tol_p = Personality(name="h", init_intrusion=1.0, depth_intrusion=0.0,
                         init_destruction=1.0, depth_destruction=0.0,
                         sensitivity=0.0, tolerance=1.0)
high_tol_ap = _snap(high_tol_p, 20)
ok = SS.consume_action_points(high_tol_ap, 8)
check("高身心耐受 AP 成本 ×0.75（8 → 6）",
      ok and high_tol_ap.action_points == 14)
low_tol_p = Personality(name="l", init_intrusion=1.0, depth_intrusion=0.0,
                        init_destruction=1.0, depth_destruction=0.0,
                        sensitivity=0.0, tolerance=0.0)
low_tol_ap = _snap(low_tol_p, 20)
ok = SS.consume_action_points(low_tol_ap, 8)
check("低身心耐受 AP 成本 ×1.25（8 → 10）",
      ok and low_tol_ap.action_points == 10)
tight_fail = _snap(high_tol_p, 5)
check("余额判定按有效成本：5 < 6 失败且不扣点",
      not SS.consume_action_points(tight_fail, 8)
      and tight_fail.action_points == 5)
tight_pass = _snap(high_tol_p, 7)
check("余额判定按有效成本：7 ≥ 6 成功并扣 6",
      SS.consume_action_points(tight_pass, 8)
      and tight_pass.action_points == 1)
zero_cost_ap = _snap(high_tol_p, 3)
check("0 成本保持不扣点",
      SS.consume_action_points(zero_cost_ap, 0)
      and zero_cost_ap.action_points == 3)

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
    "StateService.axis_apply_event",
    "StateService.axis_settle_idle",
    "StateService.axis_derived_destruction",
]
registered = {entry["key"]: entry for entry in rt.catalog()}
all_infra = all(registered[k]["layer"] == "infra" for k in new_keys)
check("六个新 key 均为 infra 层且已注册", all_infra)

try:
    # 用默认实现自身注册覆盖：验证签名校验与 resolve 链路对门面可用
    for key in new_keys:
        rt.override(key, rt.default(key))
    covered = all(rt.resolve(key) is not None for key in new_keys)
    check("六个新 key 覆盖注册后 resolve 命中", covered)

    # 覆盖实现确实被调用：拦截 axis_initial_state 返回固定状态
    sentinel = am.AxisState((4.0, 4.0, 4.0))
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
