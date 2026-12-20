# -*- coding: utf-8 -*-
"""其他来源三轴事件入口自检（工作包 B3）。

用法：``python tests/check_axis_source_events.py``
只跑纯数值与运行态字典，不建窗口、不联网、不写 data/。

覆盖：五类来源按类型给事件、轴锁与来源意图约束、不反推方向 / 不映射好感、
日志可复算与重复派生、闲置与离线的归性回落口径，以及与 2.x 形态改造的边界。
"""

import dataclasses
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core import shallow_layer as sl  # noqa: E402
from core.models import CharacterSnapshot, Personality  # noqa: E402
from services.axis_runtime import AxisRuntime  # noqa: E402
from services.axis_sources import (  # noqa: E402
    SOURCE_POLICIES, SourceEventRequest as R, apply_source_event,
    settle_source_idle,
)
from services.exploration import report_events as re  # noqa: E402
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
    return AxisRuntime(
        state=am.AxisState(tuple(coords)),
        params=params if params is not None else am.AxisParams(),
        traits=traits if traits is not None else sl.ShallowTraits.neutral(),
        event_log=tuple(log), action_points=ap)


def rejects(build):
    try:
        build()
    except (TypeError, ValueError):
        return True
    return False


AT = "2026-12-20T04:00:00"

# ---------------- 1. 来源约束：只给类型，不给方向 ----------------

check("五类来源登记齐全，意图约束符合口径",
      set(SOURCE_POLICIES) == {"dungeon", "landmark", "world", "chat", "system"}
      and SOURCE_POLICIES["dungeon"].allows_exclusive
      and SOURCE_POLICIES["system"].allows_exclusive
      and all(SOURCE_POLICIES[s].default_mode == am.MODE_NATURAL
              and not SOURCE_POLICIES[s].allows_exclusive
              for s in ("landmark", "world", "chat")))

check("未知来源拒绝", rejects(lambda: R("news", "contact.advance")))
check("新闻来源不在事件枚举中，也不接本链路",
      "news" not in sl.EVENT_SOURCES)
check("未知事件意图拒绝",
      rejects(lambda: R("dungeon", mode="teleport")))
check("landmark/world/chat 不允许显式 exclusive",
      all(rejects(lambda s=s: R(s, mode=am.MODE_EXCLUSIVE))
          for s in ("landmark", "world", "chat")))
check("dungeon/system 接受显式 exclusive",
      all(R(s, mode=am.MODE_EXCLUSIVE).mode == am.MODE_EXCLUSIVE
          for s in ("dungeon", "system")))
check("轴掩码须为三元", rejects(lambda: R("dungeon", allowed_axes=(True, False))))
check("tags 不接受单个字符串", rejects(lambda: R("dungeon", tags="a")))

_fields = {f.name for f in dataclasses.fields(R)}
check("载荷没有方向向量 / 目标格 / 好感入口",
      not _fields & {"effect", "target", "affection", "rating", "text"}
      and rejects(lambda: R("dungeon", effect=(1.0, 0.0, 0.0)))
      and rejects(lambda: R("dungeon", target=(4.0, 4.0, 4.0)))
      and rejects(lambda: R("chat", affection=1.0)))

# ---------------- 2. 五类来源按类型给事件 ----------------

_sources = ("dungeon", "landmark", "world", "chat", "system")
_outcomes = {s: apply_source_event(
    runtime(), R(s, "contact.advance", 0.5), at=AT) for s in _sources}
check("五类来源均产生位移并记录来源",
      all(vec_close(o.coordinates_before, (2.5, 2.5, 2.5))
          and o.coordinates_after != o.coordinates_before
          and o.log_entry["source"] == s
          and o.source_fields["source"] == s
          for s, o in _outcomes.items()))

check("landmark/world/chat 强制 natural",
      all(o.source_fields["mode"] == am.MODE_NATURAL
          for s, o in _outcomes.items()
          if s in ("landmark", "world", "chat")))
check("exclusive 轴掩码锁住非许可轴",
      vec_close(apply_source_event(
          runtime(), R("dungeon", "contact.advance", 0.5,
                       am.MODE_EXCLUSIVE, (True, False, False)),
          at=AT).coordinates_after, (3.0, 2.5, 2.5)))
check("exclusive 未给掩码时用类型预设方向",
      vec_close(apply_source_event(
          runtime(), R("dungeon", "intimacy.advance", mode=am.MODE_EXCLUSIVE),
          at=AT).result.resolved.allowed_axes, (True, True, False)))

