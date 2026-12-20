# -*- coding: utf-8 -*-
"""示人锁状态服务、候选过滤缝隙与报告槽位接缝自检（阶段 1）。

用法：``python tests/check_exposure_lock_service.py``
只跑内存运行态与构造条目，不建窗口、不联网、不写 data/。

覆盖：日志派生锁状态、事件资格判据与已解锁/未登记回落、掷骰确定性、
候选 item_filter 对近邻直通与常规路径同时生效、rating 不参与判据、
报告槽位接缝默认不碰随机数且触发后随事件日志落盘。
"""

import copy
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core import shallow_layer as sl  # noqa: E402
from services import exposure_lock as el  # noqa: E402
from services.exploration import report_events as re  # noqa: E402
from services.exploration.quips import (  # noqa: E402
    QuipSelection, _quip_candidates, select_quip_selection,
    select_quip_with_budget,
)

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


def runtime(coords=(2.5, 2.5, 2.5), restraint=0.5, log=(), ap=50.0):
    return re.ReportAxisRuntime(
        state=am.AxisState(tuple(coords)),
        params=am.AxisParams(),
        traits=sl.ShallowTraits(public_restraint=restraint),
        event_log=tuple(log), action_points=ap)


def selection(event_type="exposure.reveal", text="她展示了自己。", step=0.5):
    return QuipSelection(
        text=text, style="events", type=event_type, rating="general",
        coord=(2, 2), step=step, base_step=step)


def mixed_pool():
    return {"small": {(2, 2): [
        {"text": "普通", "style": "events", "step": 0.5,
         "type": "general", "rating": "general"},
        {"text": "示人", "style": "events", "step": 0.5,
         "type": "exposure.reveal", "rating": "general"},
        {"text": "示人成人", "style": "events", "step": 0.5,
         "type": "exposure.reveal", "rating": "adult"},
    ]}}


def candidates(pool, item_filter=None):
    return _quip_candidates(
        "small", 2.0, 2.0, pool, set(), None, 0.0, None, None, None,
        item_filter=item_filter)


# ---------------- 1. 日志派生锁状态 ----------------

check("空日志与坏条目派生为未解锁零尝试",
      el.ExposureLockState.from_event_log(()) == el.ExposureLockState(False, 0)
      and el.ExposureLockState.from_event_log(None)
      == el.ExposureLockState(False, 0)
      and el.ExposureLockState.from_event_log(
          ("bad", {"event_type": "x"}, {"exposure_lock": "bad"})
      ) == el.ExposureLockState(False, 0))
_fail_log = [
    {"event_type": "a", "exposure_lock": {"unlocked": False}},
    {"event_type": "b"},
    {"event_type": "c", "exposure_lock": {"unlocked": False}},
]
check("连续失败 N 次派生出 attempts=N",
      el.ExposureLockState.from_event_log(_fail_log)
      == el.ExposureLockState(False, 2))
_success_then_fail = _fail_log + [
    {"exposure_lock": {"unlocked": True}},
    {"exposure_lock": {"unlocked": False}},
]
check("成功一次后解锁，之后的条目不再累积尝试次数",
      el.ExposureLockState.from_event_log(_success_then_fail)
      == el.ExposureLockState(True, 0))
_success_twice = [{"exposure_lock": {"unlocked": True}},
                  {"exposure_lock": {"unlocked": False}},
                  {"exposure_lock": {"unlocked": True}}]
check("最后一次成功仍保持已解锁",
      el.ExposureLockState.from_event_log(_success_twice).unlocked is True)
check("状态构造归一尝试次数与解锁布尔值",
      el.ExposureLockState(1, -3) == el.ExposureLockState(True, 0)
      and el.ExposureLockState(0, 4) == el.ExposureLockState(False, 4))

# ---------------- 2. 触发判据与事件资格 ----------------

