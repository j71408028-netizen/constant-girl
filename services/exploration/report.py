# -*- coding: utf-8 -*-
"""报告引擎：把角色状态演化为一份**结构化**报告数据。

由 ``core/context.py`` 的 ``ExplorationContext`` 按职责抽出（阶段 3.1 / S2）。

它和 ``report_text`` 的分界：本模块产出结构化数据（对比项、quip 结果、伤亡、
坐标、地址规划），**不做**任何面向人的排版；``report_text`` 才拼文本。

``generate()`` 开头把 ``catalog`` 上的易变字段（``merged_landmarks`` / ``quips`` /
``detail_pools``）取成局部变量——它们会被 ``update_styles()`` 整体替换，每次调用
都重新取一次即可，绝不要在 ``__init__`` 里缓存。地标地址与耐久键一律向
``AddressPlanner`` 取（其背后是 ``AddressIndex`` 的单一解析结果）。
"""

import copy
import datetime
import random
import re
from typing import List

from core.behavior_runtime import behavior_const, get_runtime
from core.logic import (
    ALL_PART_NAMES, format_size, get_size_category,
    get_comparisons, compute_casualty, compute_environment_factor,
)
from core.models import durability_of, is_indestructible
from core.resource_spec import DEFAULT_CONTENT_RATING
from services.character.spatial import SpatialProfile, priors_for_tags
from services.exploration.quips import (
    comparison_lines, replace_quip_tags, select_quip_selection,
)
from services.exploration.report_events import apply_report_slot_event
from services.axis_track import axis_projection

# 报告引擎的伤亡 / 耐久模型参数（常量钩子的 key 是公开契约；消费一律走
# resolve_value，此处不保留模块级名字）。终局坐标锁 (4, 4)、突破的 will
# 门控与直通语义不开放（核心不变式 / 策略契约）。
behavior_const("report", "model.breakthrough_scale", 1.0,
               layer="infra", contract="data")
behavior_const("report", "model.durability_damage_scale", 0.1,
               layer="infra", contract="data")
behavior_const("report", "model.worn_threshold", 0.5,
               layer="infra", contract="data")
behavior_const("report", "model.step_fallback", 0.05,
               layer="infra", contract="data")
behavior_const("report", "model.env_factor_fallback", 0.3,
               layer="infra", contract="data")


def _model_value(key: str) -> float:
    """report.model.* 常量钩子的有效值（覆盖优先于注册默认值）。"""
    return float(get_runtime().resolve_value(key))


def breakthrough_prob(greed: float, will: bool, attempts: int) -> float:
    """终局坐标突破概率：仅意愿角色参与，贪婪与已尝试次数线性抬升。"""
    if not will:
        return 0.0
    return min(1.0, _model_value("report.model.breakthrough_scale")
               * (greed / 100.0) * (attempts + 1))


def durability_damage(ratio: float, height_ratio: float,
                      destruction: float) -> float:
    """独特地标单次耐久伤害：对比倍率 × 身高比² × 破坏性 × 伤害系数。"""
    return (ratio * (height_ratio ** 2) * destruction
            * _model_value("report.model.durability_damage_scale"))


def axis_durability_damage(ratio: float, contact: float,
                           regard: float) -> float:
    """新轨独特地标单次耐久伤害：接触线宽 × 俯视 × 伤害系数。

    ``ratio`` 为接触部位线性尺寸 / 地标尺寸，作接触线宽代理；去掉旧式
    ``height_ratio²``，示人不进入耐久。三轴在消费前统一取观测下限 0.5。
    """
    return (ratio * (max(0.5, contact) / 2.5) * max(0.5, regard)
            * _model_value("report.model.durability_damage_scale"))


def is_worn(durability: float) -> bool:
    """耐久是否低到标注「（残破的）」。"""
    return durability < _model_value("report.model.worn_threshold")


