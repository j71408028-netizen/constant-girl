# -*- coding: utf-8 -*-
"""三轴运行态字段与旧档迁移自检（工作包 B1）。

用法：``python tests/check_axis_runtime.py``
只跑纯数值、字典与角色卡构造，不建窗口、不联网、不写 data/。

覆盖：CharacterSnapshot 新字段形状、参数快照往返、旧档映射口径、
事件日志落盘字段与按时间/类型派生的重复计数、旧两轴字段保留与中性恒等。
"""

import datetime
import json
import os
import sys
from dataclasses import asdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core import shallow_layer as sl  # noqa: E402
from core.models import CharacterSnapshot, EvolutionRecord, Personality  # noqa: E402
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


def personality(name="t", **kwargs):
    values = {
        "name": name, "init_intrusion": 2.0, "depth_intrusion": 0.0,
        "init_destruction": 3.0, "depth_destruction": 0.0,
        "sensitivity": 0.0,
    }
    values.update(kwargs)
    return Personality(**values)


def evolution(intrusion, destruction):
    return EvolutionRecord(changed_at="2026-12-20T00:00:00", step=0.0,
                           intrusion=intrusion, destruction=destruction,
                           casualties=0.0)


# ---------------- 1. 运行态字段形状与旧档兼容 ----------------

fresh = CharacterSnapshot(giantess_id="new", name="新档")
check("新角色三轴字段为空、旧两轴字段保留",
      fresh.axis_coordinates is None and fresh.axis_params is None
      and fresh.axis_event_log == []
      and hasattr(fresh, "depth_intrusion")
      and hasattr(fresh, "depth_destruction"))

legacy_dict = {"giantess_id": "old", "name": "旧档"}
legacy = CharacterSnapshot.from_dict(legacy_dict)
check("旧档缺三轴字段时保持空、不误判迁移",
      legacy.axis_coordinates is None and legacy.axis_params is None
      and legacy.axis_event_log == [])

dirty = CharacterSnapshot.from_dict({
    "giantess_id": "dirty", "name": "脏档",
    "axis_coordinates": [1.5, 2.5],
    "axis_params": ["not", "a", "dict"],
    "axis_event_log": [{"event_type": "general"}, "坏条目", 42],
})
check("读档归一化：坐标长度不符丢弃、参数非字典丢弃、日志保留字典条目",
      dirty.axis_coordinates is None and dirty.axis_params is None
      and len(dirty.axis_event_log) == 1)

jsoned = json.loads(json.dumps(asdict(CharacterSnapshot(
    giantess_id="rt", name="往返",
    axis_coordinates=(1.0, 2.0, 3.0),
    axis_params={"baseline": [1.0, None, 3.0]},
    axis_event_log=[{"event_type": "contact.advance", "at": "x"}]))))
roundtrip = CharacterSnapshot.from_dict(jsoned)
check("三轴字段经 asdict → JSON → from_dict 往返",
      roundtrip.axis_coordinates == (1.0, 2.0, 3.0)
      and roundtrip.axis_params["baseline"] == [1.0, None, 3.0]
      and len(roundtrip.axis_event_log) == 1)

# ---------------- 2. 参数快照往返 ----------------

p = personality(
    "t", sensitivity=-1.5, gravity=2.0, skip_base_prob=4.0,
    baseline_c=1.0, baseline_e=None, baseline_r=4.0,
    r_in=-0.8, r_out=0.6, gamma=0.3, explore_depth=-0.2)
params = am.AxisParams(
    baseline=(1.0, None, 4.0),
    inbound_feedback_gain=-0.8, outbound_feedback_gain=0.6,
    action_point_strength=0.3,
    rhc=am.RhcParams(alpha_a=-0.2))
snapshot = am.params_to_snapshot(params)
check("参数快照可 JSON 化、含嵌套 rhc 与未定基线",
      isinstance(snapshot, dict) and snapshot["baseline"] == (1.0, None, 4.0)
      and snapshot["rhc"]["alpha_a"] == -0.2
      and json.loads(json.dumps(snapshot))["baseline"][1] is None)
restored = am.params_from_snapshot(json.loads(json.dumps(snapshot)))
check("参数快照往返逐项一致",
      restored.baseline == (1.0, None, 4.0)
      and close(restored.inbound_feedback_gain, -0.8)
      and close(restored.outbound_feedback_gain, 0.6)
      and close(restored.action_point_strength, 0.3)
      and close(restored.rhc.alpha_a, -0.2))
check("缺字段快照按内核默认补齐",
      am.params_from_snapshot({}) == am.AxisParams())
check("脏值快照不抛异常、坏基线按未定、坏数值按默认兜底",
      am.params_from_snapshot({
          "baseline": [1.0, "bad", 4.0],
          "inbound_feedback_gain": "x",
          "rhc": {"alpha_a": float("nan"), "abs_torque": True, "chir": "weird"},
      }).baseline == (1.0, None, 4.0)
      and close(am.params_from_snapshot({
          "inbound_feedback_gain": "x",
      }).inbound_feedback_gain, am.AxisParams().inbound_feedback_gain)
      and am.params_from_snapshot({"rhc": {"abs_torque": True}}).rhc.abs_torque
      and am.params_from_snapshot({"rhc": {"chir": "weird"}}).rhc.chir
      == am.CHIRAL_FIXED)

# ---------------- 3. 旧档映射口径 ----------------