_locked = el.ExposureLockState(False, 0)
_unlocked = el.ExposureLockState(True, 0)
check("未解锁时低观测不触发、高观测触发",
      not el.exposure_lock_triggered(_locked, 2.0, 1.6)
      and el.exposure_lock_triggered(_locked, 2.5, 1.6)
      and not el.exposure_lock_triggered(_unlocked, 4.5, 1.6))
check("大体型抬升观测后低内在示人也触发",
      not el.exposure_lock_triggered(_locked, 0.0, 1.6)
      and el.exposure_lock_triggered(_locked, 0.0, 1e8))

check("exposure.reveal 在未解锁高观测时被锁",
      el.is_event_locked("exposure.reveal", 3.0, 1.6, state=_locked))
check("低观测或已解锁时 exposure.reveal 放行",
      not el.is_event_locked("exposure.reveal", 2.0, 1.6, state=_locked)
      and not el.is_event_locked("exposure.reveal", 4.5, 1.6,
                                 state=_unlocked))
check("未标记类型、未知类型与空类型均不锁",
      not el.is_event_locked("contact.advance", 4.5, 1.6, state=_locked)
      and not el.is_event_locked("exposure.conceal", 4.5, 1.6,
                                 state=_locked)
      and not el.is_event_locked("not.registered", 4.5, 1.6, state=_locked)
      and not el.is_event_locked(None, 4.5, 1.6, state=_locked))
_custom_registry = {
    "custom.show": sl.EventTypeSpec(
        "custom.show", "自定义示人", (0.0, 1.0, 0.0),
        requires_exposure_unlock=True),
}
check("自定义登记表可标记其他类型，缺 general 时未知类型仍不锁",
      el.is_event_locked("custom.show", 3.0, 1.6, state=_locked,
                         registry=_custom_registry)
      and not el.is_event_locked("not.registered", 3.0, 1.6,
                                 state=_locked,
                                 registry=_custom_registry))
check("is_event_locked 签名不接收 rating",
      "rating" not in el.is_event_locked.__code__.co_varnames)

# ---------------- 3. 掷骰确定性 ----------------

_low_roll = el.roll_exposure_unlock(_locked, 0.25, 2.0, 1.6, 0.01)
check("低观测不触发：状态不变、无元数据、不记录投掷值",
      not _low_roll.triggered
      and _low_roll.state == _locked
      and _low_roll.metadata is None
      and _low_roll.roll is None
      and _low_roll.probability == 0.0
      and close(_low_roll.observed, 2.0))

_win = el.roll_exposure_unlock(_locked, 0.25, 3.0, 1.6, 0.499)
check("roll < P 时成功解锁并写入完整元数据",
      _win.triggered and _win.success
      and _win.state == el.ExposureLockState(True, 0)
      and _win.metadata == {
          "observed": 3.0, "attempts": 0, "probability": 0.5,
          "roll": 0.499, "unlocked": True})
_lose = el.roll_exposure_unlock(_locked, 0.25, 3.0, 1.6, 0.5)
check("roll == P 时严格失败并累加 attempts",
      _lose.triggered and not _lose.success
      and _lose.state == el.ExposureLockState(False, 1)
      and _lose.metadata == {
          "observed": 3.0, "attempts": 0, "probability": 0.5,
          "roll": 0.5, "unlocked": False})
_lose2 = el.roll_exposure_unlock(_lose.state, 0.35, 3.0, 1.6, 0.9)
check("失败后 attempts 抬升概率：0.3 → 0.6，失败再涨",
      close(_lose2.probability, 0.6)
      and _lose2.state == el.ExposureLockState(False, 2)
      and _lose2.metadata["attempts"] == 1)
_win_retry = el.roll_exposure_unlock(
    _lose2.state, 0.35, 3.0, 1.6, 0.89)
check("同一约束下第三次尝试阈值提高到 0.9 并成功",
      close(_win_retry.probability, 0.9)
      and _win_retry.success
      and _win_retry.state == el.ExposureLockState(True, 0))
_zero = el.roll_exposure_unlock(_locked, 0.5, 4.5, 1.6, 0.0)
check("P=0 时永不解锁（含 roll=0）",
      _zero.triggered and not _zero.success
      and _zero.state == el.ExposureLockState(False, 1))
