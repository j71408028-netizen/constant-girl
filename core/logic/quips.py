"""尺寸对比挑选：地标对比候选的生成与筛选。

自 ``core/logic.py`` 按职责拆出（原文件现为薄壳 ``core/logic/__init__.py``）。
副本提示词（换算句 / 在场对比 / 部位对比）与报告引擎共用，留在 core。
描述（quip）专属的标签与选句机制已迁 ``services/exploration/quips.py``。

``@behavior_hook`` 的 scope ``"logic"`` 是已部署行为包的公开契约：行为包按
字面量 key（``logic.<名称>``）引用钩子，与文件位置无关，不得改名或改语义。
"""

import random
from typing import Dict, List, Optional

from core.behavior_runtime import behavior_hook
from core.models import Landmark, is_valid_landmark_size
from core.logic.text import contains_blocked_word, should_skip_by_part_tags
from core.personality_tags import (
    CHANNEL_QUIP_ORDER, CHANNEL_QUIP_POSTURE, channel_effects,
)


_DIMENSIONS = {
    "膝盖高度": ["vertical"],
    "脚踝高度": ["vertical"],
    "步长": ["horizontal"],
}
_POSTURES = {
    "身高": {"vertical": [1], "horizontal": [3]},
    "腿长": {"vertical": [1], "horizontal": [2, 3]},
    "脚长": {"vertical": [2, 3], "horizontal": [1, 2, 4]},
    "臂长": {"vertical": [1, 2, 4], "horizontal": [3]},
    "胸宽": {"vertical": [3], "horizontal": [1, 2, 4]},
    "大腿直径": {"vertical": [2, 3, 4], "horizontal": [1, 2, 3]},
    "小臂直径": {"vertical": [2, 3], "horizontal": [1, 2, 3, 4]},
    "手掌长度": {"vertical": [2, 3, 4], "horizontal": [2, 3, 4]},
    "食指长度": {"vertical": [2, 3, 4], "horizontal": [2, 3, 4]},
    "食指直径": {"vertical": [2, 3, 4], "horizontal": [2, 3, 4]},
    "指纹宽度": {"vertical": [2, 3, 4], "horizontal": [2, 3, 4]},
    "指缝宽度": {"vertical": [2, 3, 4], "horizontal": [2, 3, 4]},
    "膝盖高度": {"vertical": [1], "horizontal": [1]},
    "脚踝高度": {"vertical": [1, 4], "horizontal": [1, 4]},
    "步长": {"vertical": [1], "horizontal": [1]},
}


def size_candidate(part, size, landmark):
    """按尺寸方向组装候选，倍率窗口由调用方决定。"""
    if landmark.dimension not in _DIMENSIONS.get(part, ("vertical", "horizontal")):
        return None
    ratio = size / landmark.size
    return dict(part=part, size=size, landmark=landmark, ratio=ratio,
                match_score=abs(1 - ratio))


def comparison_candidate(part, size, landmark):
    """旧轨描述按部位和地标方向筛选姿势。"""
    candidate = size_candidate(part, size, landmark)
    if candidate:
        candidate["posture"] = list(_POSTURES.get(part, {}).get(landmark.dimension, ()))
    return candidate


@behavior_hook("logic", "get_comparisons")
def get_comparisons(
    landmarks: List[Landmark],
    body_parts: Dict[str, float],
    order: str = "match",
    limit: int = 5,
    selected_tags: List[str] = None,
    skip_base_prob: float = 0.0,
    selected_parts: Optional[List[str]] = None,
    blocked_words: Optional[List[str]] = None,
) -> List[Dict]:
    """寻找最接近的地标对比，支持根据标签概率跳过特定姿势或身体部位的候选。

    名称含屏蔽词的地标会被跳过。
    """
    if selected_parts is None:
        selected_parts = list(body_parts.keys())

    if selected_tags is None:
        selected_tags = []

    N = sum(1 for tag in selected_tags)
    P = skip_base_prob / (N + 3)

    all_candidates = []
    # 计算边界：加载/导入已挡过无效尺寸，但世界包与挑战包可能绕过 CSV 直接
    # 给出地标，这里再过滤一次，任何一条坏数据都不能让整份报告失败。
    usable_landmarks = [lm for lm in landmarks
                        if is_valid_landmark_size(getattr(lm, "size", None))]
    for part, size in body_parts.items():
        if part not in selected_parts:
            continue
        for landmark in usable_landmarks:
            if contains_blocked_word(landmark.name, blocked_words):
                continue
            candidate = comparison_candidate(part, size, landmark)
            if candidate and 0.1 <= candidate["ratio"] <= 50:
                all_candidates.append(candidate)

    order_effects = channel_effects(selected_tags, CHANNEL_QUIP_ORDER)
    if any(params.get("shuffle") for _, params in order_effects):
        random.shuffle(all_candidates)
    else:
        all_candidates.sort(key=lambda x: x["match_score"])

    posture_effects = channel_effects(selected_tags, CHANNEL_QUIP_POSTURE)
    preferred_postures = {
        int(params.get("mark")) for _, params in posture_effects
    }

    collected = []
    for cand in all_candidates:
        if len(collected) >= limit:
            break
        skip = False

        if P > 0 and posture_effects:
            posture_set = set(cand["posture"])
            if not (preferred_postures & posture_set):
                if random.random() < len(posture_effects) * P:
                    skip = True

        if not skip:
            if should_skip_by_part_tags(cand["part"], selected_tags, P):
                skip = True

        # 空间类标签的地标风貌偏好已迁入选取仲裁器（anchored_bias）：
        # 无地址内容时不产生相对倾斜。

        if not skip:
            collected.append(cand)

    if order == "size_asc":
        collected.sort(key=lambda x: x["size"])
    elif order == "size_desc":
        collected.sort(key=lambda x: x["size"], reverse=True)

    return collected
