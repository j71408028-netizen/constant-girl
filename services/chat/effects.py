"""聊天世界效果：AI 只表达意图，服务层校验、执行并留审计日志。

设计约束（§1.3 来源分离与授权门）：

- 角色提示、近期记忆与玩家明确触发的效果分开；普通回答不改现场；
- ``self_view`` 只改公开自我描述（内部状态，按正文去重），不改现场；
- 旧 ``step_nudge`` 仅在旧轨保留且需玩家明确授权，新轨退役；
- 新轨 ``axis_nudge`` 经 ``services.axis_sources`` 结算三轴，带来源、
  目标、时间与去重依据，并写入 ``axis_event_log``，可追到下一次实际选择；
- 每轮最多一个 effect；未知工具或非法参数一律丢弃，不重试；执行（含
  未授权、失败）都追加一条 :class:`ChatEffect`，保留最近 ``APPLIED_EFFECT_LIMIT`` 条。

本模块不读写存档；调用方负责在效果后保存 chat 与 character。
"""

from __future__ import annotations

import datetime
import hashlib
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Optional

from core import axis_model as am
from core.models import (APPLIED_EFFECT_LIMIT, CharacterSnapshot, ChatEffect,
                         ChatState)
from services.axis_runtime import AxisRuntime
from services.axis_sources import SourceEventRequest, apply_source_event
from services.state_service import StateService

# self_view 单条追加长度上限
SELF_VIEW_CHAR_LIMIT = 500
# 单次步长微调幅度
STEP_NUDGE_AMOUNT = 0.02
# 新轨聊天授权效果的三轴步进（小步，仅改内部倾向，不直接改现场）
AXIS_NUDGE_STEP = 0.12
AXIS_NUDGE_NAMES = ("contact", "exposure", "regard")
AXIS_NUDGE_EVENTS = {
    ("contact", 1): "contact.advance",
    ("contact", -1): "contact.retreat",
    ("exposure", 1): "exposure.reveal",
    ("exposure", -1): "exposure.conceal",
    ("regard", 1): "regard.press",
    ("regard", -1): "regard.level",
}
# 提示词里每个工具的一句话说明（只暴露可用工具，不给内部常量）
EFFECT_TOOL_HINTS = {
    "self_view": (
        '{"text": "..."}：补充一段你愿意公开的自我描述；追加在已有介绍后，'
        f"不改写旧内容，单条不超过 {SELF_VIEW_CHAR_LIMIT} 字"
    ),
    "step_nudge": (
        '{"axis": "intrusion|destruction", "direction": -1|0|1}：'
        "旧轨才可用，且需玩家明确授权；轻微调整接下来行为深度"
    ),
    "axis_nudge": (
        '{"axis": "contact|exposure|regard", "direction": -1|0|1}：'
        "新轨才可用，且需玩家明确授权；轻微调整一项内部倾向，"
        "每轴每日至多结算一次"
    ),
}

AUTHORIZED_SOURCE = "chat:player_authorized"
PROPOSAL_SOURCE = "chat:ai_proposal"


@dataclass(frozen=True)
class EffectResult:
    """单个 handler 的执行结果。"""
    ok: bool
    detail: str = ""
    character_changed: bool = False


def _fail(detail: str) -> EffectResult:
    return EffectResult(False, detail)


def _is_axis_track(state: CharacterSnapshot) -> bool:
    coords = getattr(state, "axis_coordinates", None)
    return isinstance(coords, (list, tuple)) and len(coords) == am.AXIS_COUNT


def _dedup_key(tool: str, target: str, moment: datetime.datetime,
               args: dict) -> str:
    """去重依据：self_view 按正文，其余按工具 + 目标 + 当日。"""
    if tool == "self_view":
        digest = hashlib.md5(str(args.get("text") or "").encode("utf-8")).hexdigest()[:10]
        return f"self_view:{digest}"
    return f"{tool}:{target}:{moment.date().isoformat()}"