_always = el.roll_exposure_unlock(_locked, 0.0, 4.5, 1.6, 0.999999)
check("P=1 时必成功",
      _always.triggered and _always.success
      and _always.state == el.ExposureLockState(True, 0))
_done = el.roll_exposure_unlock(_unlocked, 0.0, 4.5, 1.6, 0.0)
check("已解锁后不再触发掷骰",
      not _done.triggered and _done.metadata is None
      and _done.state == _unlocked and _done.roll is None)
try:
    el.roll_exposure_unlock(_locked, 0.25, 3.0, 1.6, float("nan"))
    _nan_rejected = False
except ValueError:
    _nan_rejected = True
try:
    el.roll_exposure_unlock(_locked, 0.25, 3.0, 1.6, "bad")
    _str_rejected = False
except ValueError:
    _str_rejected = True
check("非法 roll 被拒绝", _nan_rejected and _str_rejected)
try:
    json.dumps(_win.metadata)
    _meta_json = True
except (TypeError, ValueError):
    _meta_json = False
check("掷骰元数据可 JSON 序列化", _meta_json)

# ---------------- 4. 候选过滤缝隙 ----------------

def filter_locked(e, h, state=_locked):
    return lambda q: not el.is_event_locked(
        q.get("type"), e, h, state=state)


_high_filtered = candidates(mixed_pool(), filter_locked(3.0, 1.6))
check("未解锁高观测时只保留 general 条目，示人条目（含 adult）被筛掉",
      [q["text"] for _, q, _ in _high_filtered] == ["普通"])
_jsonable_adult = mixed_pool()
_jsonable_adult["small"][(2, 2)].append(
    {"text": "普通成人", "style": "events", "step": 0.5,
     "type": "general", "rating": "adult"})
_ortho = candidates(_jsonable_adult, filter_locked(3.0, 1.6))
check("rating 不参与判据：general 写法也锁、adult 的 general 条目保留",
      {q["text"] for _, q, _ in _ortho} == {"普通", "普通成人"})
check("解锁后所有条目放行",
      len(candidates(mixed_pool(),
                     filter_locked(3.0, 1.6, el.ExposureLockState(True, 0))))
      == 3)
check("低观测时所有条目放行",
      len(candidates(mixed_pool(), filter_locked(2.0, 1.6))) == 3)
check("体型抬升观测后同一内在示人触发过滤",
      len(candidates(mixed_pool(), filter_locked(2.0, 1e8))) == 1)

_blocked_pool = {"small": {(2, 2): [
    {"text": "示人甲", "style": "events", "step": 0.5,
     "type": "exposure.reveal", "rating": "general"},
    {"text": "示人乙", "style": "events", "step": 0.5,
     "type": "exposure.reveal", "rating": "general"},
]}}
_sel_none, _act_none, _base_none = select_quip_selection(
    "small", 2.0, 2.0, copy.deepcopy(_blocked_pool), set(), 1.5, 2.5,
    item_filter=filter_locked(3.0, 1.6))
_budget_none = select_quip_with_budget(
    "small", 2.0, 2.0, copy.deepcopy(_blocked_pool), set(), 1.5, 2.5,
    item_filter=filter_locked(3.0, 1.6))
_budget_pool_before = copy.deepcopy(_blocked_pool)
check("全部候选被锁时新接口不选、不推进预算",
      _sel_none is None and _act_none == 1.5 and _base_none == 2.5)
check("全部候选被锁时旧接口不选、不推进预算",
      _budget_none == (None, None, None, 0.0, 1.5, 2.5))
check("未选中时不修改候选池",
      _blocked_pool == _budget_pool_before)

_selected, _selected_actual, _ = select_quip_selection(
    "small", 2.0, 2.0, copy.deepcopy(mixed_pool()), set(), 0.0, 0.0,
    item_filter=filter_locked(3.0, 1.6))
