# -*- coding: utf-8 -*-
"""三轴默认性格影子表（2.x，供 evolution_dump.py 后续接入）。

本表由 ``StateService.axis_params_from_personality`` 对旧性格表/角点预设
机械迁移而来（见 .workbuddy/next-version/axis-model-design.md §7），再经人工
微调。它不进 ``data/``，不改 ``Personality`` 的字段，也不影响现行两轴路径；
只作为三轴模型影子验证的性格数据源。

字段（设计稿 §4.1）：
- baseline=(接触, 示人, 俯视)：每轴 [0.5,4.5] 或 None（作者未定，闲置不回落）。
  机械迁移取 接触=示人=旧 init_intrusion、俯视=旧 init_destruction；旧值 0 → None。
- r_in：入射反馈增益（原 sensitivity）。
- r_out：出射反馈增益（原 -gravity，符号已翻转）。
- sigma：个性强度（原 skip_base_prob）。
- p0：静息推进率（新增，机械迁移固定 1.0；0 = 显式静态角色）。
- gamma：行动点第三驱动强度（新增，机械迁移固定 0；标定后可开）。

微调提示：p0 / gamma / baseline 是设计稿标注的待标定项；r_in / r_out 的
符号口径已改，不要直接照抄旧敏感/重力手感。改完直接运行本文件可打印当前表。

``to_axis_params(row)`` 把一行转成 core.axis_model.AxisParams，供模拟循环使用。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):  # pragma: no cover - 老解释器 / 特殊管道
    pass

from core import axis_model as am  # noqa: E402


AXIS_PRESETS = {
    # ---------- 默认性格表（data/packs/materials/default/personalities.csv）----------
    "温柔": dict(baseline=(1.0, 1.5, 1.0), r_in=-0.5, r_out=0.0, sigma=3.0,
                 p0=0.5, gamma=0.0, note="悲悯与敬畏，文明缝隙中立足"),
    "适应": dict(baseline=(None, 1.0, 1.0), r_in=1.0, r_out=0.0, sigma=2.0,
                 p0=1.5, gamma=0.0, note="随波逐流，接受万物皆可踩踏"),
    "疏离": dict(baseline=(1.0, 1.0, 1.5), r_in=0.0, r_out=0.0, sigma=2.0,
                 p0=0.1, gamma=0.0, note="尺度断层，精准无视一切"),
    "迷糊": dict(baseline=(2.5, 2.0, 1.5), r_in=1.0, r_out=-0.5, sigma=2.0,
                 p0=0.1, gamma=0.0, note="迟钝巨响，无意识碾压"),
    "纯真": dict(baseline=(3.0, 2.5, 1.5), r_in=0.5, r_out=-1.5, sigma=3.0,
                 p0=0.5, gamma=0.0, note="孩子气、黏糊、缺乏善恶观"),
    "冷漠": dict(baseline=(2.0, 2.0, 2.0), r_in=0.0, r_out=0.5, sigma=3.0,
                 p0=0.0, gamma=0.0, note="众生平等的毁灭，行走的天灾"),
    "自信": dict(baseline=(2.0, 2.0, 2.0), r_in=0.5, r_out=-0.5, sigma=3.0,
                 p0=0.5, gamma=0.0, note="开朗融入背景，对破坏无感"),
    "不解": dict(baseline=(2.5, 2.5, 2.5), r_in=0.0, r_out=0.5, sigma=3.0,
                 p0=0.1, gamma=0.0, note="理智与混乱之间的徘徊者"),
    "好奇": dict(baseline=(2.5, 2.0, 2.5), r_in=1.5, r_out=-1.0, sigma=2.0,
                 p0=1.0, gamma=0.0, note="膨胀的探索欲，寻找新鲜感"),
    "狂妄": dict(baseline=(3.0, 2.0, 3.5), r_in=1, r_out=-0.5, sigma=3.0,
                 p0=1.0, gamma=0.0, note="以伟岸嘲笑秩序，视众生草芥"),
    "支配": dict(baseline=(3.0, 3.0, 3.0), r_in=0.5, r_out=-1.0, sigma=3.0,
                 p0=1.0, gamma=0.0, note="侵略意志与掌控感，刻意凌驾"),
    "沉溺": dict(baseline=(3.5, 3.5, 2.0), r_in=-1.5, r_out=0.5, sigma=4.0,
                 p0=1.0, gamma=0.0, note="扭曲怜爱与窒息索求，毁灭性包覆"),
    "悲观": dict(baseline=(3.5, 1.5, 1.5), r_in=-1.0, r_out=1.0, sigma=3.0,
                 p0=0.1, gamma=0.0, note="不敢直视受害者却无法停止毁灭"),
    "游戏": dict(baseline=(3.5, None, 2.5), r_in=0.0, r_out=-1.0, sigma=2.0,
                 p0=0.5, gamma=0.0, note="无目的恶意，随心所欲的破坏"),

    # ---------- 角点预设（旧深度机制已退役，note 记录语义漂移）----------
    "corner_all_pos": dict(baseline=(2.5, 2.5, 2.5), r_in=3.0, r_out=-3.0, sigma=5.0,
                           p0=1.0, gamma=0.0, note="全正驱动上界；旧'满强度/零衰减'语义已变"),
    "corner_all_neg": dict(baseline=(3.5, 3.5, 3.5), r_in=-3.0, r_out=3.0, sigma=0.5,
                           p0=1.0, gamma=0.0, note="全负驱动下界；旧'强衰减'语义已变"),
    "corner_zero_step": dict(baseline=(2.5, 2.5, 2.5), r_in=3.0, r_out=-3.0, sigma=3.0,
                             p0=1.0, gamma=0.0, note="旧靠 depth=0 压测；深度退役后与全正角点仅差 sigma"),
    "corner_max_strength": dict(baseline=(2.5, 2.5, 2.5), r_in=3.0, r_out=3.0, sigma=5.0,
                                p0=1.0, gamma=0.0, note="满个性强度；旧贴边不衰减语义已变"),
    "corner_min_strength": dict(baseline=(2.5, 2.5, 2.5), r_in=-3.0, r_out=3.0, sigma=0.0,
                                p0=1.0, gamma=0.0, note="零个性强度"),
    "corner_opposite_sg": dict(baseline=(2.5, 2.5, 2.5), r_in=3.0, r_out=3.0, sigma=5.0,
                               p0=1.0, gamma=0.0, note="迁移后与 max_strength 重合，待重设"),
    "corner_edge_init": dict(baseline=(4.5, 4.5, 0.5), r_in=3.0, r_out=3.0, sigma=5.0,
                             p0=1.0, gamma=0.0, note="初始坐标贴上下界"),
}


def table_names():
    """默认性格表的名字（不含角点），顺序与 personalities.csv 一致。"""
    return [key for key in AXIS_PRESETS if not key.startswith("corner_")]


def corner_keys():
    """角点预设的 key。"""
    return [key for key in AXIS_PRESETS if key.startswith("corner_")]


def to_axis_params(row: dict) -> am.AxisParams:
    """把表里的一行转成 core.axis_model.AxisParams。"""
    return am.AxisParams(
        baseline=tuple(row["baseline"]),
        inbound_feedback_gain=float(row["r_in"]),
        outbound_feedback_gain=float(row["r_out"]),
        personality_strength=float(row["sigma"]),
        resting_rate=float(row["p0"]),
        action_point_strength=float(row["gamma"]),
    )


def format_row(key: str, row: dict) -> str:
    base = tuple("未定" if v is None else f"{v:g}" for v in row["baseline"])
    return (f"{key:<20} 基线=({base[0]:>4},{base[1]:>4},{base[2]:>4})  "
            f"r_in={row['r_in']:>4}  r_out={row['r_out']:>4}  "
            f"sigma={row['sigma']:>3}  p0={row['p0']:g}  gamma={row['gamma']:g}")


if __name__ == "__main__":
    print("默认性格表：")
    for name in table_names():
        print("  " + format_row(name, AXIS_PRESETS[name]))
    print("\n角点预设：")
    for key in corner_keys():
        print("  " + format_row(key, AXIS_PRESETS[key]))
