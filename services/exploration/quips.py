"""报告侧的描述（quip）机制：预定义标签、标记替换、预算选句、解锁描述与对比行文案。

描述（quip）原是基础能力，副本移除描述注入后只剩报告管线消费，
自 ``core/logic`` 迁入本模块。

``@behavior_hook`` 的 scope ``"logic"`` 是已部署行为包的公开契约：行为包按
字面量 key（``logic.<名称>``）引用钩子，与文件位置无关，不得改名或改语义。
共用的底座（
``get_comparisons`` / ``contains_blocked_word`` / ``compute_environment_factor``）
仍在 ``core/logic``，此处按需引用。
"""

import math
import random
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from core.behavior_runtime import behavior_const, behavior_hook, get_runtime
from core.logic.simulation import compute_environment_factor
from core.logic.sizing import format_size
from core.logic.text import contains_blocked_word
from core.personality_tags import (
    CHANNEL_QUIP_DRESS, channel_effects, known_tags,
)
from core.resource_spec import DEFAULT_CONTENT_RATING
from core.shallow_layer import DEFAULT_EVENT_TYPE
from services.exploration.axis_selection import axis_pool_distance

PREDEFINED_TAGS = behavior_const("logic", "PREDEFINED_TAGS", known_tags(),
                                 layer="content", contract="data")


def get_predefined_tags() -> List[str]:
    """返回预定义标签列表（可被行为包通过覆盖 ``logic.PREDEFINED_TAGS`` 定制）。

    行为包既可注册一个返回标签列表的可调用对象，也可直接注册列表本身。
    """
    return list(get_runtime().resolve_value("logic.PREDEFINED_TAGS"))


@behavior_hook("logic", "replace_quip_tags")
def replace_quip_tags(
    quip_text: str,
    style: str,
    size_cat: str,
    detail_pools: Dict,
    quips_working: Dict = None,
    intr: float = None,
    dest: float = None,
    enable_confusion: bool = False,
    allow_confusion_map: Dict[str, bool] = None,
) -> str:
    """根据内容池替换描述中的 [类型:编号:文本] 标记。"""
    if not detail_pools or size_cat not in detail_pools:
        return quip_text

    pool_cat = detail_pools[size_cat].get(style, {})

    def replacer(match):
        letter = match.group(1)
        num = match.group(2)
        orig_text = match.group(3)
        if orig_text.strip().upper() == "MARK":
            return ""

        use_confusion = (
            enable_confusion
            and quips_working is not None
            and intr is not None
            and dest is not None
            and allow_confusion_map is not None
            and allow_confusion_map.get(letter, False)
        )

        if use_confusion:
            matrix = quips_working.get(size_cat, {})
            if not matrix:
                candidates = pool_cat.get(letter, {}).get(num, [])
                return random.choice(candidates) if candidates else orig_text

            coords_with_dist = []
            for (i, d), quip_list in matrix.items():
                if not quip_list:
                    continue
                dist = math.hypot(i - intr, d - dest)
                if dist <= 2.0:
                    coords_with_dist.append(((i, d), dist))

            if not coords_with_dist:
                candidates = pool_cat.get(letter, {}).get(num, [])
                return random.choice(candidates) if candidates else orig_text

            num_weight = {}
            for (i, d), dist in coords_with_dist:
                weight = math.exp(-dist)
                quip_list = matrix.get((i, d), [])
                for qdict in quip_list:
                    if qdict.get("style") != style:
                        continue
                    text = qdict.get("text", "")
                    pattern = r'\[{}:(\d+):[^\]]*\]'.format(letter)
                    for m in re.finditer(pattern, text):
                        n = m.group(1)
                        num_weight[n] = num_weight.get(n, 0.0) + weight

            if not num_weight:
                candidates = pool_cat.get(letter, {}).get(num, [])
                return random.choice(candidates) if candidates else orig_text

            total = sum(num_weight.values())
            if total == 0:
                selected_num = num
            else:
                r = random.random() * total
                cum = 0.0
                selected_num = num
                for n, w in num_weight.items():
                    cum += w
                    if r <= cum:
                        selected_num = n
                        break

            candidates = pool_cat.get(letter, {}).get(selected_num, [])
            return random.choice(candidates) if candidates else orig_text
        else:
            candidates = pool_cat.get(letter, {}).get(num, [])
            return random.choice(candidates) if candidates else orig_text

    return re.sub(r'\[([a-e]):(\d+):([^\]]+)\]', replacer, quip_text)