def _settled_today(chat_state: ChatState, dedup_key: str) -> bool:
    return any(
        record.dedup_key == dedup_key
        and record.source == AUTHORIZED_SOURCE
        and not record.result.startswith("未")
        and "已结算" not in record.result
        for record in (chat_state.applied_effects or [])
        if isinstance(record, ChatEffect)
    )


def _apply_self_view(state: CharacterSnapshot, args: dict) -> EffectResult:
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        return _fail("self_view 需要非空 text")
    text = text.strip()[:SELF_VIEW_CHAR_LIMIT]
    current = state.intro_visible or ""
    if text in current:
        return EffectResult(True, "内容已存在，未重复追加")
    if current.strip():
        state.intro_visible = current.rstrip() + "\n\n" + text
    else:
        state.intro_visible = text
    return EffectResult(True, "已追加到公开自我介绍", True)


def _apply_step_nudge(state: CharacterSnapshot, args: dict, *,
                      chat_state: ChatState, moment: datetime.datetime,
                      dedup_key: str, effect_id: str) -> EffectResult:
    """旧轨深度微调：已退役于新轨，且需玩家明确授权与当日去重。"""
    if _is_axis_track(state):
        return _fail("旧深度微调已在新轨退役，改用 axis_nudge")
    axis = args.get("axis")
    direction = args.get("direction")
    if axis not in ("intrusion", "destruction"):
        return _fail("step_nudge.axis 必须是 intrusion/destruction")
    try:
        direction = int(direction)
    except (TypeError, ValueError):
        return _fail("step_nudge.direction 必须是 -1/0/1")
    if direction not in (-1, 0, 1):
        return _fail("step_nudge.direction 必须是 -1/0/1")
    if _settled_today(chat_state, dedup_key):
        return EffectResult(True, "当日已结算，未重复推进")
    changed = StateService.nudge_depths(
        state, axis, direction, amount=STEP_NUDGE_AMOUNT)
    if changed is None:
        return EffectResult(True, "深度未变化")
    old, new = changed
    return EffectResult(
        True, f"{axis} 深度 {old:.3f} → {new:.3f}", True)


def _apply_axis_nudge(state: CharacterSnapshot, args: dict, *,
                      chat_state: ChatState, moment: datetime.datetime,
                      dedup_key: str, effect_id: str) -> EffectResult:
    """新轨授权效果：走来源事件内核，日志可追到下一次实际选择。"""
    if not _is_axis_track(state):
        return _fail("当前角色未启用三轴运行态")
    axis = args.get("axis")
    direction = args.get("direction")
    if axis not in AXIS_NUDGE_NAMES:
        return _fail("axis_nudge.axis 必须是 contact/exposure/regard")
    try:
        direction = int(direction)
    except (TypeError, ValueError):
        return _fail("axis_nudge.direction 必须是 -1/0/1")
    if direction not in (-1, 0, 1):
        return _fail("axis_nudge.direction 必须是 -1/0/1")
    if direction == 0:
        return EffectResult(True, "方向 0，未改变内部倾向")
    if _settled_today(chat_state, dedup_key):
        return EffectResult(True, "当日已结算，未重复推进")
    event_type = AXIS_NUDGE_EVENTS[(axis, direction)]
    runtime = AxisRuntime.from_snapshot(state)
    if runtime is None:
        return _fail("三轴运行态不可用")
    request = SourceEventRequest(
        source="chat", event_type=event_type, step_size=AXIS_NUDGE_STEP,
        rule=f"chat.authorized.{effect_id}",
        tags=("chat", "player_authorized", axis),
    )
    try:
        outcome = apply_source_event(runtime, request, at=moment.isoformat())
    except Exception as exc:
        return _fail(f"三轴结算失败：{type(exc).__name__}: {exc}")
    before = outcome.coordinates_before
    after = outcome.coordinates_after
    state.axis_coordinates = list(after)
    state.axis_event_log = list(outcome.runtime.event_log)
    return EffectResult(
        True,
        f"{axis} 内部倾向 {tuple(round(v, 3) for v in before)} → "
        f"{tuple(round(v, 3) for v in after)}（来源 chat）",
        tuple(before) != tuple(after),
    )


