"""文本屏蔽：屏蔽词规范与判断、标签偏好跳过。

自 ``core/logic.py`` 按职责拆出（原文件现为薄壳 ``core/logic/__init__.py``）。
``@behavior_hook`` 的 scope ``"logic"`` 是已部署行为包的公开契约：行为包按
字面量 key（``logic.<名称>``）引用钩子，与文件位置无关，不得改名或改语义。
"""

import random
import re
from typing import Iterable, List, Union

from core.behavior_runtime import behavior_hook
from core.personality_tags import CHANNEL_QUIP_PART, channel_effects


def normalize_blocked_words(words: Union[str, Iterable[str], None]) -> List[str]:
    """将屏蔽词输入规范为非空字符串列表。字符串按逗号/顿号/分号/换行拆分。"""
    if not words:
        return []
    if isinstance(words, str):
        parts = re.split(r"[,，;；、\n]+", words)
        return [p.strip() for p in parts if p.strip()]
    return [str(w).strip() for w in words if str(w).strip()]


@behavior_hook("logic", "contains_blocked_word")
def contains_blocked_word(text: str, blocked_words: Union[str, Iterable[str], None]) -> bool:
    """判断文本是否包含任一屏蔽词（大小写不敏感的子串匹配）。"""
    words = normalize_blocked_words(blocked_words)
    if not text or not words:
        return False
    lowered = text.lower()
    return any(w.lower() in lowered for w in words)


@behavior_hook("logic", "should_skip_by_part_tags")
def should_skip_by_part_tags(part: str, selected_tags: List[str], p: float) -> bool:
    """按关注点通道的标签偏好判断是否跳过该部位。

    每个登记效果给出一组偏好部位；同时选中多个时取并集，跳过基准概率按
    命中标签数放大。p 为单标签跳过基准概率，由调用方按
    skip_base_prob/(标签数+3) 计算，与 get_comparisons 一致。
    """
    effects = channel_effects(selected_tags, CHANNEL_QUIP_PART)
    if not effects:
        return False
    preferred = set()
    for _, params in effects:
        preferred.update(params.get("parts", ()))
    if part in preferred:
        return False
    return random.random() < len(effects) * p