# 环境一致性软权重（选取仲裁器传入槽位估计，Q1 剩余①）：
#   加分 = 权重 × (1 - |文本因子 - 槽位估计| / 值域全宽)，偏差越大越趋零；
#   零证据时槽位估计为 None，软权重整体缺席（零证据零权重）。
# 两参数是 report.model.* 常量钩子（行为包可覆盖，消费时读取有效值）
behavior_const("report", "model.env_consistency", 0.5,
               layer="infra", contract="data")
behavior_const("report", "model.env_dev_range", 1.4,
               layer="infra", contract="data")   # 因子值域 [0.1, 1.5] 全宽


def _report_model(key: str) -> float:
    """report.model.* 常量钩子的有效值（float）。"""
    return float(get_runtime().resolve_value(key))


def _quip_candidates(
        size_cat: str,
        intrusion_val: float,
        destruction_val: float,
        quips_working: Dict,
        locked_coords: Set,
        selected_tags: Optional[List[str]],
        skip_base_prob: float,
        posture_list: Optional[List[int]],
        blocked_words: Optional[List[str]],
        lanes: Optional[List],
        item_filter: Optional[Callable[[Dict], bool]] = None,
        axis_coordinates: Optional[Sequence[float]] = None,
) -> List:
    """资格过滤（裁定级）：车道窗口 / 坐标邻域 / 屏蔽词 / tag / 姿态。

    返回 ``[(coord, quip, dist)]``；只筛不取，不消费 ``quips_working``。
    窗口外风格、邻域外坐标、屏蔽词命中、tag / 姿态不符的条目一律不入池。
    ``item_filter`` 为可选的条目级资格谓词（如示人锁），在近邻直通与常规
    邻域两条路径上都经 ``_is_usable_quip`` 统一生效；缺省不改变旧行为。

    ``axis_coordinates`` 非空时走新轨三轴适用状态过滤：条目的
    ``axis_applicable`` 命中当前三轴坐标邻域才入池，``dist`` 也取三轴距离；
    返回的 ``coord`` 仍是旧二维键（供仲裁 / 展示 / 终局门读投影），矩阵形状
    不变。缺省时完全走旧二维邻域路径，逐位不变。
    """
    lane_weights = {s: w for s, w in lanes} if lanes is not None else None
    matrix = quips_working.get(size_cat, {})
    if not matrix:
        return []

    nearest_coord = (round(intrusion_val), round(destruction_val))
    nearest_list = matrix.get(nearest_coord)
    use_only_nearest = (
            nearest_coord not in locked_coords
            and nearest_list is not None
            and len(nearest_list) > 15
    )

    def _is_usable_quip(q) -> bool:
        if not isinstance(q, dict):
            return False
        if item_filter is not None and not item_filter(q):
            return False
        if lane_weights is not None and q.get("style", "") not in lane_weights:
            return False
        return not contains_blocked_word(q.get("text", ""), blocked_words)

    candidates = []
    if axis_coordinates is not None:
        # 新轨三轴适用状态过滤：逐条按 axis_applicable 命中当前三轴邻域。
        # 矩阵形状与返回坐标键不变（仍是旧二维投影），只换命中判据与距离。
        for coord, quip_list in matrix.items():
            if coord in locked_coords:
                continue
            for q in quip_list:
                dist = axis_pool_distance(
                    axis_coordinates, q.get("axis_applicable"))
                if dist > 2.0:
                    continue
                if _is_usable_quip(q):
                    candidates.append((coord, q, dist))
    else:
        if use_only_nearest:
            dist = math.hypot(nearest_coord[0] - intrusion_val, nearest_coord[1] - destruction_val)
            for q in nearest_list:
                if _is_usable_quip(q):
                    candidates.append((nearest_coord, q, dist))
        if not use_only_nearest or not candidates:
            for (i, d), quip_list in matrix.items():
                if (i, d) in locked_coords:
                    continue
                dist = math.hypot(i - intrusion_val, d - destruction_val)
                if dist <= 2.0:
                    for q in quip_list:
                        if _is_usable_quip(q):
                            candidates.append(((i, d), q, dist))

    if not candidates:
        return []

    if selected_tags and skip_base_prob > 0:
        dress_effects = channel_effects(selected_tags, CHANNEL_QUIP_DRESS)
        if dress_effects:
            preferred_marks = {
                str(params.get("mark")) for _, params in dress_effects
            }
            N = len(selected_tags)
            P = skip_base_prob / (N + 3)
            filtered = []
            for coord, q, dist in candidates:
                text = q['text']
                pattern = r'\[([a-e]):(\d+):[^\]]*\]'
                marks = re.findall(pattern, text)
                a_marks = [(letter, num) for letter, num in marks if letter == 'a']
                if not a_marks:
                    filtered.append((coord, q, dist))
                else:
                    a_nums = {num for _, num in a_marks}
                    if a_nums & preferred_marks:
                        filtered.append((coord, q, dist))
                    elif random.random() >= len(dress_effects) * P:
                        filtered.append((coord, q, dist))
            candidates = filtered

    if not candidates:
        return []

    if posture_list is not None and len(posture_list) > 0:
        filtered2 = []
        posture_set = set(posture_list)
        for coord, q, dist in candidates:
            text = q['text']
            pattern_b = r'\[b:(\d+):[^\]]*\]'
            b_nums = {int(num) for num in re.findall(pattern_b, text)}
            if b_nums and not (posture_set & b_nums):
                continue
            filtered2.append((coord, q, dist))
        candidates = filtered2
    return candidates


