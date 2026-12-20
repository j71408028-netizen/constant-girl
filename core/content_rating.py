# -*- coding: utf-8 -*-
"""内容分级的展示边界：只决定一条内容能不能看见。

分级取值域由 :mod:`core.resource_spec` 声明（``general`` / ``suggestive`` /
``adult``）；本模块只提供**纯函数**：

- :func:`is_displayable` 判定单条内容在当前展示策略下是否可展示；
- :func:`resolve_display_text` 把不可展示的文本换成 general 回退文本或中性占位。

边界约定：

- 展示策略 ``adult_enabled`` 由**调用方显式传入**，本模块不读设置、不读存档；
  只有展示层才知道策略从哪来。
- 分级不参与方向、强度、重复策略、资格过滤、预算、AP 或任何结算；本模块
  不消费随机数，回退文本也不重新抽取。
- 中性占位是**展示层派生**，不写回条目、不进事件日志；原因随
  :class:`DisplayDecision` 返回，供调用方并入 slot trace。
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from core.resource_spec import CONTENT_RATINGS, DEFAULT_CONTENT_RATING

RATING_ADULT = "adult"
RATING_SUGGESTIVE = "suggestive"
RATING_GENERAL = "general"

DISPLAY_REASON_ADULT_HIDDEN = "adult_hidden_by_display_setting"
NEUTRAL_DISPLAY_TEXT = "（该描述暂不展示）"


class ContentRating(str, Enum):
    """内容分级枚举；字符串比较与 JSON 序列化都按字面值工作。"""

    __str__ = str.__str__

    GENERAL = RATING_GENERAL
    SUGGESTIVE = RATING_SUGGESTIVE
    ADULT = RATING_ADULT


def normalize_rating(value) -> str:
    """把任意输入归一为登记的分级字符串；未知 / 空值按 ``general`` 处理。"""
    text = str(value or "").strip()
    return text if text in CONTENT_RATINGS else DEFAULT_CONTENT_RATING


def is_displayable(rating, adult_enabled: bool) -> bool:
    """当前展示策略下该分级是否可展示。

    只有 ``adult`` 且策略关闭时不可展示；``suggestive`` 与 ``general`` 恒可展示。
    未知分级按 ``general`` 处理，不因写法异常而隐藏内容。
    """
    return not (normalize_rating(rating) == RATING_ADULT
                and not bool(adult_enabled))


@dataclass(frozen=True)
class DisplayDecision:
    """一次展示解析的结果；``reason`` 为空表示原文原样展示。"""

    rating: str
    text: str
    displayable: bool
    replaced: bool
    reason: str = ""

    def as_trace(self) -> dict:
        """并入槽位 trace 的派生字段（不写回资源、不进仿真）。"""
        return {
            "rating": self.rating,
            "displayable": self.displayable,
            "replaced": self.replaced,
            "reason": self.reason,
        }


def resolve_display_text(rating, adult_enabled: bool, text, *,
                         fallback_text: Optional[str] = None) -> DisplayDecision:
    """数值算完后解析一条文本该不该展示。

    ``fallback_text`` 是调用方提供的 general 回退文本；缺省或为空时用中性
    占位。函数不读设置、不消费随机数，也不修改传入 ``text``。
    """
    normalized = normalize_rating(rating)
    shown = text if isinstance(text, str) else str(text or "")
    if is_displayable(normalized, adult_enabled):
        return DisplayDecision(normalized, shown, True, False)
    fallback = fallback_text if isinstance(fallback_text, str) else ""
    replacement = fallback if fallback.strip() else NEUTRAL_DISPLAY_TEXT
    return DisplayDecision(
        normalized, replacement, False, True, DISPLAY_REASON_ADULT_HIDDEN)