EFFECT_HANDLERS: dict[str, Callable[..., EffectResult]] = {
    "self_view": lambda state, args, **kw: _apply_self_view(state, args),
    "step_nudge": _apply_step_nudge,
    "axis_nudge": _apply_axis_nudge,
}


def effect_tools_text() -> str:
    """给系统提示词用的工具清单；按注册表顺序生成。"""
    lines = []
    for tool in EFFECT_HANDLERS:
        hint = EFFECT_TOOL_HINTS.get(tool, "")
        lines.append(f"- {tool} {hint}".rstrip())
    return "\n".join(lines)


def run_effect(state: CharacterSnapshot, chat_state: ChatState,
               effect: Any,
               now: Optional[datetime.datetime] = None,
               *, authorized: bool = False
               ) -> tuple[Optional[ChatEffect], bool]:
    """执行至多一个世界效果，返回 ``(日志, 是否改了主档案)``。

    没有 effect 时返回 ``(None, False)``；未知工具只记一条失败日志。
    ``authorized`` 表示玩家明确授权本轮效果；非 self_view 的效果未授权时
    只记提案日志，不改角色状态。
    """
    if not isinstance(effect, dict) or not effect:
        return None, False
    moment = now or datetime.datetime.now()
    applied_at = moment.isoformat()
    tool = effect.get("tool")
    tool = tool.strip().lower()[:32] if isinstance(tool, str) else ""
    args = effect.get("args")
    if not isinstance(args, dict):
        args = {}
    source = (AUTHORIZED_SOURCE if authorized or tool == "self_view"
              else PROPOSAL_SOURCE)
    if not tool:
        record = ChatEffect(tool="", args=args, applied_at=applied_at,
                            result="缺少 effect.tool", source=source)
        _append(chat_state, record)
        return record, False
    handler = EFFECT_HANDLERS.get(tool)
    if handler is None:
        record = ChatEffect(tool=tool, args=args, applied_at=applied_at,
                            result="未知工具，已忽略", source=source)
        _append(chat_state, record)
        return record, False
    target = _effect_target(tool, args)
    dedup_key = _dedup_key(tool, target, moment, args)
    if tool != "self_view" and not authorized:
        record = ChatEffect(id=uuid.uuid4().hex, tool=tool, args=dict(args),
                            applied_at=applied_at,
                            result="未获玩家明确授权，未执行",
                            source=PROPOSAL_SOURCE, target=target,
                            dedup_key=dedup_key)
        _append(chat_state, record)
        return record, False
    effect_id = uuid.uuid4().hex
    try:
        result = handler(state, args, chat_state=chat_state, moment=moment,
                         dedup_key=dedup_key, effect_id=effect_id)
    except Exception as exc:  # 效果失败不影响已生成的回复
        result = _fail(f"执行失败：{type(exc).__name__}: {exc}")
    record = ChatEffect(id=effect_id, tool=tool, args=dict(args),
                        applied_at=applied_at,
                        result=result.detail or ("成功" if result.ok else "失败"),
                        source=source, target=target, dedup_key=dedup_key)
    _append(chat_state, record)
    return record, bool(result.ok and result.character_changed)


def _effect_target(tool: str, args: dict) -> str:
    if tool == "self_view":
        return "intro_visible"
    axis = args.get("axis")
    return f"axis:{axis}" if isinstance(axis, str) and axis else tool


def _append(chat_state: ChatState, record: ChatEffect):
    chat_state.applied_effects = (
        list(chat_state.applied_effects or []) + [record]
    )[-APPLIED_EFFECT_LIMIT:]