@dataclass(frozen=True)
class QuipSelection:
    """一次描述选取的结果条目（含条目级元数据，供报告槽位事件链消费）。

    ``type`` / ``rating`` 只作为条目属性透传：缺列按 ``general`` 补齐，不参与
    候选资格过滤、打分或步进预算。后续 2.2 的共享条目对象可直接吸收这几个字段，
    渲染侧仍由展示策略单独判断能否展示 ``rating``。
    """

    text: str
    style: str
    type: str
    rating: str
    coord: Tuple[int, int]
    step: float
    base_step: float


def select_quip_selection(
        size_cat: str,
        intrusion_val: float,
        destruction_val: float,
        quips_working: Dict,
        locked_coords: Set,
        cumulative_actual: float,
        cumulative_base: float,
        rate_factor: float = 1.0,
        step_index: int = 0,
        selected_tags: Optional[List[str]] = None,
        skip_base_prob: float = 0.0,
        posture_list: Optional[List[int]] = None,
        blocked_words: Optional[List[str]] = None,
        lanes: Optional[List] = None,
        env_estimate: Optional[float] = None,
        item_filter: Optional[Callable[[Dict], bool]] = None,
        axis_coordinates: Optional[Sequence[float]] = None,
) -> Tuple[Optional[QuipSelection], float, float]:
    """按坐标邻域与步进预算选一条描述，返回 ``(选中条目, 实际累计, 基准累计)``。

    资格过滤（车道窗口 / 邻域 / 屏蔽词 / tag / 姿态）已拆到
    ``_quip_candidates``，裁定级语义集中在那里，本函数不再接受行为包覆盖。
    车道权重 ``lanes`` 在此转为文本加分（软权重，只调优先序）；``env_estimate``
    是槽位环境估计，偏差越小加分越高，同样不做硬闸。选中的条目仍从
    ``quips_working`` 就地移除；未选中时返回 ``None`` 且累计值不变。
    ``item_filter`` 透传给 ``_quip_candidates`` 做条目级资格过滤。
    """
    candidates = _quip_candidates(
        size_cat, intrusion_val, destruction_val, quips_working, locked_coords,
        selected_tags, skip_base_prob, posture_list, blocked_words, lanes,
        item_filter=item_filter, axis_coordinates=axis_coordinates)
    if not candidates:
        return None, cumulative_actual, cumulative_base

    lane_weights = {s: w for s, w in lanes} if lanes is not None else None
    matrix = quips_working.get(size_cat, {})
    steps = [q['step'] for _, q, _ in candidates]
    base_step = sorted(steps)[len(steps) // 2]

    budget = cumulative_actual - cumulative_base * rate_factor
    norm = max(1.0, step_index + 1)
    clamp_val = max(-0.4, min(0.4, budget / (norm * 0.2)))
    p = 0.5 - clamp_val
    candidates_sorted = sorted(candidates, key=lambda x: x[1]['step'])
    target_idx = int(p * len(candidates_sorted))
    target_idx = max(0, min(len(candidates_sorted) - 1, target_idx))
    target_step = candidates_sorted[target_idx][1]['step']

    scored = []
    for coord, q, dist in candidates:
        step_diff = abs(q['step'] - target_step)
        step_score = step_diff / 1.0
        # 车道加分：exact > cover > free（仲裁分层），只在同池内调整优先序
        lane_bonus = lane_weights.get(q.get("style", ""), 0.0) if lane_weights else 0.0
        # 环境一致性加分：文本因子与槽位估计偏差越小加分越高（单次采样，
        # 容忍 hook 随机性）；与车道加分同走减分-夹取非负路径
        env_bonus = 0.0
        if env_estimate is not None:
            dev = abs(compute_environment_factor(q.get("text", "")) - env_estimate)
            env_bonus = (_report_model("report.model.env_consistency")
                         * max(0.0, 1.0 - dev / _report_model(
                             "report.model.env_dev_range")))
        score = dist * 2.0 + step_score - lane_bonus - env_bonus
        scored.append((score, coord, q, dist))

    scored.sort(key=lambda x: x[0])
    top_n = scored[:5]

    min_score = top_n[0][0]
    # 车道加分可能把分数拉成负值，权重一律夹取非负——否则总权重 ≤ 0 时
    # 会落入 random.choice 分支，加权的确定性失效
    weights = [max(0.0, min_score - s[0] + 1e-6) for s in top_n]
    total_weight = sum(weights)
    if total_weight <= 0:
        chosen = random.choice(top_n)
    else:
        chosen = random.choices(top_n, weights=weights, k=1)[0]

    _, coord, selected_q, dist = chosen
    actual_step = selected_q['step']

    quip_list = matrix.get(coord, [])
    for idx, item in enumerate(quip_list):
        if item is selected_q:
            quip_list.pop(idx)
            break

    new_cumulative_actual = cumulative_actual + actual_step
    new_cumulative_base = cumulative_base + base_step
    selection = QuipSelection(
        text=selected_q['text'],
        style=selected_q.get('style', ''),
        type=str(selected_q.get('type') or DEFAULT_EVENT_TYPE),
        rating=str(selected_q.get('rating') or DEFAULT_CONTENT_RATING),
        coord=coord,
        step=actual_step,
        base_step=base_step,
    )
    return selection, new_cumulative_actual, new_cumulative_base


def select_quip_with_budget(
        size_cat: str,
        intrusion_val: float,
        destruction_val: float,
        quips_working: Dict,
        locked_coords: Set,
        cumulative_actual: float,
        cumulative_base: float,
        rate_factor: float = 1.0,
        step_index: int = 0,
        selected_tags: Optional[List[str]] = None,
        skip_base_prob: float = 0.0,
        posture_list: Optional[List[int]] = None,
        blocked_words: Optional[List[str]] = None,
        lanes: Optional[List] = None,
        env_estimate: Optional[float] = None,
        item_filter: Optional[Callable[[Dict], bool]] = None,
        axis_coordinates: Optional[Sequence[float]] = None,
) -> Tuple[Optional[str], Optional[str], Optional[Tuple[int, int]], float, float, float]:
    """旧 6 元组接口：委托 :func:`select_quip_selection`，选取与随机顺序不变。"""
    selection, new_actual, new_base = select_quip_selection(
        size_cat, intrusion_val, destruction_val, quips_working, locked_coords,
        cumulative_actual, cumulative_base, rate_factor=rate_factor,
        step_index=step_index, selected_tags=selected_tags,
        skip_base_prob=skip_base_prob, posture_list=posture_list,
        blocked_words=blocked_words, lanes=lanes, env_estimate=env_estimate,
        item_filter=item_filter, axis_coordinates=axis_coordinates)
    if selection is None:
        return None, None, None, 0.0, new_actual, new_base
    return (selection.text, selection.style, selection.coord, selection.step,
            new_actual, new_base)


@behavior_hook("logic", "build_size_description")
def build_size_description(quip_result: dict) -> str:
    """由报告正文中的一条尺寸对比结果构造解锁描述（使用对应的事件描述 quip）。"""
    quip_text = (quip_result.get("quip_text") or "").strip()
    if quip_text:
        return quip_text
    size_str = quip_result.get("size_str", "")
    compare_text = quip_result.get("compare_text", "")
    compare_text = compare_text.strip().lstrip("└─ ").strip()
    if compare_text:
        return f"{size_str}，{compare_text}"
    return size_str


def comparison_lines(comp: Dict, height: float) -> Tuple[str, str]:
    """把一条地标对比翻成报告里的两行文字，返回 ``(尺寸文本, 对比文本)``。

    报告正文与挂件版「身高对比」开场共用同一套措辞——两处各写一遍迟早会写歪。
    """
    landmark = comp["landmark"]
    size_str = format_size(comp["size"], base_size=height)
    ratio = comp["ratio"]
    suffix = "高" if landmark.dimension == "vertical" else (
        "长" if landmark.horizontal_type == "length" else "宽")
    if landmark.frequency == "unique":
        compare_text = f"    └─ 约等于{landmark.name}{suffix}度的{ratio:.2f}倍"
    elif ratio < 0.5:
        compare_text = f"    └─ 尚不足{landmark.name}的{suffix}度"
    elif ratio > 1.5:
        compare_text = f"    └─ 完全超过{landmark.name}的{suffix}度"
    else:
        compare_text = f"    └─ 相当于{landmark.name}的{suffix}度"
    return size_str, compare_text
