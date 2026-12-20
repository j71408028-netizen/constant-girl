# -*- coding: utf-8 -*-
"""报告槽位三轴事件闭环自检（工作包 B2）。

用法：``python tests/check_report_axis_events.py``
只跑选取元数据、纯数值与运行态字典，不建窗口、不联网、不写 data/。

覆盖：选中条目元数据（type/rating/step）与 rating 不进资格过滤、三轴事件链、
日志字段与位移可复算、同类型历史次数与重复策略、exclusive 轴锁、
环境因子/伤亡按原条目文本与派生破坏结算、展示替换前数值不变性。
"""

import copy
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core import shallow_layer as sl  # noqa: E402
from core.logic import compute_casualty, compute_environment_factor  # noqa: E402
from core.models import CharacterSnapshot, Personality  # noqa: E402
from services.exploration import report_events as re  # noqa: E402
from services.exploration.quips import (  # noqa: E402
    QuipSelection, _quip_candidates, select_quip_selection,
    select_quip_with_budget,
)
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


def vec_close(a, b, tol=1e-12):
    return len(a) == len(b) and all(close(x, y, tol) for x, y in zip(a, b))


def runtime(coords=(2.5, 2.5, 2.5), params=None, traits=None, log=(), ap=50.0):
    return re.ReportAxisRuntime(
        state=am.AxisState(tuple(coords)),
        params=params or am.AxisParams(),
        traits=traits or sl.ShallowTraits.neutral(),
        event_log=tuple(log), action_points=ap)


def selection(text="她抬脚越过街区。", style="events",
              event_type="contact.advance", rating="general",
              step=0.5, coord=(2, 2)):
    return QuipSelection(text=text, style=style, type=event_type,
                         rating=rating, coord=coord, step=step,
                         base_step=step)


def pool(rating="general", event_type="contact.advance", step=0.5,
         text="她抬脚越过街区。"):
    return {"small": {(2, 2): [{
        "text": text, "style": "events", "step": step,
        "type": event_type, "rating": rating,
    }]}}


# ---------------- 1. 选中条目元数据与旧接口不变 ----------------

_candidates_pool = pool()
sel_new, new_actual, new_base = select_quip_selection(
    "small", 2.0, 2.0, copy.deepcopy(_candidates_pool), set(), 0.0, 0.0)
random.seed(7)
sel_a = select_quip_selection(
    "small", 2.0, 2.0, copy.deepcopy(_candidates_pool), set(), 0.0, 0.0)
random.seed(7)
sel_b = select_quip_with_budget(
    "small", 2.0, 2.0, copy.deepcopy(_candidates_pool), set(), 0.0, 0.0)
check("select_quip_selection 返回条目对象并携带 type/rating/step",
      isinstance(sel_new, QuipSelection)
      and sel_new.type == "contact.advance" and sel_new.rating == "general"
      and sel_new.step == 0.5 and sel_new.base_step == 0.5
      and new_actual == 0.5 and new_base == 0.5)
check("旧 6 元组接口与新接口逐项一致（同种子）",
      sel_a[0].text == sel_b[0] and sel_a[0].style == sel_b[1]
      and sel_a[0].coord == sel_b[2] and sel_a[0].step == sel_b[3]
      and sel_a[1] == sel_b[4] and sel_a[2] == sel_b[5])
check("未选到条目时两接口均不推进累计预算",
      select_quip_selection("small", 2.0, 2.0, {}, set(), 1.5, 2.5)
      == (None, 1.5, 2.5)
      and select_quip_with_budget("small", 2.0, 2.0, {}, set(), 1.5, 2.5)
      == (None, None, None, 0.0, 1.5, 2.5))
_missing_meta = {"small": {(2, 2): [{"text": "缺列条目", "style": "events", "step": 0.3}]}}
sel_missing, _, _ = select_quip_selection(
    "small", 2.0, 2.0, _missing_meta, set(), 0.0, 0.0)
check("缺 type/rating 元数据按 general 补齐",
      sel_missing.type == "general" and sel_missing.rating == "general")

_general_pool = pool(rating="general")
_adult_pool = pool(rating="adult")
_cand_general = _quip_candidates(
    "small", 2.0, 2.0, _general_pool, set(), None, 0.0, None, None, None)
_cand_adult = _quip_candidates(
    "small", 2.0, 2.0, _adult_pool, set(), None, 0.0, None, None, None)
sel_adult_only, _, _ = select_quip_selection(
    "small", 2.0, 2.0, copy.deepcopy(_adult_pool), set(), 0.0, 0.0)
check("rating 不参与候选资格过滤（adult 条目不因分级被筛掉）",
      len(_cand_general) == len(_cand_adult) == 1
      and sel_adult_only.rating == "adult")

