# -*- coding: utf-8 -*-
"""个性标签的唯一登记处。

个性标签是玩家可改、未来角色可自挂的行为倾向，也可以由行为包扩展。
标签只影响内容选择与展示（衣着、姿态、关注点、活动范围、自我呈现），
不进入轴动力学或浅层数值计算，也不作为内容许可。消费方按通道读取；
未登记的标签（含行为包停用后的旧标签）原样保留、正常显示但没有效果。
"""

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Tuple

# 通道名：消费方按通道读取效果，不直接判断标签名字面量
CHANNEL_QUIP_DRESS = "quip_dress"
CHANNEL_QUIP_POSTURE = "quip_posture"
CHANNEL_QUIP_PART = "quip_part"
CHANNEL_QUIP_ORDER = "quip_order"
CHANNEL_SPATIAL_PRIOR = "spatial_prior"
CHANNEL_ENV_PRIOR = "env_prior"


@dataclass(frozen=True)
class TagSpec:
    """单个个性标签的登记项。``effects`` 为 ``(通道, 参数)`` 元组。"""

    tag_id: str
    display_name: str
    hint: str
    kind: str
    effects: Tuple[Tuple[str, Mapping[str, Any]], ...] = ()
    player_editable: bool = True
    self_attachable: bool = True


def _spatial_prior(range_factor: float, stickiness: float = 0.0,
                   novelty_bonus: float = 0.0,
                   anchored_bias: float = 0.0) -> Dict[str, float]:
    return {
        "range_factor": range_factor,
        "stickiness": stickiness,
        "novelty_bonus": novelty_bonus,
        "anchored_bias": anchored_bias,
    }


# 内置标签顺序即 UI 按钮顺序与默认 PREDEFINED_TAGS 顺序
TAG_SPECS: Dict[str, TagSpec] = {
    "裙装": TagSpec(
        "裙装", "裙装", "更爱穿裙子出现在人们面前。", "衣着",
        effects=((CHANNEL_QUIP_DRESS, {"mark": "1"}),),
    ),
    "制服": TagSpec(
        "制服", "制服", "更爱穿制服出现在人们面前。", "衣着",
        effects=((CHANNEL_QUIP_DRESS, {"mark": "2"}),),
    ),
    "旅行": TagSpec(
        "旅行", "旅行", "更倾向于靠近有名地标。", "活动范围",
        effects=(
            (CHANNEL_SPATIAL_PRIOR, _spatial_prior(
                range_factor=1.25, novelty_bonus=0.5, anchored_bias=0.3)),
            (CHANNEL_ENV_PRIOR, {
                "shares": (0.30, 0.25, 0.15, 0.10, 0.08, 0.07, 0.05),
            }),
        ),
    ),
    "地理测量": TagSpec(
        "地理测量", "地理测量", "更倾向于观察城市结构或地理区域。", "活动范围",
        effects=(
            (CHANNEL_SPATIAL_PRIOR, _spatial_prior(
                range_factor=1.1, novelty_bonus=0.3, anchored_bias=0.15)),
            (CHANNEL_ENV_PRIOR, {
                "shares": (0.22, 0.20, 0.16, 0.13, 0.11, 0.10, 0.08),
            }),
        ),
    ),
    "能躺着不站着": TagSpec(
        "能躺着不站着", "能躺着不站着", "更可能以躺着的姿势被记录。",
        "姿态/活动范围",
        effects=(
            (CHANNEL_QUIP_POSTURE, {"mark": "3"}),
            (CHANNEL_SPATIAL_PRIOR, _spatial_prior(
                range_factor=0.8, stickiness=0.4)),
        ),
    ),
    "四处走走": TagSpec(
        "四处走走", "四处走走", "更可能以站立的姿势被记录。",
        "姿态/活动范围",
        effects=(
            (CHANNEL_QUIP_POSTURE, {"mark": "1"}),
            (CHANNEL_SPATIAL_PRIOR, _spatial_prior(
                range_factor=1.15, stickiness=-0.3)),
        ),
    ),
    "摄影师请就位": TagSpec(
        "摄影师请就位", "摄影师请就位", "满足于呈现自己的宏观身体。", "关注点",
        effects=((CHANNEL_QUIP_PART, {
            "parts": ("身高", "腿长", "胸宽", "膝盖高度", "步长"),
        }),),
    ),
    "细节控": TagSpec(
        "细节控", "细节控", "满足于呈现自己的身体细节。", "关注点",
        effects=((CHANNEL_QUIP_PART, {
            "parts": ("食指长度", "手掌长度", "食指直径", "指纹宽度", "指缝宽度"),
        }),),
    ),
    "尺寸焦虑症": TagSpec(
        "尺寸焦虑症", "尺寸焦虑症", "不想被抓住分析身体尺寸的机会。", "自我呈现",
        effects=((CHANNEL_QUIP_ORDER, {"shuffle": True}),),
    ),
}


def known_tags() -> List[str]:
    """已登记标签 id 列表（保持登记顺序）。"""
    return list(TAG_SPECS.keys())


def tag_hint(tag_id: str) -> str:
    """标签提示文案；未登记标签返回空串。"""
    spec = TAG_SPECS.get(tag_id)
    return spec.hint if spec is not None else ""


def effects_for(tag_id: str) -> Tuple[Tuple[str, Mapping[str, Any]], ...]:
    """标签的全部通道效果；未登记标签返回空元组（惰性）。"""
    spec = TAG_SPECS.get(tag_id)
    return spec.effects if spec is not None else ()


def has_channel(tag_id: str, channel: str) -> bool:
    """标签在指定通道上是否有登记效果。"""
    return any(eff_channel == channel
               for eff_channel, _ in effects_for(tag_id))


def channel_effects(
        selected_tags: Iterable[str],
        channel: str) -> List[Tuple[str, Mapping[str, Any]]]:
    """按选中标签的首次出现顺序收集该通道效果。

    未登记标签、无该通道的标签与重复标签跳过；返回 ``[(tag_id, params)]``。
    """
    out: List[Tuple[str, Mapping[str, Any]]] = []
    seen = set()
    for tag in selected_tags or ():
        if tag in seen:
            continue
        seen.add(tag)
        for eff_channel, params in effects_for(tag):
            if eff_channel == channel:
                out.append((tag, params))
    return out