class ReportEngine:
    """报告生成引擎（无编排、无持久化）。"""

    def __init__(self, catalog, addresses, arbiter=None):
        self.catalog = catalog
        self.addresses = addresses
        self.arbiter = arbiter

    def generate(self, core_state: dict, selected_quip_styles: List[str],
                 axis_runtime=None) -> dict:
        """生成一份报告；``axis_runtime`` 非空时走新轨三轴事件链。

        新轨下本方法只消费运行态、选出描述后交给 ``apply_report_slot_event``
        推进并返回事件后的运行态；调用方负责把最终坐标 / 日志写回角色快照。
        ``axis_runtime is None`` 时完全走旧两轴路径，逐位不变。
        """
        settings = self.catalog.settings
        quip_repo = self.catalog.quip_repo
        merged_landmarks = self.catalog.merged_landmarks
        quips = self.catalog.quips
        detail_pools = self.catalog.detail_pools
        state_service = self.catalog.state_service

        curr_intrusion = core_state["base_intrusion"]
        curr_destruction = core_state["base_destruction"]
        # 新轨下旧二维字段只是展示投影，不参与事件推进；用三轴坐标初始化。
        if axis_runtime is not None:
            curr_intrusion, curr_destruction = axis_projection(
                axis_runtime.state.coordinates)
        name = core_state["name"]
        # 描述条目的 {nick} 填实际称呼（core 字典由快照侧带来）；旧档字段为空
        # 时回落到姓名，账号名不进称呼链
        nick = (core_state.get("appellation") or core_state["name"])
        height = core_state["height"]
        body_parts = core_state["body_parts"]
        personality_obj = core_state["personality_obj"]
        preset_obj = core_state["preset_obj"]
        selected_tags = core_state["selected_tags"]
        greed = core_state["greed"]
        will = core_state["will"]
        # 当前介入/破坏深度：未在 core_state 提供时沿用性格初始深度
        curr_depth_intrusion = core_state.get("depth_intrusion",
                                             personality_obj.depth_intrusion)
        curr_depth_destruction = core_state.get("depth_destruction",
                                               personality_obj.depth_destruction)

        comparison_order = settings.get("comparison_order", "match")
        comparison_count = settings.get("comparison_count", 5)
        selected_parts = settings.get("selected_parts", ALL_PART_NAMES.copy())

        blocked_words = settings.get("blocked_words", [])
        candidates = get_comparisons(
            merged_landmarks,
            body_parts,
            order=comparison_order,
            limit=max(comparison_count * 8, 100),
            selected_tags=selected_tags,
            skip_base_prob=personality_obj.skip_base_prob,
            selected_parts=selected_parts,
            blocked_words=blocked_words,
        )

        landmark_durability = core_state.get("landmark_durability", {})
        landmark_addresses = dict(core_state.get("landmark_addresses") or {})
        # 选取仲裁：车道窗口 / 近匹配提拔 / 档案权重（硬闸口径同原规划器）
        profile = core_state.get("spatial_profile") or SpatialProfile(
            priors=priors_for_tags(selected_tags or []))
        size_cat = get_size_category(height)
        arbitration = self.arbiter.arbitrate(
            candidates,
            core_state.get("position") or "",
            height,
            landmark_durability,
            profile=profile,
            skip_base_prob=personality_obj.skip_base_prob,
            coords=(curr_intrusion, curr_destruction),
            size_cat=size_cat,
        )
        position_now = arbitration["position"] or core_state.get("position") or ""
        stuck = arbitration["stuck"]
        if stuck is not None:
            return {
                **core_state,
                "comparisons": [],
                "quip_results": [],
                "total_casualties": 0.0,
                "curr_intrusion": curr_intrusion,
                "curr_destruction": curr_destruction,
                "depth_intrusion": curr_depth_intrusion,
                "depth_destruction": curr_depth_destruction,
                "size_cat": size_cat,
                "position": position_now,
                "engaged": arbitration["engaged"],
                "stuck": stuck,
                "coverage": arbitration["coverage"],
            }
        chosen = arbitration["chosen"]
        comparisons = [r.cand for r in chosen]

        quips_working = copy.deepcopy(quips)
        locked_coords = {(4, 4)}
        breakthrough_attempts = 0
        previous_frequency = None   # 上一次匹配地标的风貌（unique/common）；首次匹配视为切换

        enable_confusion = settings.get("enable_confusion", False)
        rate_factor = settings.get("quip_rate_factor", 1.0)
        cumulative_actual = 0.0
        cumulative_base = 0.0

        style_meta_cache = {}
        for st in selected_quip_styles:
            style_meta_cache[st] = quip_repo.load_meta(st)

        quip_results = []
        total_casualties = 0.0
        has_quips = bool(quips)
        # 新轨事件日志时间戳：整份报告共用一次取值，保证同种子可复算。
        event_at = datetime.datetime.now().isoformat()

        for idx, ruling in enumerate(chosen):
            comp = ruling.cand
            if curr_intrusion == 0:
                curr_intrusion = random.randint(1, 4)
            if curr_destruction == 0:
                curr_destruction = random.randint(1, 4)

            # 地标风貌切换（首次匹配视为切换到该风貌）时按性格敏感值调整坐标。
            # 新轨停用：旧切换没有登记事件类型，硬接会重新引入方向向量；
            # 如以后需要，先在 EVENT_TYPES 登记再调用。
            frequency = comp["landmark"].frequency
            if axis_runtime is None and frequency != previous_frequency:
                curr_intrusion, curr_destruction = state_service.apply_landmark_switch(
                    personality_obj, curr_intrusion, curr_destruction, frequency)
                previous_frequency = frequency

            part = comp["part"]
            ratio = comp["ratio"]
            if comp["landmark"].frequency == "unique":
                lm = comp["landmark"]
                suffix = "高" if lm.dimension == "vertical" else (
                    "长" if lm.horizontal_type == "length" else "宽")
                size_str = format_size(comp['size'], base_size=height)
                lm_key = self.addresses.durability_key(lm)
                lm_addr = self.addresses.landmark_address(lm)
                if lm_addr:
                    landmark_addresses[lm_key] = lm_addr
                durability = durability_of(landmark_durability, lm_key, lm)
                height_ratio = height / lm.size
                if is_indestructible(lm):
                    # 叙事上不允许损坏的地标不扣耐久；旧存档里扣过的记录一并归位，
                    # 否则改标记之后它仍会停在「残破且不入选」。
                    if lm_key in landmark_durability:
                        landmark_durability[lm_key] = 1.0
                else:
                    if axis_runtime is not None:
                        # 新轨耐久：接触线宽 × 俯视，示人不进入；三轴取观测下限。
                        coords_now = axis_runtime.state.coordinates
                        durability -= axis_durability_damage(
                            ratio, coords_now[0], coords_now[2])
                    else:
                        durability -= durability_damage(ratio, height_ratio,
                                                        curr_destruction)
                    landmark_durability[lm_key] = durability
                durability_suffix = "（残破的）" if is_worn(durability) else ""
                compare_text = f"    └─ 约等于{lm.name}{durability_suffix}{suffix}度的{ratio:.2f}倍"
            else:
                # 非唯一地标的措辞与挂件版共用一份，见 logic.comparison_lines
                size_str, compare_text = comparison_lines(comp, height)

            quip_text = ""
            quip_style = ""
            coord = None
            actual_step = 0
            selected_rating = DEFAULT_CONTENT_RATING
            _check_terminal_gate = False

            if has_quips:
                _lane_kwargs = {"lanes": ruling.lanes}
                if ruling.env_estimate is not None:
                    _lane_kwargs["env_estimate"] = ruling.env_estimate
                selection, cumulative_actual, cumulative_base = select_quip_selection(
                    size_cat, curr_intrusion, curr_destruction,
                    quips_working, locked_coords,
                    cumulative_actual, cumulative_base, rate_factor,
                    step_index=idx,
                    selected_tags=selected_tags,
                    skip_base_prob=personality_obj.skip_base_prob,
                    posture_list=comp["posture"],
                    blocked_words=blocked_words,
                    axis_coordinates=(axis_runtime.state.coordinates
                                      if axis_runtime is not None else None),
                    **_lane_kwargs
                )
                if selection is None:
                    quip_text = "尺寸通过远程测量取得，尚未收集到事件记录。"
                    quip_style = ""
                else:
                    quip_text = selection.text
                    quip_style = selection.style
                    coord = selection.coord
                    actual_step = selection.step
                    selected_rating = selection.rating
                    if quip_style:
                        arbitration["coverage"].setdefault(
                            "fired_styles", []).append(quip_style)
                    quip_text = quip_text.replace('{name}', name).replace('{nick}', nick)
                    allow_confusion_map = {}
                    if quip_style and quip_style in style_meta_cache:
                        meta = style_meta_cache[quip_style]
                        custom_types = meta.get("custom_types", {})
                        for letter in ("c", "d", "e"):
                            if letter in custom_types:
                                allow_confusion_map[letter] = custom_types[letter].get("allow_confusion", False)
                    quip_text = replace_quip_tags(
                        quip_text, quip_style, size_cat,
                        detail_pools, quips_working=quips_working,
                        intr=curr_intrusion, dest=curr_destruction,
                        enable_confusion=enable_confusion,
                        allow_confusion_map=allow_confusion_map
                    )
                    quip_text = quip_text.replace('{name}', name).replace('{nick}', nick)
                    quip_text = re.sub(r'\s*\[summary:.*?\]', '', quip_text)

            axis_slot_fields = None
            if axis_runtime is not None:
                # 新轨：选中条目才产生事件并写日志；未选中 / 占位不推进。
                if selection is not None:
                    slot_event = apply_report_slot_event(
                        axis_runtime, selection, height, at=event_at,
                        step_fallback=_model_value("report.model.step_fallback"),
                        env_factor_fallback=_model_value(
                            "report.model.env_factor_fallback"))
                    axis_runtime = slot_event.runtime
                    axis_slot_fields = slot_event.slot_fields
                    # 旧二维字段保留为展示投影，供旧报告文本 / 图表 / 终局门读取。
                    curr_intrusion, curr_destruction = axis_projection(
                        axis_runtime.state.coordinates)
                    _check_terminal_gate = True
                else:
                    _check_terminal_gate = False
            elif quip_text is not None:
                _check_terminal_gate = True
                # 旧轨推进逐位不变。
                curr_intrusion, curr_destruction = state_service.advance_coordinates(
                    personality_obj, curr_intrusion, curr_destruction, actual_step,
                    depth_intrusion=curr_depth_intrusion,
                    depth_destruction=curr_depth_destruction)
                # 深度演化（演化坐标后）：先按步进扣除 深度 -= 步进 × 敏感/重力，
                # 再向初始值恢复 0.2*个性强度 的比例差值，并叠加不适应性衰减
                # （坐标达到 0.5/4.5 后深度向 0 收敛）
                curr_depth_intrusion, curr_depth_destruction = \
                    state_service.evolve_depths(
                        personality_obj, curr_depth_intrusion, curr_depth_destruction,
                        actual_step,
                        intrusion=curr_intrusion, destruction=curr_destruction)

            # 终局门：新轨沿用投影坐标达旧 (4,4) 邻域 + 旧突破概率（U1a 兼容口径），
            # 与示人锁是两件事；旧轨逻辑原样。
            if (_check_terminal_gate and (4, 4) in locked_coords
                    and curr_intrusion >= 4.0 and curr_destruction >= 4.0):
                prob = breakthrough_prob(greed, will, breakthrough_attempts)
                if random.random() < prob:
                    locked_coords.remove((4, 4))
                else:
                    breakthrough_attempts += 1

            if axis_slot_fields is not None:
                effective_step = axis_slot_fields["step"]
                env_factor = axis_slot_fields["environment_factor"]
                casualty_increase = axis_slot_fields["casualty_increase"]
            else:
                effective_step = (actual_step if actual_step > 0
                                  else _model_value("report.model.step_fallback"))
                env_factor = (compute_environment_factor(quip_text) if quip_text
                              else _model_value("report.model.env_factor_fallback"))
                casualty_increase = compute_casualty(
                    height, effective_step, curr_destruction, quip_text or "", env_factor)
            total_casualties += casualty_increase

            slot_result = {
                "part": part,
                "size_str": size_str,
                "compare_text": compare_text,
                "quip_text": quip_text,
                "quip_style": quip_style,
                # 条目级展示分级，只供展示层解析；不参与上面的任何结算。
                "rating": selected_rating,
                "intrusion": curr_intrusion,
                "destruction": curr_destruction,
                "coord": coord,
                "environment_factor": env_factor,
                "step": effective_step,
                "casualty_increase": casualty_increase
            }
            if axis_slot_fields is not None:
                # 三轴字段并入槽位（供展示层与 trace）；旧字段保留投影值。
                slot_result.update(axis_slot_fields)
            quip_results.append(slot_result)

        return {
            **core_state,
            "comparisons": comparisons,
            "quip_results": quip_results,
            "curr_intrusion": curr_intrusion,
            "curr_destruction": curr_destruction,
            "depth_intrusion": curr_depth_intrusion,
            "depth_destruction": curr_depth_destruction,
            "total_casualties": total_casualties,
            "size_cat": size_cat,
            "style_meta_cache": style_meta_cache,
            "landmark_durability": landmark_durability,
            "landmark_addresses": landmark_addresses,
            "position": position_now,
            "engaged": arbitration["engaged"],
            "stuck": None,
            # 仲裁可解释性数据（P4a 只落数据不落 UI）
            "coverage": arbitration["coverage"],
            "promotions": arbitration["promotions"],
            # 新轨事件链结束后的运行态，供调用方写回角色快照；旧轨为 None。
            "axis_runtime": axis_runtime if axis_runtime is not None else None,
        }