_selected_budget = select_quip_with_budget(
    "small", 2.0, 2.0, copy.deepcopy(mixed_pool()), set(), 0.0, 0.0,
    item_filter=filter_locked(3.0, 1.6))
check("带预算接口同样只从放行条目里选",
      _selected is not None and _selected.text == "普通"
      and _selected_actual == 0.5
      and _selected_budget[0] == "普通")

_nearest_pool = {"small": {(2, 2): (
    [{"text": f"示人{i}", "style": "events", "step": 0.5,
      "type": "exposure.reveal", "rating": "general"} for i in range(20)]
    + [{"text": "近邻普通", "style": "events", "step": 0.5,
        "type": "general", "rating": "general"}]
)}}
_nearest_default = candidates(_nearest_pool)
_nearest_locked = candidates(_nearest_pool, filter_locked(3.0, 1.6))
_nearest_unlocked = candidates(
    _nearest_pool, filter_locked(3.0, 1.6, el.ExposureLockState(True, 0)))
check("近邻直通路径（>15 条）在未传入过滤时保持原有候选数",
      len(_nearest_default) == 21)
check("近邻直通路径同样应用 item_filter",
      [q["text"] for _, q, _ in _nearest_locked] == ["近邻普通"]
      and len(_nearest_unlocked) == 21)

random.seed(7)
_sel_default = select_quip_selection(
    "small", 2.0, 2.0, copy.deepcopy(mixed_pool()), set(), 0.0, 0.0)
_after_default = random.random()
random.seed(7)
_sel_filter_true = select_quip_selection(
    "small", 2.0, 2.0, copy.deepcopy(mixed_pool()), set(), 0.0, 0.0,
    item_filter=lambda q: True)
_after_true = random.random()
check("item_filter 缺省与恒真谓词逐位一致（不额外消费随机数）",
      _sel_default == _sel_filter_true
      and _after_default == _after_true)
random.seed(9)
_budget_default = select_quip_with_budget(
    "small", 2.0, 2.0, copy.deepcopy(mixed_pool()), set(), 0.0, 0.0)
_after_budget_default = random.random()
random.seed(9)
_budget_true = select_quip_with_budget(
    "small", 2.0, 2.0, copy.deepcopy(mixed_pool()), set(), 0.0, 0.0,
    item_filter=lambda q: True)
_after_budget_true = random.random()
check("旧 6 元组接口缺省与恒真谓词逐位一致",
      _budget_default == _budget_true
      and _after_budget_default == _after_budget_true)

# ---------------- 5. 报告槽位接缝 ----------------

random.seed(42)
random.random()
_expected_rng_2 = random.random()
random.seed(42)
_rt_plain = runtime(coords=(3.5, 3.5, 3.5), restraint=0.25)
_out_plain = re.apply_report_slot_event(
    _rt_plain, selection(), 100.0, at="2026-12-20T05:00:00")
_after_plain = random.random()
check("lock_state 缺省时只消费既有环境因子的一次随机数、不写 exposure_lock",
      _after_plain == _expected_rng_2
      and "exposure_lock" not in _out_plain.log_entry
      and _out_plain.exposure_lock is None)

random.seed(42)
_expected_empty_rng = random.random()
random.seed(42)
_out_empty_text = re.apply_report_slot_event(
    runtime(coords=(3.5, 3.5, 3.5), restraint=0.25),
    selection(text=""), 100.0, at="2026-12-20T05:00:00")
_after_empty_text = random.random()
check("无文本且 lock_state 缺省时零随机消费",
      _after_empty_text == _expected_empty_rng
      and "exposure_lock" not in _out_empty_text.log_entry
      and _out_empty_text.exposure_lock is None)

random.seed(42)
_rt_low = runtime(coords=(3.5, 0.0, 3.5), restraint=0.25)
_out_low = re.apply_report_slot_event(
    _rt_low, selection(event_type="contact.advance", text=""), 1.6,
    at="2026-12-20T05:00:00", lock_state=_locked, roll=None)
