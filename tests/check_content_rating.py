# -*- coding: utf-8 -*-
"""内容分级与展示门自检（工作包 C）。

用法：``python tests/check_content_rating.py``
只跑纯函数、登记表与轻量数据夹具，不建窗口、不联网、不写 data/。

覆盖：分级归一与展示判定、回退文本与 RNG 正交、EventTypeSpec 分级元数据、
设置默认值、报告展示门与 trace、聊天提示词约束、quip_lint 待审清单。
"""

import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import shallow_layer as sl  # noqa: E402
from core.content_rating import (  # noqa: E402
    ContentRating, DISPLAY_REASON_ADULT_HIDDEN, NEUTRAL_DISPLAY_TEXT,
    is_displayable, normalize_rating, resolve_display_text,
)
from core.models import CharacterSnapshot, ChatState  # noqa: E402
from dungeon.audio.chapters import normalize_fixed_text  # noqa: E402
from persistence.settings_repo import SettingsRepo  # noqa: E402
from services.chat import (  # noqa: E402
    ADULT_DISPLAY_RULE, build_chat_messages, build_chat_system_prompt,
)
from services.exploration.quip_lint import lint_style  # noqa: E402
from services.exploration.report_text import (  # noqa: E402
    build_report_text, resolve_report_display,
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


# ---------------- 1. 分级归一与展示判定 ----------------

check("分级枚举按字面值工作",
      str(ContentRating.ADULT) == "adult"
      and ContentRating.GENERAL == "general"
      and ContentRating.SUGGESTIVE == "suggestive")
check("归一：空值 / 未知值按 general",
      normalize_rating(None) == "general"
      and normalize_rating("") == "general"
      and normalize_rating("xxx") == "general"
      and normalize_rating(" adult ") == "adult")
check("general / suggestive 恒可展示",
      all(is_displayable(r, enabled)
          for r in ("general", "suggestive")
          for enabled in (True, False)))
check("adult 只在开关打开时可展示",
      is_displayable("adult", True) and not is_displayable("adult", False))
check("未知分级按 general 处理，不因写法异常隐藏",
      is_displayable("xxx", False))
check("展示策略按布尔真值解析",
      not is_displayable("adult", 0) and is_displayable("adult", 1))

# ---------------- 2. 回退文本与 RNG 正交 ----------------

_shown = resolve_display_text("general", False, "原文")
check("可展示时原文逐字不变、无 trace 原因",
      _shown.text == "原文" and not _shown.replaced
      and _shown.displayable and _shown.reason == "")
_hidden = resolve_display_text("adult", False, "成人原文")
check("关闭时返回中性占位并带原因",
      _hidden.text == NEUTRAL_DISPLAY_TEXT and _hidden.replaced
      and not _hidden.displayable and _hidden.reason == DISPLAY_REASON_ADULT_HIDDEN)
check("调用方可给 general 回退文本",
      resolve_display_text("adult", False, "成人原文",
                           fallback_text="通用描述").text == "通用描述")
check("空白回退文本回落到中性占位",
      resolve_display_text("adult", False, "成人原文",
                           fallback_text="   ").text == NEUTRAL_DISPLAY_TEXT)
check("trace 只含派生字段",
      _hidden.as_trace() == {"rating": "adult", "displayable": False,
                             "replaced": True, "reason": DISPLAY_REASON_ADULT_HIDDEN})

_state_before = random.getstate()
for _ in range(20):
    resolve_display_text("adult", False, "任意文本")
    resolve_display_text("general", True, "任意文本")
check("展示解析不消费共享随机流",
      random.getstate() == _state_before)
check("展示解析不修改输入文本对象",
      _hidden.text != "成人原文")

# ---------------- 3. 登记表与设置默认值 ----------------

_probe = sl.EventTypeSpec("probe.adult", "探针", (0.0, 0.0, 0.0),
                          rating="adult")
check("EventTypeSpec.rating 默认 general 并归一未知值",
      sl.EVENT_TYPES["general"].rating == "general"
      and sl.EventTypeSpec("p", "p", (0.0, 0.0, 0.0),
                           rating="xxx").rating == "general")
check("EventTypeSpec.rating 可登记 adult 且不改事件语义",
      _probe.rating == "adult" and _probe.type_id == "probe.adult"
      and _probe.base_effect == (0.0, 0.0, 0.0))
check("全量事件类型分级合法",
      all(spec.rating in ("general", "suggestive", "adult")
          for spec in sl.EVENT_TYPES.values()))
check("事件解析日志不含 rating（分级不进仿真）",
      "rating" not in sl.resolve_event(
          sl.EventInput(type="exposure.reveal")).log_fields())
check("设置默认 adult_content_display=True",
      SettingsRepo("data")._defaults.get("adult_content_display") is True)

_fixed = normalize_fixed_text({"path": "texts/a.txt", "rating": "adult"})
check("副本固定文本保留分级元数据",
      _fixed == {"path": "texts/a.txt", "type": "general", "rating": "adult"})
check("副本固定文本分级经同一展示门判定",
      not is_displayable(_fixed["rating"], False)
      and is_displayable(normalize_fixed_text({"path": "a.txt"})["rating"], False))

# ---------------- 4. 报告展示门 ----------------

def _report_data():
    return {
        "name": "测试", "nick": "小测", "height": 30.0,
        "original_height": 1.6, "will_status": "implemented",
        "intro_visible": "一段介绍。", "total_casualties": 12.34,
        "quip_results": [
            {"part": "脚", "size_str": "30 米", "compare_text": "对比行",
             "quip_text": "成人描述", "rating": "adult",
             "intrusion": 3.0, "destruction": 2.0,
             "casualty_increase": 4.56},
            {"part": "手", "size_str": "12 米", "compare_text": "对比行2",
             "quip_text": "普通描述", "rating": "general",
             "intrusion": 2.0, "destruction": 1.0,
             "casualty_increase": 1.23},
        ],
    }

_on = resolve_report_display(_report_data(), {"adult_content_display": True})
_off = resolve_report_display(_report_data(), {"adult_content_display": False})
check("报告展示门只替换成人条目文本",
      _on["quip_results"][0]["display_text"] == "成人描述"
      and _off["quip_results"][0]["display_text"] == NEUTRAL_DISPLAY_TEXT
      and _off["quip_results"][1]["display_text"] == "普通描述")
check("报告展示门不动数值与原文",
      all(_off["quip_results"][i][k] == _on["quip_results"][i][k]
          for i in range(2)
          for k in ("quip_text", "intrusion", "destruction",
                    "casualty_increase")))
check("关闭时成人条目带 trace，普通条目不带",
      _off["quip_results"][0]["display_trace"]["replaced"] is True
      and _off["quip_results"][1]["display_trace"]["replaced"] is False)
check("展示门不改动传入数据",
      _report_data()["quip_results"][0].get("display_text") is None)

_text_on = build_report_text(_report_data(), {"adult_content_display": True})
_text_off = build_report_text(_report_data(), {"adult_content_display": False})
check("报告文本关闭时不含成人描述",
      "成人描述" in _text_on and "成人描述" not in _text_off
      and NEUTRAL_DISPLAY_TEXT in _text_off)
check("报告文本开关不改伤亡与对比行",
      _text_on.splitlines()[-1] == _text_off.splitlines()[-1]
      and "对比行" in _text_off)
check("缺设置键时默认展示（旧档行为不变）",
      "成人描述" in build_report_text(_report_data(), {}))

# ---------------- 5. 聊天提示词约束 ----------------

_state = CharacterSnapshot(giantess_id="g1", name="测试", action_points=100)
_state.record_change(intrusion=2.5, destruction=2.5)
_chat = ChatState(giantess_id="g1", attitude=0)
_prompt_on = build_chat_system_prompt(_state, _chat)
_prompt_off = build_chat_system_prompt(_state, _chat,
                                       adult_content_display=False)
check("聊天默认提示词不含展示约束",
      ADULT_DISPLAY_RULE not in _prompt_on)
check("关闭时只在系统提示追加生成约束",
      ADULT_DISPLAY_RULE in _prompt_off)
check("展示约束不改变原有规则段",
      _prompt_off.replace(ADULT_DISPLAY_RULE, "") == _prompt_on)
_msgs = build_chat_messages(_state, _chat, "在吗",
                            adult_content_display=False)
check("聊天消息列表透传展示策略",
      ADULT_DISPLAY_RULE in _msgs[0]["content"]
      and _msgs[-1]["content"].startswith("输出提醒"))

# ---------------- 6. quip_lint 待审清单 ----------------

def _quip_data(text, rating="general"):
    item = {"text": text, "style": "events", "type": "general",
            "rating": rating}
    return {"small": {"1_1": [item]}, "_meta": {}}

_kinds = lambda data: {f.kind for f in lint_style("Review", data).findings}
check("待审词命中且标 general → info 待审清单",
      "content_rating_review" in _kinds(_quip_data("她裸露在阳光下。")))
check("标 adult 的条目不进待审清单",
      "content_rating_review" not in _kinds(
          _quip_data("她裸露在阳光下。", "adult")))
check("待审词未命中不报",
      "content_rating_review" not in _kinds(_quip_data("她站在阳光下。")))
check("待审清单为 info 级、不阻断校验",
      not lint_style("Review", _quip_data("她裸露在阳光下。")).has_errors)
_custom_kinds = {f.kind for f in lint_style(
    "Review", _quip_data("她站在阳光下。"), review_terms=("阳光",)).findings}
check("调用方可覆盖待审词表",
      "content_rating_review" in _custom_kinds
      and "content_rating_review" not in _kinds(_quip_data("她站在阳光下。")))

print(f"\n内容分级与展示门自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "、".join(failures))
    sys.exit(1)