_over = apply_source_event(
    runtime(), R("world", "contact.advance", 99.0), at=AT)
check("强度覆盖被夹取并保留告警",
      _over.source_fields["step_size"] == sl.STEP_SIZE_MAX
      and bool(_over.source_fields["warnings"]))

# 同一载荷重放不依赖隐藏状态：独立运行态结果逐位一致
_replay_a = apply_source_event(runtime(), R("chat", "exposure.reveal"), at=AT)
_replay_b = apply_source_event(runtime(), R("chat", "exposure.reveal"), at=AT)
check("同载荷重放逐位一致（无隐藏状态、不由目标格反推）",
      vec_close(_replay_a.coordinates_after, _replay_b.coordinates_after)
      and _replay_a.log_entry == _replay_b.log_entry)

# ---------------- 3. 好感不映射俯视 ----------------

_low_need = runtime(traits=sl.ShallowTraits(interpersonal_need=0.0))
_high_need = runtime(traits=sl.ShallowTraits(interpersonal_need=1.0))
_chat_low = apply_source_event(_low_need, R("chat", "contact.advance"), at=AT)
_chat_high = apply_source_event(_high_need, R("chat", "contact.advance"), at=AT)
check("好感 / 人际需求不改变事件类型，不生成俯视事件",
      _chat_low.log_entry["event_type"] == "contact.advance"
      and _chat_high.log_entry["event_type"] == "contact.advance"
      and all("regard" not in str(o.log_entry["event_type"])
              for o in (_chat_low, _chat_high)))
check("人际需求基座仍只在聊天派生通道，不进事件载荷",
      "interpersonal_need" not in _chat_high.log_entry
      and "tension" not in _chat_high.source_fields)

# ---------------- 4. 日志、重复派生与数值字段 ----------------

_seq1 = apply_source_event(runtime(), R("dungeon", "contact.advance"), at=AT)
_seq2 = apply_source_event(
    _seq1.runtime, R("dungeon", "contact.advance"), at="2026-12-20T04:05:00")
check("连续事件坐标衔接、日志按序追加",
      vec_close(_seq2.coordinates_before, _seq1.coordinates_after)
      and len(_seq2.runtime.event_log) == 2
      and _seq2.runtime.event_log[0] == _seq1.log_entry
      and _seq2.runtime.event_log[1] == _seq2.log_entry)
check("同类型历史次数从日志派生（非隐藏状态）",
      _seq1.prior_same_type_count == 0
      and _seq2.prior_same_type_count == 1
      and _seq2.log_entry["repeat_count"] == 2)

_att_registry = {
    "contact.advance": sl.EventTypeSpec(
        "contact.advance", "接触推进（衰减）", (1.0, 0.0, 0.0),
        repeat_policy=sl.REPEAT_POLICY_ATTENUATE),
}
_plain = apply_source_event(runtime(), R("dungeon", "contact.advance"), at=AT)
_repeat = apply_source_event(
    runtime(log=[{"event_type": "contact.advance", "at": "2026-12-19T04:00:00"}]),
    R("dungeon", "contact.advance"), at=AT, registry=_att_registry)
check("重复策略只改幅度不改方向",
      _repeat.source_fields["repeat_ratio"] < 1.0
      and _repeat.result.resolved.base_effect == _plain.result.resolved.base_effect
      and _repeat.coordinates_after[0] < _plain.coordinates_after[0]
      and _repeat.coordinates_after[0] > _repeat.coordinates_before[0])

check("日志条目由 log_fields() 合成并带时间戳",
      set(_seq1.log_entry) == set(_seq1.result.log_fields()) | {"at"}
      and _seq1.log_entry["at"] == AT)
check("派生破坏只读最终坐标与出射增益",
      close(_seq1.derived_destruction,
            SS.axis_derived_destruction(_seq1.coordinates_after,
                                        _seq1.runtime.params)))
check("数值字段不携带展示文本或分级（留给 2.2 / 工作包 C）",
      not ({"text", "rating", "display"} & set(_seq1.source_fields)))

# ---------------- 5. 闲置 / 离线归性回落（非事件通道） ----------------

_idle_params = am.AxisParams(baseline=(2.0, None, 4.0))
_idle_rt = runtime(coords=(3.0, 3.0, 3.0), params=_idle_params)
_idle1 = settle_source_idle(_idle_rt, 1, action_points=50.0)
check("baseline=None 的轴不回落，其余轴向基线回落 6%/拍",
      close(_idle1.runtime.state.coordinates[0], 2.94)
      and close(_idle1.runtime.state.coordinates[1], 3.0)
      and close(_idle1.runtime.state.coordinates[2], 3.06))