_after_low = random.random()
check("传入 lock_state 但低观测未触发时不消费随机数、不写子字典",
      _after_low == _expected_empty_rng
      and _out_low.exposure_lock == _locked
      and "exposure_lock" not in _out_low.log_entry
      and _out_low.coordinates_after[1] < 2.5)

_rt_win = runtime(coords=(3.5, 3.5, 3.5), restraint=0.25)
_out_win = re.apply_report_slot_event(
    _rt_win, selection(), 100.0, at="2026-12-20T05:00:00",
    lock_state=_locked, roll=0.1)
_meta_win = _out_win.log_entry.get("exposure_lock")
check("触发且 roll<P 时日志写入 exposure_lock 并返回解锁状态",
      _out_win.exposure_lock == el.ExposureLockState(True, 0)
      and isinstance(_meta_win, dict)
      and _meta_win["probability"] == 0.5
      and _meta_win["roll"] == 0.1
      and _meta_win["unlocked"] is True
      and _meta_win["attempts"] == 0
      and close(_meta_win["observed"],
                sl.exposure_observed(
                    _out_win.coordinates_after[1], 100.0)))
check("返回新运行态带日志且原运行态不变",
      _out_win.runtime.event_log[-1] is _out_win.log_entry
      and len(_out_win.runtime.event_log) == 1
      and _rt_win.event_log == ())
try:
    json.dumps(_out_win.runtime.event_log)
    _log_json = True
except (TypeError, ValueError):
    _log_json = False
check("带锁元数据的事件日志可 JSON 序列化并被派生函数还原",
      _log_json
      and el.ExposureLockState.from_event_log(
          json.loads(json.dumps(_out_win.runtime.event_log)))
      == _out_win.exposure_lock)

_rt_fail1 = runtime(coords=(3.5, 3.5, 3.5), restraint=0.35)
_out_fail1 = re.apply_report_slot_event(
    _rt_fail1, selection(), 100.0, at="2026-12-20T05:00:00",
    lock_state=_locked, roll=0.9)
_out_fail2 = re.apply_report_slot_event(
    _out_fail1.runtime, selection(), 100.0, at="2026-12-20T05:01:00",
    lock_state=_out_fail1.exposure_lock, roll=0.5)
check("跨槽位连续失败累积 attempts，成功后在日志派生中归零",
      _out_fail1.exposure_lock == el.ExposureLockState(False, 1)
      and _out_fail1.log_entry["exposure_lock"]["attempts"] == 0
      and _out_fail2.exposure_lock == el.ExposureLockState(True, 0)
      and close(_out_fail2.log_entry["exposure_lock"]["probability"], 0.6)
      and el.ExposureLockState.from_event_log(_out_fail2.runtime.event_log)
      == el.ExposureLockState(True, 0))

_rt_after_done = _out_fail2.runtime
random.seed(11)
_expected_done_rng = random.random()
random.seed(11)
_out_done = re.apply_report_slot_event(
    _rt_after_done, selection(text=""), 100.0, at="2026-12-20T05:02:00",
    lock_state=_out_fail2.exposure_lock, roll=None)
_after_done = random.random()
check("已解锁后再次结算不写子字典、不消费随机数",
      _after_done == _expected_done_rng
      and "exposure_lock" not in _out_done.log_entry
      and _out_done.exposure_lock == _out_fail2.exposure_lock)

random.seed(123)
_expected_roll = random.random()
_expected_next = random.random()
random.seed(123)
_out_auto = re.apply_report_slot_event(
    runtime(coords=(3.5, 3.5, 3.5), restraint=0.25),
    selection(text=""), 100.0, at="2026-12-20T05:03:00",
    lock_state=_locked, roll=None)
_after_auto = random.random()
check("roll 缺省且触发时恰好消费一次 random.random()",
      _out_auto.log_entry["exposure_lock"]["roll"] == _expected_roll
      and _after_auto == _expected_next)

print(f"\n示人锁服务与过滤自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "、".join(failures))
    sys.exit(1)