old_personality = personality("旧档", sensitivity=-1.5, gravity=2.0)
evolved = CharacterSnapshot(
    giantess_id="e", name="演化", personality=old_personality,
    evolution=[evolution(1.5, 2.5)])
runtime = SS.axis_runtime_from_legacy(evolved)
check("旧档坐标：接触=示人=旧介入度、俯视=旧破坏性",
      runtime["axis_coordinates"] == (1.5, 1.5, 2.5))
check("旧档坐标 0 值清洗为中性 2.5",
      SS.axis_runtime_from_legacy(CharacterSnapshot(
          giantess_id="z", name="零"))["axis_coordinates"]
      == (2.5, 2.5, 2.5))
check("旧档参数快照：旧潜质作基线、r_in=敏感值、r_out=−重力、γ=0、深度=0",
      runtime["axis_params"]["baseline"] == (2.0, 2.0, 3.0)
      and close(runtime["axis_params"]["inbound_feedback_gain"], -1.5)
      and close(runtime["axis_params"]["outbound_feedback_gain"], -2.0)
      and runtime["axis_params"]["action_point_strength"] == 0.0
      and runtime["axis_params"]["rhc"]["alpha_a"] == 0.0
      and runtime["axis_event_log"] == [])
zero_p = personality("zero", init_intrusion=0.0, init_destruction=0.0)
check("旧潜质 0 → 未定基线 None",
      SS.axis_runtime_from_legacy(CharacterSnapshot(
          giantess_id="zp", name="零潜质", personality=zero_p,
          evolution=[evolution(1.0, 1.0)]))[
              "axis_params"]["baseline"] == (None, None, None))
check("迁移只算不写：旧两轴字段与演化表未被改写",
      evolved.axis_coordinates is None
      and evolved.axis_params is None
      and evolved.intrusion == 1.5 and evolved.destruction == 2.5
      and len(evolved.evolution) == 1)

# ---------------- 4. 事件日志字段与重复计数 ----------------

result = SS.axis_apply_event(
    am.AxisState((2.5, 2.5, 2.5)),
    am.AxisParams(),
    sl.traits_from_personality(None),
    sl.EventInput(type="contact.advance", source="report", rule="report.quip"))
entry = SS.axis_log_entry(result, at="2026-12-20T04:00:00")
required = {
    "event_type", "step_size", "effective_step", "repeat_count",
    "repeat_ratio", "base_effect", "shallow_damping", "shallow_effect",
    "applied_effect", "coordinates_before", "coordinates_after",
    "action_points", "rule", "at",
}
check("日志条目由 log_fields() 合成并补时间戳",
      required <= set(entry)
      and entry["event_type"] == "contact.advance"
      and entry["rule"] == "report.quip"
      and entry["at"] == "2026-12-20T04:00:00")
check("日志条目字段与 ShallowEventResult.log_fields() 逐项一致",
      all(entry[k] == v for k, v in result.log_fields().items()))
check("日志缺省时间戳为当前时间（可解析）",
      datetime.datetime.fromisoformat(SS.axis_log_entry(result)["at"])
      is not None)

log = [
    {"event_type": "contact.advance", "at": "2026-12-20T03:00:00"},
    {"event_type": "contact.advance", "at": "2026-12-20T03:30:00"},
    {"event_type": "regard.press", "at": "2026-12-20T03:45:00"},
    {"event_type": "contact.advance", "at": "2026-12-19T03:00:00"},  # 窗外
    {"event_type": "contact.advance", "at": "坏时间"},
    {"at": "2026-12-20T03:50:00"},                                    # 无类型
    "坏条目",
]
check("重复计数：只数窗口内同类型、纯派生无隐藏状态",
      SS.axis_prior_same_type_count(
          log, "contact.advance", at="2026-12-20T04:00:00") == 2)
check("重复计数：窗口端点含端点、24h 默认",
      SS.axis_prior_same_type_count(
          [{"event_type": "general", "at": "2026-12-19T04:00:00"},
           {"event_type": "general", "at": "2026-12-19T03:59:59"}],
          "general", at="2026-12-20T04:00:00") == 1)
check("重复计数：带时区与朴素时间混用不抛异常",
      SS.axis_prior_same_type_count(
          [{"event_type": "general", "at": "2026-12-20T11:30:00+08:00"}],
          "general", at="2026-12-20T04:00:00") == 1)
bad_window = False
try:
    SS.axis_prior_same_type_count(log, "general", window_hours=0)
except ValueError:
    bad_window = True
check("重复计数：非法窗口拒绝", bad_window)

# ---------------- 5. 中性恒等 ----------------

neutral = sl.traits_from_personality(None)
no_repeat = SS.axis_apply_event(
    am.AxisState((2.5, 2.5, 2.5)), am.AxisParams(), neutral,
    sl.EventInput(type="contact.advance", source="report"))
counted = SS.axis_apply_event(
    am.AxisState((2.5, 2.5, 2.5)), am.AxisParams(), neutral,
    sl.EventInput(type="contact.advance", source="report"),
    prior_same_type_count=5)
check("策略初值全 none：历史次数不改动有效步长与坐标",
      counted.state == no_repeat.state
      and close(counted.resolved.effective_step, no_repeat.resolved.effective_step)
      and counted.resolved.repeat_ratio == 1.0)
check("历史次数只记入日志字段、不改变方向",
      counted.resolved.repeat_count == 6
      and counted.resolved.base_effect == no_repeat.resolved.base_effect)

print(f"\n三轴运行态自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "；".join(failures))
    sys.exit(1)