# ---------------- 2. 事件链与日志 ----------------

sel = selection(text="她抬脚越过城市街道。", event_type="contact.advance",
                rating="general", step=0.5)
rt0 = runtime()
out = re.apply_report_slot_event(
    rt0, sel, 1000.0, at="2026-12-20T04:00:00")
log = out.log_entry
check("事件日志字段来自 log_fields 并带规则/来源/时间戳",
      log["event_type"] == "contact.advance"
      and log["source"] == "report" and log["rule"] == "report.quip"
      and log["at"] == "2026-12-20T04:00:00"
      and log["requested_type"] == "contact.advance"
      and log["step_size"] == 0.5
      and {"shallow_effect", "applied_effect", "coordinates_before",
           "coordinates_after"} <= set(log))
check("坐标由接触推进、其余轴不动",
      out.coordinates_before == (2.5, 2.5, 2.5)
      and out.coordinates_after[0] > 2.5
      and vec_close(out.coordinates_after[1:], (2.5, 2.5)))
check("槽位元数据透传 type/rating/坐标/步进",
      out.slot_fields["type"] == "contact.advance"
      and out.slot_fields["event_type"] == "contact.advance"
      and out.slot_fields["rating"] == "general"
      and out.slot_fields["axis_coordinates"]
      == out.coordinates_after
      and out.slot_fields["axis_coordinates_before"]
      == out.coordinates_before
      and out.slot_fields["rule"] == "report.quip")
check("运行态推进且原运行态不被修改（不可变快照）",
      out.runtime.state.coordinates == out.coordinates_after
      and len(out.runtime.event_log) == 1
      and rt0.state.coordinates == (2.5, 2.5, 2.5)
      and rt0.event_log == ())
try:
    json.dumps(log)
    jsonable = True
except (TypeError, ValueError):
    jsonable = False
check("事件日志可 JSON 序列化（供落盘与回放）", jsonable)

# 日志位移复算：coordinates_before + effective_step * applied_effect * 余量
_replay = []
for i, (coord, amount) in enumerate(zip(
        log["coordinates_before"], log["applied_effect"])):
    if abs(amount) < 1e-12:
        _replay.append(coord)
        continue
    if amount > 0:
        m = min(1.0, max(0.0, (am.MAX_COORDINATE - coord) / am.EDGE_MARGIN))
    else:
        m = min(1.0, max(0.0, (coord - am.MIN_COORDINATE) / am.EDGE_MARGIN))
    step = max(-am.MAX_STEP_DISPLACEMENT, min(
        am.MAX_STEP_DISPLACEMENT, log["effective_step"] * amount * m))
    _replay.append(max(am.MIN_COORDINATE,
                       min(am.MAX_COORDINATE, coord + step)))
check("日志位移按贴边余量与单步上限可复算",
      vec_close(tuple(_replay), log["coordinates_after"]))

# ---------------- 3. 同类型历史次数与重复策略 ----------------

out2 = re.apply_report_slot_event(
    out.runtime, sel, 1000.0, at="2026-12-20T04:30:00")
check("第二次同类型：历史次数从日志派生、默认策略不改有效步长",
      out2.prior_same_type_count == 1
      and out2.result.resolved.repeat_count == 2
      and out2.result.resolved.repeat_ratio == 1.0
      and close(out2.result.resolved.effective_step, 0.5)
      and out2.slot_fields["repeat_count"] == 2)
out_window = re.apply_report_slot_event(
    out2.runtime, sel, 1000.0, at="2026-12-21T05:00:00")
check("24h 窗口外不再计入同类型历史次数",
      out_window.prior_same_type_count == 0
      and out_window.result.resolved.repeat_count == 1)
out_related = re.apply_report_slot_event(
    out2.runtime, selection(event_type="exposure.reveal"), 1000.0,
    at="2026-12-20T04:35:00")
check("不同类型互不计数",
      out_related.prior_same_type_count == 0
      and out_related.result.resolved.repeat_count == 1)

_registry = {
    "general": sl.EVENT_TYPES["general"],
    "contact.advance": sl.EventTypeSpec(
        "contact.advance", "接触推进", (1.0, 0.0, 0.0),
        category="daily", default_step=0.5,
        repeat_policy=sl.REPEAT_POLICY_ATTENUATE),
}
_prior_log = [
    {"event_type": "contact.advance", "at": "2026-12-20T03:00:00"},
    {"event_type": "contact.advance", "at": "2026-12-20T03:10:00"},
    {"event_type": "contact.advance", "at": "2026-12-20T03:20:00"},
]
out_repeat = re.apply_report_slot_event(
    runtime(log=_prior_log), sel, 1000.0, at="2026-12-20T04:00:00",
    registry=_registry)
