import datetime
import math
from copy import deepcopy
from dataclasses import replace
from typing import Any, Dict, Optional, Tuple

from core import axis_model, shallow_layer
from core.models import CharacterSnapshot
from core.behavior_runtime import behavior_hook


def _legacy_coordinate(value: Any) -> float:
    """旧状态坐标清洗：0 / 非数值 → 中性 2.5，其余夹到 [0, 4.5]。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return axis_model.NEUTRAL_COORDINATE
    if not math.isfinite(number) or number == 0.0:
        return axis_model.NEUTRAL_COORDINATE
    return max(axis_model.MIN_COORDINATE, min(axis_model.MAX_COORDINATE, number))


def _parse_log_time(value: Any) -> Optional[datetime.datetime]:
    """日志时间戳解析：ISO 字符串 → 无时区 datetime；非法值返回 None。

    带时区的输入按 UTC 折算后去掉时区标记，避免与 ``now()`` 的朴素时间
    相减时抛 TypeError。
    """
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            value = datetime.datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    if not isinstance(value, datetime.datetime):
        return None
    if value.tzinfo is not None:
        value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return value


def save_dungeon_character(repo, state: CharacterSnapshot, *, creating=False):
    """副本使用独立快照，写入前核对宿主档案修订。"""
    disk = repo.load(state.giantess_id)
    if creating:
        if disk is not None:
            raise ValueError("同名角色档案已存在。")
    elif disk is None or disk.updated_at != state.updated_at:
        raise ValueError("角色档案已变更，无法覆盖保存。")
    repo.save(state)


def charge_dungeon_entry(repo, state: CharacterSnapshot, config, service=None) -> str:
    """两种入口共用。成功返回空串，扣费落盘前不改变调用方快照。"""
    try:
        cost = int(config.get("entry_action_cost", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        cost = 0
    if cost <= 0:
        return ""
    work = deepcopy(state)
    if not (service or StateService).consume_action_points(work, cost):
        return f"进入该副本需要 {cost} 行动点数，当前仅剩 {state.action_points} 点。"
    try:
        save_dungeon_character(repo, work)
    except Exception as exc:
        return f"副本入场扣费未能保存，已取消进入。{exc}"
    state.__dict__.update(vars(work))
    return ""


class StateService:
    """角色状态（坐标=介入度/破坏性、行动点数）操作的统一入口。

    坐标方法分两层：纯数值运算（clamp/shift/advance/decayed_coordinates，
    接受任意状态来源的数值，报告生成等字典流程也可直接使用），
    以及快照级操作（传入 CharacterSnapshot，有变化时向演化表追加一行）。
    行动点数的消耗/恢复/返还同样统一在此。

    两次结算之间的步进/伤亡/明细在
    :class:`OfflineService`（``services/character/offline.py``），主体计划由
    ``offline.recover_plan`` 产出；本类不保留恢复入口。

    末尾的「三轴模型」小节是 2.x 的新入口，直接委托 :mod:`core.axis_model`：
    接触/示人/俯视三轴坐标 + 入射/出射两反馈驱动（AP 门控权重）。它与上方
    旧两轴方法并存，行为包 key 独立；调用侧迁移完成前，两条路径互不影响。
    """

    # ==================== 坐标：纯数值运算 ====================

    @staticmethod
    @behavior_hook("StateService", "clamp_coordinates")
    def clamp_coordinates(intrusion: float, destruction: float) -> Tuple[float, float]:
        """把介入度/破坏性夹取到统一的 0.5~4.5 边界。"""
        return (max(0.5, min(4.5, intrusion)),
                max(0.5, min(4.5, destruction)))

    @staticmethod
    @behavior_hook("StateService", "shift_coordinates")
    def shift_coordinates(intrusion: float, destruction: float,
                          intrusion_delta: float,
                          destruction_delta: float) -> Tuple[float, float]:
        """按原始坐标增量平移坐标（副本结局增量等场景）。"""
        return StateService.clamp_coordinates(
            intrusion + intrusion_delta, destruction + destruction_delta)

    @staticmethod
    @behavior_hook("StateService", "advance_coordinates")
    def advance_coordinates(personality, intrusion: float, destruction: float,
                            step: float,
                            depth_intrusion: Optional[float] = None,
                            depth_destruction: Optional[float] = None,
                            ) -> Tuple[float, float]:
        """按故事步进推进坐标：坐标 += 步进 × 深度。

        未传入显式深度时沿用性格初始深度（旧行为，不演化深度）；
        传入显式深度（角色已演化的当前深度）时按该深度推进，
        供报告/副本等“深度随故事演化”的流程使用。调用方需在演化坐标后
        调用 evolve_depths（先扣除再向初始深度恢复）。
        """
        if personality is None:
            return intrusion, destruction
        si = personality.depth_intrusion if depth_intrusion is None else depth_intrusion
        sd = personality.depth_destruction if depth_destruction is None else depth_destruction
        return StateService.shift_coordinates(
            intrusion, destruction, si * step, sd * step)

    @staticmethod
    @behavior_hook("StateService", "evolve_depths")
    def evolve_depths(personality, depth_intrusion: float, depth_destruction: float,
                          step: float,
                          intrusion: Optional[float] = None,
                          destruction: Optional[float] = None,
                          ) -> Tuple[float, float]:
        """演化坐标后按同一故事推进演化介入深度/破坏深度（先扣除再恢复）。

        - 扣除：深度 -= 步进 × 性格值：
            depth_intrusion -= step * sensitivity
            depth_destruction -= step * gravity
        - 恢复：深度向性格初始深度恢复 0.2 * 个性强度 的比例差值：
            current += (init - current) * 0.2 * skip_base_prob
        - 提供坐标（intrusion/destruction）时叠加不适应性衰减（见
          :meth:`decay_depths`）：坐标达到 0.5/4.5 边界后，对应深度向 0 收敛。
        调用方先用当前深度演化坐标（advance_coordinates），再以同一故事
        步进调用本方法。
        """
        if personality is None:
            return depth_intrusion, depth_destruction
        depth_intrusion = depth_intrusion - step * personality.sensitivity
        depth_destruction = depth_destruction - step * getattr(personality, "gravity", 0.0)
        strength = getattr(personality, "skip_base_prob", 3.0)
        ratio = 0.2 * strength
        depth_intrusion = depth_intrusion + (
            personality.depth_intrusion - depth_intrusion) * ratio
        depth_destruction = depth_destruction + (
            personality.depth_destruction - depth_destruction) * ratio
        return StateService.decay_depths(
            personality, depth_intrusion, depth_destruction,
            step, step, intrusion, destruction)

    @staticmethod
    @behavior_hook("StateService", "decay_depths")
    def decay_depths(personality, depth_intrusion: float,
                         depth_destruction: float,
                         depth_intr: float, depth_destr: float,
                         intrusion: Optional[float] = None,
                         destruction: Optional[float] = None,
                         ) -> Tuple[float, float]:
        """不适应性衰减：坐标达到 0.5/4.5 边界后，对应深度每步向 0 移动（个性越强越适应，衰减越弱）。

        depth_intr / depth_destr 为本次的步进（取绝对值参与计算，正负均可）；
        未提供对应坐标时不衰减。仅衰减，不负责深度的敏感/重力扣除。
        """
        if personality is None:
            return depth_intrusion, depth_destruction
        rate = 1.0 - personality.normalized_strength
        if rate > 0.0:
            if intrusion is not None and (intrusion <= 0.5 or intrusion >= 4.5):
                decay = abs(depth_intr) * rate
                depth_intrusion = depth_intrusion * 0.4 ** decay
            if destruction is not None and (destruction <= 0.5 or destruction >= 4.5):
                decay = abs(depth_destr) * rate
                depth_destruction = depth_destruction * 0.4 ** decay
        return depth_intrusion, depth_destruction

    @staticmethod
    @behavior_hook("StateService", "apply_landmark_switch")
    def apply_landmark_switch(personality, intrusion: float, destruction: float,
                              to_frequency: str) -> Tuple[float, float]:
        """地标切换（含首次匹配）时的性格调整。
        切换到 common：介入度 + 敏感值；切换到 unique：介入度 - 敏感值。
        破坏性达到 3 以上时：切换到 unique 破坏性 + 重力，切换到 common 破坏性 - 重力。
        """
        if personality is None:
            return intrusion, destruction

        destruction_switch_threshold = 3.0  # 破坏性达到该值后，地标切换才影响破坏性
        sensitivity = personality.sensitivity
        gravity = getattr(personality, "gravity", 0.0)
        to_unique = to_frequency == "unique"
        intrusion += -sensitivity if to_unique else sensitivity
        if destruction >= destruction_switch_threshold:
            destruction += gravity if to_unique else -gravity

        return StateService.clamp_coordinates(intrusion, destruction)

    @staticmethod
    @behavior_hook("StateService", "decayed_coordinates")
    def decayed_coordinates(personality, intrusion: float, destruction: float,
                            fraction: float) -> Tuple[float, float]:
        """闲置衰减的纯计算：仅当坐标越过性格边界（初始值 - 0.5*深度）时向边界回落 fraction 个深度。
        fraction 为本次回落的步进，视场景而定（加载期按离线分钟数、面板逗留每分钟 0.1）；衰减不会越过边界。
        不改状态、不记表。
        """
        if personality is None:
            return intrusion, destruction
        bound_intrusion = personality.init_intrusion
        bound_destruction = personality.init_destruction
        if personality.depth_intrusion > 0:
            if intrusion > bound_intrusion:
                intrusion = max(bound_intrusion,
                                intrusion - fraction * personality.depth_intrusion)
        elif personality.depth_intrusion < 0:
            if intrusion < bound_intrusion:
                intrusion = min(bound_intrusion,
                                intrusion - fraction * personality.depth_intrusion)
        if personality.depth_destruction > 0:
            if destruction > bound_destruction:
                destruction = max(bound_destruction,
                                  destruction - fraction * personality.depth_destruction)
        elif personality.depth_destruction < 0:
            if destruction < bound_destruction:
                destruction = min(bound_destruction,
                                  destruction - fraction * personality.depth_destruction)

        return StateService.clamp_coordinates(intrusion, destruction)

    # ==================== 坐标：快照级操作 ====================

    @staticmethod
    @behavior_hook("StateService", "apply_negative_evolution")
    def apply_negative_evolution(state: CharacterSnapshot):
        """行动点数不足（<50）时应用负向演化。
        介入深度取 -1 - 0.5 * 性格敏感值（由敏感值直接控制，不走策略值），
        破坏深度取 -1 - 0.5 * 性格重力，无限制地每次应用，仅受 0.5~4.5
        边界约束；同时按深度演化规则恢复/扣除介入深度与破坏深度
        （含不适应性衰减）；有变化时向演化表追加一行，行的步进取两种步进之和。
        """
        if state.action_points >= 50:
            return
        personality = state.personality
        if personality is None:
            return
        intrusion_step = -1.0 - 0.5 * personality.sensitivity
        destruction_step = -1.0 - 0.5 * getattr(personality, "gravity", 0.0)
        # 深度向性格初始深度恢复（step=0 时无扣除、无衰减，仅恢复）
        si = state.current_depth_intrusion
        sd = state.current_depth_destruction
        si, sd = StateService.evolve_depths(personality, si, sd, 0.0)
        intrusion, destruction = StateService.shift_coordinates(
            state.intrusion, state.destruction,
            si * intrusion_step, sd * destruction_step)
        # 演算坐标后：各分量按自身步进扣除 步进×性格值，并叠加不适应性衰减
        si = si - intrusion_step * personality.sensitivity
        sd = sd - destruction_step * getattr(personality, "gravity", 0.0)
        si, sd = StateService.decay_depths(
            personality, si, sd, intrusion_step, destruction_step,
            intrusion=intrusion, destruction=destruction)
        state.depth_intrusion = si
        state.depth_destruction = sd
        if (intrusion != state.intrusion or destruction != state.destruction
                or si != state.current_depth_intrusion
                or sd != state.current_depth_destruction):
            state.record_change(step=intrusion_step + destruction_step,
                                intrusion=intrusion,
                                destruction=destruction,
                                source="apply_negative_evolution")

    @staticmethod
    @behavior_hook("StateService", "apply_step_decay")
    def apply_step_decay(state: CharacterSnapshot, fraction: float = 0.1):
        """闲置衰减（角色面板逗留等在线场景）：向性格边界回落 fraction 个深度。
        有变化时向演化表追加一行（步进记 0.0）。
        """
        if state.personality is None:
            return
        intrusion, destruction = StateService.decayed_coordinates(
            state.personality, state.intrusion, state.destruction, fraction)
        if intrusion != state.intrusion or destruction != state.destruction:
            state.record_change(intrusion=intrusion, destruction=destruction,
                                source="apply_step_decay")

    @staticmethod
    @behavior_hook("StateService", "nudge_depths")
    def nudge_depths(state: CharacterSnapshot, axis: str, direction: int,
                         amount: float = 0.02
                         ) -> Optional[Tuple[float, float]]:
        """按聊天意图轻微调整某一路深度，返回 ``(旧值, 新值)``。

        ``axis`` 为 intrusion/destruction，``direction`` 只接受 -1/0/1。
        单次幅度很小，并随深度绝对值接近上限而衰减，避免连续聊天把深度
        推到极端。不写演化表：只改演化参数，不改坐标。
        """
        if axis not in ("intrusion", "destruction"):
            return None
        try:
            direction = int(direction)
        except (TypeError, ValueError):
            return None
        if direction not in (-1, 0, 1) or direction == 0:
            return None
        try:
            step = float(amount)
        except (TypeError, ValueError):
            return None
        if not step > 0.0:
            return None
        field_name = f"depth_{axis}"
        current = getattr(state, f"current_{field_name}", None)
        if current is None:
            current = getattr(state, field_name, 0.0) or 0.0
        current = float(current)
        ceiling = 5.0
        factor = max(0.0, 1.0 - abs(current) / ceiling)
        new_value = max(-ceiling, min(ceiling,
                                      current + direction * step * factor))
        if new_value == current:
            return None
        setattr(state, field_name, new_value)
        return current, new_value

    # ==================== 行动点数 ====================

    @staticmethod
    @behavior_hook("StateService", "consume_action_points")
    def consume_action_points(state: CharacterSnapshot, cost: int) -> bool:
        """消耗行动点数；正成本先乘身心耐受系数（中性恒为原值）。

        系数由角色卡日常性格的 ``tolerance`` 决定（四舍五入，0.5 向上）。
        行为包覆盖本钩子即整体接管成本计算与扣点，系数不再另行叠加。
        """
        nominal = int(cost)
        effective = nominal
        if nominal > 0:
            traits = shallow_layer.traits_from_personality(
                getattr(state, "personality", None))
            effective = shallow_layer.effective_action_point_cost(
                traits, nominal)
        if state.action_points < effective:
            return False
        state.action_points -= effective
        return True

    @staticmethod
    @behavior_hook("StateService", "receive_action_points")
    def receive_action_points(state: CharacterSnapshot, amount: float) -> int:
        """自然回复行动点数（离线恢复、角色面板在线恢复等），夹取到 0~100。

        100 只是自然回复的上限；副本结算等“返还”请用
        :func:`refund_action_points`（无上限）。返回实际变化量。
        """
        old = state.action_points
        state.action_points = max(0, min(100, state.action_points + int(amount)))
        return state.action_points - old

    @staticmethod
    @behavior_hook("StateService", "refund_action_points")
    def refund_action_points(state: CharacterSnapshot, amount: float) -> int:
        """返还行动点数（副本结局返还、报告解锁返还等），不设 100 上限。

        仅保证不低于 0。返回实际变化量。
        """
        old = state.action_points
        state.action_points = max(0, state.action_points + int(amount))
        return state.action_points - old


    @staticmethod
    @behavior_hook("StateService", "recover_action_points")
    def recover_action_points(state: CharacterSnapshot):
        """恢复行动点数（角色面板每分钟在线恢复，自然回复上限 100）。"""
        recovery = int(1 + 0.3 * state.personality.skip_base_prob) if state.personality else 1
        StateService.receive_action_points(state, recovery)

    # ==================== 三轴状态模型（2.x 核心门面） ====================

    @staticmethod
    @behavior_hook("StateService", "axis_params_from_personality")
    def axis_params_from_personality(personality) -> axis_model.AxisParams:
        """旧性格迁移为三轴参数：接触/示人取介入潜质、俯视取破坏潜质。

        潜质为 0 视为作者未定（基线 ``None``）；入射增益取敏感值、出射增益
        取重力的相反数（旧重力正值压低破坏，新出射正值放大破坏）；行动点
        驱动强度固定 0，旧档不引入未标定的第三驱动。特质锚定
        （``skip_base_prob``）不进内核，由浅层日常性格从角色卡读取。
        ``personality`` 为 None 时返回全默认参数。
        """
        if personality is None:
            return axis_model.AxisParams()

        def _baseline(value):
            number = float(value or 0.0)
            return None if number == 0.0 else number

        intrusion = _baseline(getattr(personality, "init_intrusion", 0.0))
        destruction = _baseline(getattr(personality, "init_destruction", 0.0))
        return axis_model.AxisParams(
            baseline=(intrusion, intrusion, destruction),
            inbound_feedback_gain=float(
                getattr(personality, "sensitivity", 0.0)),
            outbound_feedback_gain=-float(getattr(personality, "gravity", 0.0)),
            action_point_strength=0.0,
        )

    @staticmethod
    def axis_params_for_character(personality) -> axis_model.AxisParams:
        """新轨参数装配：优先读心智模型表新增三轴列，缺列回退旧映射。

        ``baseline_c/e/r`` 的 ``none`` / 空 / 非数值视为未定（``None``），
        数值直接作基线；``r_in`` / ``r_out`` 作入射 / 出射反馈增益；
        ``explore_depth`` 写入 ``rhc.alpha_a``（0 保持无方向偏好）。
        ``gamma`` 第三驱动已退役，不读取也不映射。

        新列整体缺失（旧表行只有旧列，或全部为缺省哨兵）时回退到
        :meth:`axis_params_from_personality` 的旧映射；该旧入口仍是行为包
        hook，回退路径尊重行为包覆盖。参数范围由内核夹取，本方法不夹取。
        """
        if personality is None:
            return StateService.axis_params_from_personality(None)

        def _baseline(value):
            if value is None:
                return None
            text = str(value).strip()
            if not text or text.lower() == "none":
                return None
            try:
                number = float(text)
            except (TypeError, ValueError):
                return None
            return number if math.isfinite(number) else None

        def _gain(value, default=0.0):
            try:
                number = float(value)
            except (TypeError, ValueError):
                return default
            return number if math.isfinite(number) else default

        new_fields = ("baseline_c", "baseline_e", "baseline_r",
                      "r_in", "r_out", "explore_depth")
        # 新列整表缺失（典型旧表行没有这些属性）→ 旧映射。
        if not any(hasattr(personality, name) for name in new_fields):
            return StateService.axis_params_from_personality(personality)

        baseline = tuple(
            _baseline(getattr(personality, name, None))
            for name in ("baseline_c", "baseline_e", "baseline_r"))
        r_in = _gain(getattr(personality, "r_in", 0.0))
        r_out = _gain(getattr(personality, "r_out", 0.0))
        explore_depth = _gain(getattr(personality, "explore_depth", 0.0))

        # 新列齐全但全为缺省哨兵：视作作者未填，仍回退旧映射，避免把旧档
        # 全部当作「未定基线 + 零增益」而丢失旧潜质信息。
        if (all(item is None for item in baseline)
                and r_in == 0.0 and r_out == 0.0 and explore_depth == 0.0):
            return StateService.axis_params_from_personality(personality)

        rhc = replace(axis_model.RhcParams(), alpha_a=explore_depth)
        return axis_model.AxisParams(
            baseline=baseline,
            inbound_feedback_gain=r_in,
            outbound_feedback_gain=r_out,
            action_point_strength=0.0,
            rhc=rhc,
        )

    @staticmethod
    @behavior_hook("StateService", "axis_initial_state")
    def axis_initial_state(params: axis_model.AxisParams) -> axis_model.AxisState:
        """按参数构造出生状态：未定轴取中性、已定轴取基线。"""
        return axis_model.initial_state(params)

    @staticmethod
    @behavior_hook("StateService", "axis_event_step")
    def axis_event_step(state: axis_model.AxisState,
                        params: axis_model.AxisParams,
                        effect, step_size: float,
                        action_points: float = axis_model.NEUTRAL_ACTION_POINTS,
                        mode: str = axis_model.MODE_NATURAL,
                        allowed_axes=None) -> axis_model.EventResult:
        """三轴事件步进：方向解析 → 位移，委托核心模型。

        ``mode`` 取 ``natural`` / ``exclusive``；``exclusive`` 下 ``allowed_axes``
        指定锁定的三轴子空间（缺省为效果向量非零轴）。旋转释放 + 切向螺旋场
        由 ``params.rhc`` 携带（默认即采纳配置、内核唯一方向解析），随参数整体透传、不改变本门面签名。
        返回完整 ``EventResult``。
        """
        return axis_model.event_step(
            state, params, effect, step_size, action_points, mode,
            allowed_axes)

    @staticmethod
    @behavior_hook("StateService", "axis_apply_event")
    def axis_apply_event(state: axis_model.AxisState,
                         params: axis_model.AxisParams,
                         traits: shallow_layer.ShallowTraits,
                         event: shallow_layer.EventInput,
                         action_points: float = axis_model.NEUTRAL_ACTION_POINTS,
                         prior_same_type_count: int = 0,
                         registry=None) -> shallow_layer.ShallowEventResult:
        """三轴事件浅层编排：类型载荷解析 → 内核方向解析 → 逐轴阻尼 → 位移。

        ``traits`` 用 :func:`core.shallow_layer.traits_from_personality`
        从角色卡构造；``prior_same_type_count`` 为近期窗口内同类型历史次数，
        由调用方从既有事件日志派生。返回最终状态、内核/浅层响应与合成日志。
        """
        return shallow_layer.apply_shallow_event(
            state, params, traits, event, action_points=action_points,
            prior_same_type_count=prior_same_type_count, registry=registry)

    @staticmethod
    @behavior_hook("StateService", "axis_settle_idle")
    def axis_settle_idle(
            state: axis_model.AxisState, params: axis_model.AxisParams,
            minutes: int,
            action_points: float = axis_model.NEUTRAL_ACTION_POINTS,
            traits=None) -> axis_model.IdleSettlement:
        """三轴闲置结算：逐分钟一拍回落，AP 不参与回落。

        ``traits`` 为 None 时回落比例取中性参考常数；传入日常性格快照时按
        特质锚定取 :func:`core.shallow_layer.falloff_ratio`（参考点 3.0 与
        中性一致）。``action_points`` 仅保留签名兼容，不再影响回落。
        """
        falloff = (None if traits is None
                   else shallow_layer.falloff_ratio(traits.trait_anchor))
        return axis_model.settle_idle(
            state, params, minutes, action_points, falloff_ratio=falloff)

    # ==================== 运行态形状与迁移（B1） ====================

    @staticmethod
    def axis_runtime_from_legacy(snapshot: CharacterSnapshot) -> Dict[str, Any]:
        """旧档角色卡 → 三轴运行态字段（坐标 / 参数快照 / 空日志）。

        迁移口径：接触 = 示人 = 旧介入度，俯视 = 旧破坏性；旧状态 0 值
        （历史 bug：无有效演化行）清洗为中性 2.5；参数快照走
        :meth:`axis_params_from_personality`（旧潜质 0 → 未定基线、r_in =
        敏感值、r_out = −重力、γ = 0、explore_depth = 0）。旧深度与旧推进
        不映射，旧两轴字段保持原样（双轨回退仍读它们）。本方法只算不写，
        由调用方在双轨切换时一次性写入并落盘。
        """
        params = StateService.axis_params_from_personality(snapshot.personality)
        coords = tuple(
            _legacy_coordinate(value)
            for value in (snapshot.intrusion, snapshot.intrusion,
                          snapshot.destruction))
        return {
            "axis_coordinates": coords,
            "axis_params": axis_model.params_to_snapshot(params),
            "axis_event_log": [],
        }

    @staticmethod
    def axis_log_entry(result: shallow_layer.ShallowEventResult, *,
                       at: Optional[str] = None) -> Dict[str, Any]:
        """一次浅层事件结果 → 可落盘日志条目。

        字段只从 ``ShallowEventResult.log_fields()`` 取（它已合成
        ``ResolvedEvent.log_fields()``），这里只补时间戳，不在多处另拼字段。
        """
        entry: Dict[str, Any] = dict(result.log_fields())
        entry["at"] = at or datetime.datetime.now().isoformat()
        return entry

    @staticmethod
    def axis_prior_same_type_count(
            log: Any, event_type: str, *,
            at: Optional[str] = None,
            window_hours: Optional[float] = None) -> int:
        """从既有事件日志按时间与 ``event_type`` 派生同类型历史次数。

        纯派生，不新增习惯化 / 冷却状态；窗口默认 24h。``at`` 为本次事件
        时间（ISO 字符串），缺省取当前时间；窗口端点按 ``[at−window, at]``
        计。无时间戳、时间不可解析或 event_type 不符的条目不计入。
        """
        reference = _parse_log_time(at) if at else datetime.datetime.now()
        hours = (shallow_layer.REPEAT_WINDOW_HOURS_DEFAULT
                 if window_hours is None else float(window_hours))
        if not math.isfinite(hours) or hours <= 0.0:
            raise ValueError("window_hours 须 > 0 的有限值")
        cutoff = reference - datetime.timedelta(hours=hours)
        count = 0
        for entry in (log or ()):
            if not isinstance(entry, dict):
                continue
            if entry.get("event_type") != event_type:
                continue
            stamp = _parse_log_time(entry.get("at"))
            if stamp is not None and cutoff <= stamp <= reference:
                count += 1
        return count