check("闲置拍不写事件日志",
      _idle1.runtime.event_log == () and len(_idle1.settlement.ticks) == 1)

_idle_low = settle_source_idle(
    runtime(coords=(3.0, 3.0, 3.0), params=_idle_params,
            traits=sl.ShallowTraits(trait_anchor=0.0)), 1)
_idle_high = settle_source_idle(
    runtime(coords=(3.0, 3.0, 3.0), params=_idle_params,
            traits=sl.ShallowTraits(trait_anchor=5.0)), 1)
check("归性速率按 falloff_ratio(σ) 单调",
      close(_idle_low.settlement.ticks[0].falloff_ratio, sl.falloff_ratio(0.0))
      and close(_idle_high.settlement.ticks[0].falloff_ratio, sl.falloff_ratio(5.0))
      and abs(_idle_high.runtime.state.coordinates[0] - 2.0)
      < abs(_idle_low.runtime.state.coordinates[0] - 2.0))
check("σ 不改变事件位移与阻尼幅度",
      vec_close(
          apply_source_event(
              runtime(traits=sl.ShallowTraits(trait_anchor=0.0)),
              R("dungeon", "contact.advance"), at=AT).coordinates_after,
          apply_source_event(
              runtime(traits=sl.ShallowTraits(trait_anchor=5.0)),
              R("dungeon", "contact.advance"), at=AT).coordinates_after))

_idle_extra = settle_source_idle(_idle_rt, 1, action_points=49.0)
check("AP<50 额外一拍与分钟拍共用同一比例",
      len(_idle_extra.settlement.ticks) == 2
      and not _idle_extra.settlement.ticks[0].extra
      and _idle_extra.settlement.ticks[1].extra
      and close(_idle_extra.settlement.ticks[1].falloff_ratio, 0.06)
      and close(_idle_extra.runtime.state.coordinates[0], 2.94 + (2.0 - 2.94) * 0.06))
check("中性特质与服务层默认回落逐项一致",
      settle_source_idle(_idle_rt, 2).settlement
      == SS.axis_settle_idle(_idle_rt.state, _idle_params, 2, 50.0))

_tick_log = _idle1.settlement.ticks[0]
check("闲置日志可由坐标与比例复算",
      vec_close(_tick_log.coordinates_before, (3.0, 3.0, 3.0))
      and close(_tick_log.falloff_ratio, 0.06)
      and close(_tick_log.coordinates_after[0],
                3.0 + (2.0 - 3.0) * 0.06))

# ---------------- 6. 快照恢复与 B2 兼容 ----------------

_person = Personality(
    name="t", init_intrusion=2.0, depth_intrusion=0.0,
    init_destruction=3.0, depth_destruction=0.0,
    sensitivity=-1.5, gravity=2.0, skip_base_prob=4.0,
    tolerance=1.0, public_restraint=0.7, interpersonal_need=0.3)
_snap = CharacterSnapshot(
    giantess_id="b3", name="恢复", personality=_person,
    action_points=20, axis_coordinates=(1.5, 2.0, 3.0),
    axis_params=am.params_to_snapshot(_idle_params),
    axis_event_log=[{"event_type": "contact.advance",
                     "at": "2026-12-20T03:00:00"}])
check("旧档仍返回 None，不误判为已迁移",
      AxisRuntime.from_snapshot(CharacterSnapshot(
          giantess_id="old", name="旧档")) is None)
_restored = AxisRuntime.from_snapshot(_snap)
check("来源入口可从快照恢复运行态",
      _restored is not None
      and _restored.state.coordinates == (1.5, 2.0, 3.0)
      and _restored.params == _idle_params
      and _restored.traits.trait_anchor == 4.0
      and len(_restored.event_log) == 1
      and _restored.action_points == 20.0)
check("恢复态的事件与回落均可结算",
      apply_source_event(_restored, R("world", "contact.advance"), at=AT)
      .log_entry["action_points"] == 20.0
      and settle_source_idle(_restored, 1).runtime.state.coordinates[0] > 1.5)
check("B2 的 ReportAxisRuntime 与共享运行态是同一形状",
      re.ReportAxisRuntime is AxisRuntime)

print(f"\n其他来源三轴事件自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "、".join(failures))
    sys.exit(1)