check("重复策略只降有效步长、不改方向与槽位步进",
      out_repeat.prior_same_type_count == 3
      and close(out_repeat.result.resolved.repeat_ratio, 0.75)
      and close(out_repeat.result.resolved.effective_step, 0.375)
      and close(out_repeat.result.resolved.base_effect[0], 1.0)
      and out_repeat.slot_fields["event_step"] == 0.5
      and close(out_repeat.slot_fields["effective_step"], 0.375)
      and out_repeat.step == 0.5)

# ---------------- 4. 未登记类型 / exclusive 轴锁 / 中性恒等 ----------------

out_unknown = re.apply_report_slot_event(
    runtime(), selection(text="滑过街道", event_type="未登记.type"),
    1000.0, at="2026-12-20T04:00:00")
check("未登记类型按 general 零方向并保留警告",
      out_unknown.result.resolved.type_id == "general"
      and out_unknown.result.resolved.requested_type == "未登记.type"
      and out_unknown.coordinates_after == out_unknown.coordinates_before
      and out_unknown.slot_fields["type"] == "未登记.type"
      and out_unknown.slot_fields["event_type"] == "general"
      and bool(out_unknown.slot_fields["warnings"])
      and bool(out_unknown.log_entry["warnings"]))

_excl_registry = {
    "general": sl.EVENT_TYPES["general"],
    "probe.lock": sl.EventTypeSpec(
        "probe.lock", "锁定单轴", (0.5, 0.5, 0.0),
        default_mode=am.MODE_EXCLUSIVE,
        allowed_axes=(True, False, False), default_step=0.5),
}
out_excl = re.apply_report_slot_event(
    runtime(), selection(text="只推接触", event_type="probe.lock"),
    1000.0, at="2026-12-20T04:00:00", registry=_excl_registry)
out_natural = re.apply_report_slot_event(
    runtime(), selection(text="双轴推进", event_type="intimacy.advance"),
    1000.0, at="2026-12-20T04:00:00")
check("exclusive 仅由类型表声明锁定：允许轴外坐标不动",
      out_excl.coordinates_after[0] > 2.5
      and vec_close(out_excl.coordinates_after[1:], (2.5, 2.5))
      and out_excl.log_entry["mode"] == am.MODE_EXCLUSIVE
      and out_excl.log_entry["allowed_axes"] == (True, False, False))
check("natural 类型不受轴锁限制（多轴位移同时发生）",
      out_natural.coordinates_after[0] > 2.5
      and out_natural.coordinates_after[1] > 2.5
      and out_natural.coordinates_after[2] == 2.5)
check("中性日常性格不引入额外偏转（逐轴阻尼恒为 1）",
      all(close(c, 1.0, 1e-12) for c in log["shallow_damping"])
      and log["shallow_cap_applied"] is False
      and vec_close(out.result.response.effect,
                    out.result.direction.applied_effect))

low_tol = sl.ShallowTraits(tolerance=0.0)
out_damped = re.apply_report_slot_event(
    runtime(traits=low_tol), selection(event_type="contact.advance"),
    1000.0, at="2026-12-20T04:00:00")
out_neutral = re.apply_report_slot_event(
    runtime(), selection(event_type="contact.advance"),
    1000.0, at="2026-12-20T04:00:00")
check("低身心耐受下主动接触被阻尼但不归零",
      close(out_damped.result.response.damping[0].coefficient, 0.70)
      and out_damped.coordinates_after[0] > 2.5
      and out_damped.coordinates_after[0] < out_neutral.coordinates_after[0])

# ---------------- 5. 展示替换前的数值口径（rating 隔离） ----------------

_text = "她迈步穿过城市街道。"
random.seed(2026)
out_general = re.apply_report_slot_event(
    runtime(), selection(text=_text, rating="general"),
    500.0, at="2026-12-20T04:00:00")
random.seed(2026)
out_adult = re.apply_report_slot_event(
    runtime(), selection(text=_text, rating="adult"),
    500.0, at="2026-12-20T04:00:00")
check("rating 只随槽位携带：坐标/日志/环境/伤亡逐位一致",
      out_general.coordinates_after == out_adult.coordinates_after
      and out_general.derived_destruction
      == out_adult.derived_destruction
      and out_general.environment_factor == out_adult.environment_factor
      and out_general.casualty_increase == out_adult.casualty_increase
      and out_general.step == out_adult.step
      and out_general.log_entry == out_adult.log_entry
      and out_general.slot_fields["rating"] == "general"
      and out_adult.slot_fields["rating"] == "adult")

random.seed(99)
expected_env = compute_environment_factor(_text)
random.seed(99)
out_values = re.apply_report_slot_event(
    runtime(), selection(text=_text, step=0.6), 500.0,
    at="2026-12-20T04:00:00")
expected_casualty = compute_casualty(
    500.0, 0.6, out_values.derived_destruction, _text, expected_env)
check("环境因子与伤亡按选中原文/步进与派生破坏结算",
      close(out_values.environment_factor, expected_env)
      and close(out_values.step, 0.6)
      and close(out_values.casualty_increase, expected_casualty)
      and close(out_values.derived_destruction,
                SS.axis_derived_destruction(
                    out_values.coordinates_after, am.AxisParams()))
      and out_values.slot_fields["derived_destruction"]
      == out_values.derived_destruction
      and out_values.slot_fields["step"] == out_values.step
      and out_values.slot_fields["environment_factor"]
      == out_values.environment_factor
      and out_values.slot_fields["casualty_increase"]
      == out_values.casualty_increase)

out_fallback = re.apply_report_slot_event(
    runtime(), selection(text="", step=0.0), 500.0,
    at="2026-12-20T04:00:00")
out_no_step = re.apply_report_slot_event(
    runtime(), selection(text="", step=None), 500.0,
    at="2026-12-20T04:00:00")
check("空文本/零步进走报告兜底常数（0.3 / 0.05）",
      out_fallback.environment_factor == 0.3
      and out_fallback.step == 0.05
      and close(out_fallback.slot_fields["event_step"],
                sl.STEP_SIZE_MIN)
      and out_no_step.step == 0.05
      and out_no_step.slot_fields["event_step"] == 0.5)

# ---------------- 6. 运行态恢复与 AP 闭环 ----------------

_legacy = CharacterSnapshot(giantess_id="old", name="旧档")
check("未迁移三轴字段的快照返回 None",
      re.ReportAxisRuntime.from_snapshot(_legacy) is None)

_person = Personality(
    name="t", init_intrusion=2.0, depth_intrusion=0.0,
    init_destruction=3.0, depth_destruction=0.0,
    sensitivity=-1.5, gravity=2.0, skip_base_prob=4.0,
    tolerance=1.0, public_restraint=0.7, interpersonal_need=0.3)
_params = am.AxisParams(baseline=(1.0, None, 4.0),
                        inbound_feedback_gain=-1.5,
                        outbound_feedback_gain=-2.0)
_snap = CharacterSnapshot(
    giantess_id="rt", name="恢复", personality=_person,
    action_points=20, axis_coordinates=(1.5, 2.0, 3.0),
    axis_params=am.params_to_snapshot(_params),
    axis_event_log=[{"event_type": "contact.advance",
                     "at": "2026-12-20T03:00:00"}])
_restored = re.ReportAxisRuntime.from_snapshot(_snap)
check("从快照恢复运行态（坐标/参数/特质/日志/AP）",
      _restored is not None
      and _restored.state.coordinates == (1.5, 2.0, 3.0)
      and _restored.params == _params
      and _restored.traits.tolerance == 1.0
      and _restored.traits.public_restraint == 0.7
      and _restored.traits.interpersonal_need == 0.3
      and _restored.traits.trait_anchor == 4.0
      and len(_restored.event_log) == 1
      and _restored.action_points == 20.0)

_res = re.apply_report_slot_event(
    _restored, selection(event_type="contact.advance"), 500.0,
    at="2026-12-20T04:00:00")
check("事件日志记录步前 AP（第三驱动用）",
      _res.log_entry["action_points"] == 20.0)
_ap_snap = CharacterSnapshot(
    giantess_id="ap", name="扣点", personality=_person, action_points=20)
_ok = SS.consume_action_points(_ap_snap, 10)
check("报告 AP 成本走身心耐受有效成本（高耐受 10 → 8）",
      _ok and _ap_snap.action_points == 12)

# ---------------- 7. 多槽位连续性与评分隔离 ----------------

_seq = runtime()
_sel1 = selection(text="第一段", event_type="contact.advance", step=0.5)
_sel2 = selection(text="第二段", event_type="exposure.reveal", step=0.4)
_seq1 = re.apply_report_slot_event(
    _seq, _sel1, 500.0, at="2026-12-20T04:00:00")
_seq2 = re.apply_report_slot_event(
    _seq1.runtime, _sel2, 500.0, at="2026-12-20T04:05:00")
check("多槽位连续推进：坐标衔接、日志按序累积",
      _seq2.coordinates_before == _seq1.coordinates_after
      and len(_seq2.runtime.event_log) == 2
      and _seq2.runtime.event_log[0] == _seq1.log_entry
      and _seq2.runtime.event_log[1] == _seq2.log_entry
      and _seq2.coordinates_after != _seq2.coordinates_before
      and _seq2.coordinates_after[1] > _seq1.coordinates_after[1])

print(f"\n报告槽位三轴事件自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "；".join(failures))
    sys.exit(1)
