"""探索流程的薄外观（Facade）：编排入口 + 兼容旧 API。

**来历**：本文件原为 ``core/context.py``，里面是一个 1100+ 行的 ``ExplorationContext``
God object。它既做目录聚合，又做报告引擎、地址规划、报告文本、角色装配与导出，
而且顶层 import 了 ``persistence``（8 个 repo）与 ``services``——这在 ``core`` 层
是违规的，守卫为此给它开了一条全图唯一的双向豁免（``orchestration`` 层）。

阶段 3.1 的处理不是"把类拆小"，而是**把它整体搬到 ``services`` 层**：

- 职责已按对象切分到 ``catalog`` / ``report`` / ``address_plan`` / ``report_text``
  / ``character`` / ``export``（见各模块 docstring）；
- 本类只保留 **①编排入口**（``report_from_core_or_character``：负向演化、扣行动点、
  写 ``character_repo``、stuck 循环、归还点数）与 **②状态管理**
  （``load_character_state`` / ``prepare_news_for_character_load``），其余一律转发；
- 属性名与方法名**原样保留**，所以 ``ui`` 侧的 50+ 个调用点一行都不用改
  （``selected_styles`` / ``selected_quip_styles`` 还额外提供了 setter，因为
  ``ui/challenge/__init__.py`` 会直接赋值）。

搬完之后 ``orchestration`` 层从 ``tests/check_import_graph.py`` 的矩阵里整个消失，
两侧重新落回既有合法边：``ui → services``、``services → persistence/core``。

**后续（可选，阶段 3.x）**：让 ui 直接持有子系统（``ctx.catalog.selected_styles``、
``ctx.reports.generate(...)``），把本外观压薄甚至删掉。那一步**单独提交**，不要和
别的迁移混在一起。
"""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import uuid4
from typing import List, Dict, Any, Optional, Union

from core.axis_model import params_to_snapshot
from services.axis_runtime import AxisPreview, AxisRuntime, initial_axis_fields
from services.exploration import axis_explore

from persistence import ScenarioRepo
from persistence.landmark_repo import LandmarkRepo
from persistence.quip_repo import QuipRepo
from persistence.preset_repo import PresetRepo
from persistence.personality_repo import PersonalityRepo
from persistence.character_repo import CharacterRepo, make_id
from persistence.settings_repo import SettingsRepo
from core.address_model import parse_full
from core.models import CharacterSnapshot, ReportData
from services.axis_track import is_axis_track, migrate_snapshot_for_axis
from services.character.offline import OfflineService
from services.character.spatial import build_spatial_profile
from services.exploration.address_plan import AddressPlanner
from services.exploration.arbiter import SelectionArbiter
from services.exploration.catalog import ExplorationCatalog
from services.exploration.character import CharacterAssembler
from services.exploration.report import ReportEngine
from services.exploration.report_text import (
    compose_document, build_report_text, build_detail_text, resolve_report_display,
)
from services.exploration.export import (
    build_export_card_data as _build_export_card_data,
    build_export_card_from_state as _build_export_card_from_state,
)


class ExplorationContext:

    def __init__(
            self,
            settings: Dict[str, Any],
            landmark_repo: LandmarkRepo,
            quip_repo: QuipRepo,
            preset_repo: PresetRepo,
            personality_repo: PersonalityRepo,
            character_repo: CharacterRepo,
            settings_repo: SettingsRepo,
            scenario_repo: Optional[ScenarioRepo] = None,
            world_state=None
    ):
        # 阶段 3.1：数据与服务的聚合体（原先是本类自己的一堆字段）。本类的其余
        # 职责（报告引擎 / 地址规划 / 角色装配）都从这里读共享状态。
        self.catalog = ExplorationCatalog(
            settings=settings,
            landmark_repo=landmark_repo,
            quip_repo=quip_repo,
            preset_repo=preset_repo,
            personality_repo=personality_repo,
            character_repo=character_repo,
            settings_repo=settings_repo,
            scenario_repo=scenario_repo,
            world_state=world_state,
        )
        self._addresses = AddressPlanner(self.catalog)
        self._arbiter = SelectionArbiter(self.catalog, self._addresses)
        self._reports = ReportEngine(self.catalog, self._addresses, self._arbiter)
        self._character = CharacterAssembler(character_repo, settings,
                                             world_state=world_state)
        self._axis_inflight = False
        self._pending_requests: Dict[str, str] = {}

    # ==================== 目录/配置属性透传 ====================
    # 阶段 3.1 **只做抽取、不动 ui 调用点**，所以下面这些名字必须原样保留。
    # 一律**实时转发**给 ExplorationCatalog，不在本类里缓存副本——`merged_landmarks`
    # / `quips` / `detail_pools` 会被 reload_merged_data() 整体替换，缓存必然陈旧。
    #
    # ⚠️ 不要在别处给这些名字重新赋值：那会创建实例属性、悄悄盖住目录里的真值。

    @property
    def settings(self) -> Dict[str, Any]:
        return self.catalog.settings

    @property
    def landmark_repo(self) -> LandmarkRepo:
        return self.catalog.landmark_repo

    @property
    def quip_repo(self) -> QuipRepo:
        return self.catalog.quip_repo

    @property
    def preset_repo(self) -> PresetRepo:
        return self.catalog.preset_repo

    @property
    def personality_repo(self) -> PersonalityRepo:
        return self.catalog.personality_repo

    @property
    def character_repo(self) -> CharacterRepo:
        return self.catalog.character_repo

    @property
    def settings_repo(self) -> SettingsRepo:
        return self.catalog.settings_repo

    @property
    def scenario_repo(self) -> Optional[ScenarioRepo]:
        return self.catalog.scenario_repo

    @property
    def world_state(self):
        return self.catalog.world_state

    # ---------- 风格与合并数据（前两个可写：ui/challenge 会赋值） ----------

    @property
    def selected_styles(self) -> List[str]:
        return self.catalog.selected_styles

    @selected_styles.setter
    def selected_styles(self, value: List[str]):
        self.catalog.selected_styles = value

    @property
    def selected_quip_styles(self) -> List[str]:
        return self.catalog.selected_quip_styles

    @selected_quip_styles.setter
    def selected_quip_styles(self, value: List[str]):
        self.catalog.selected_quip_styles = value

    @property
    def merged_landmarks(self) -> list:
        return self.catalog.merged_landmarks

    @property
    def address_index(self):
        """地标地址索引（派生自合并数据，随 reload_merged_data 重建）。"""
        return self.catalog.address_index

    def landmarks_for_dungeon(self) -> list:
        """副本启动载荷用：每条地标都带解析好的完整地址（见 address_plan）。"""
        return self._addresses.landmarks_for_export()

    @property
    def quips(self) -> dict:
        return self.catalog.quips

    @property
    def detail_pools(self) -> dict:
        return self.catalog.detail_pools

    # ---------- 核心服务 ----------

    @property
    def state_service(self):
        return self.catalog.state_service

    @property
    def name_repo(self):
        return self.catalog.name_repo

    @property
    def creation_service(self):
        return self.catalog.creation_service

    @property
    def news_service(self):
        return self.catalog.news_service

    @property
    def material_table(self) -> str:
        return self.catalog.material_table

    # ---------- 常用配置 ----------

    @property
    def comparison_count(self) -> int:
        return self.catalog.comparison_count

    @property
    def comparison_order(self) -> str:
        return self.catalog.comparison_order

    @property
    def selected_parts(self) -> list:
        return self.catalog.selected_parts

    @property
    def world_setting(self) -> str:
        return self.catalog.world_setting

    @property
    def name_face(self) -> str:
        return self.catalog.name_face

    @property
    def reverse_details_order(self) -> bool:
        return self.catalog.reverse_details_order

    # ---------- 目录方法转发 ----------

    def reload_merged_data(self):
        self.catalog.reload_merged_data()

    def invalidate_addresses(self):
        """风格注册地址改动后重建地址索引（地标内容没变，只有解析结果变）。"""
        self.catalog.invalidate_addresses()

    def update_world_setting(self, world_setting: str):
        self.catalog.update_world_setting(world_setting)

    def update_name_face(self, name_face: str):
        self.catalog.update_name_face(name_face)

    def update_material_table(self, group: str):
        self.catalog.update_material_table(group)

    def get_landmark_count(self, style: str) -> int:
        return self.catalog.get_landmark_count(style)

    def get_quip_counts_by_size(self, style: str) -> List[int]:
        return self.catalog.get_quip_counts_by_size(style)

    def apply_context_settings(self):
        """从 settings 字典刷新上下文配置"""
        self.catalog.apply_context_settings()

    def update_styles(self, selected_styles: list, selected_quip_styles: list):
        """更新风格选择并重新加载合并数据"""
        self.catalog.update_styles(selected_styles, selected_quip_styles)

    # ==================== 报告生成（核心） ====================

    def _pending_map(self) -> dict:
        return self.__dict__.setdefault("_pending_requests", {})

    def pending_request_id(self, giantess_id: str) -> Optional[str]:
        """该角色尚未完成呈现的探索请求 ID。"""
        return self._pending_map().get(giantess_id)

    def clear_pending_request(self, giantess_id: Optional[str]):
        if giantess_id:
            self._pending_map().pop(giantess_id, None)

    def report_from_core_or_character(self, source: Union[dict, CharacterSnapshot],
                                      selected_styles: List[str],
                                      selected_quip_styles: List[str],
                                      consume_points: bool = False,
                                      state_service=None,
                                      resolve_stuck=None, request_id=None,
                                      outcome: Optional[dict] = None) -> Optional[ReportData]:
        """生成报告；传入 ``outcome`` 字典时回填 ``reason`` / ``request_id`` / ``batch`` / ``detail``。

        新轨 ``reason`` 取值：``ok``（``detail["stop"]`` 为 ``budget`` 或 ``no_target`` 等停止原因）、
        ``insufficient_ap``、``no_reachable_address``、``cancelled``、``dungeon_busy``、
        ``archive_changed``、``presentation_failed``（凭据已落盘，可凭原 request_id 找回）、
        ``save_failed``（落盘失败，未扣费）、``unavailable``。
        """
        if isinstance(source, CharacterSnapshot):
            state = source
            if is_axis_track(self.settings):
                pending = self._pending_map()
                req_id = request_id or pending.get(state.giantess_id) or uuid4().hex
                explore_outcome = {}
                try:
                    batch = self.explore_axis(state, req_id,
                                              consume_points=consume_points,
                                              state_service=state_service,
                                              resolve_stuck=resolve_stuck,
                                              outcome=explore_outcome)
                except OSError as exc:
                    pending.pop(state.giantess_id, None)
                    if outcome is not None:
                        outcome.update(reason="save_failed", batch=None, request_id=req_id,
                                       detail={"error": exc})
                    return None
                reason = explore_outcome.get("reason", "unavailable")
                detail = explore_outcome.get("detail", {})
                if batch is None or reason != "ok":
                    pending.pop(state.giantess_id, None)
                    if outcome is not None:
                        outcome.update(reason=reason, batch=batch, request_id=req_id,
                                       detail=detail)
                    return None
                try:
                    report_data = self.axis_report(state, batch, consume_points)
                except Exception as exc:
                    pending[state.giantess_id] = req_id
                    if outcome is not None:
                        outcome.update(reason="presentation_failed", batch=batch,
                                       request_id=req_id, detail={**detail, "error": exc})
                    return None
                pending.pop(state.giantess_id, None)
                if outcome is not None:
                    outcome.update(reason="ok", batch=batch, request_id=req_id, detail=detail)
                return report_data
            personality = state.personality
            if personality is None:
                return None
            # 原先这里回退到 StateService **类**（它的方法全是 staticmethod，故也能跑）。
            # 改为回退到目录持有的实例，语义相同，且不必再 import 那个类。
            svc = state_service or self.state_service
            svc.apply_negative_evolution(state)
            cost = 5 * self.settings.get("comparison_count", 5)
            if consume_points:
                if not svc.consume_action_points(state, cost):
                    return None
            core = self._snapshot_core(state)
            # 扣点只先结算在内存里，成功后才随档案落盘：报告引擎可能因为素材
            # 或数据问题中途抛错（例如旧版导入的零尺寸地标），那种路径不能留下
            # 「点数已扣、库里没有报告」的状态。
            report_data = None
            try:
                for _attempt in range(5):
                    report_data = self._reports.generate(core, selected_quip_styles)
                    if report_data is None or not report_data.get("stuck"):
                        break
                    stuck = report_data.get("stuck")
                    decision = resolve_stuck(state, stuck, self) if resolve_stuck else None
                    if decision is None:
                        # 拒绝切换 → 负向演化并取消报告（用户明确的放弃，照常落盘）
                        svc.apply_negative_evolution(state)
                        self.character_repo.save(state)
                        return None
                    core["position"] = decision.get("address") or core.get("position", "")
            except Exception as exc:
                if consume_points:
                    svc.refund_action_points(state, cost)
                print(f"⚠️ 报告生成失败，已归还本次行动点数：{exc}")
                raise
            if report_data is None or report_data.get("stuck"):
                if consume_points:
                    svc.refund_action_points(state, cost)
                return None
        else:
            core = source.copy()
            if "base_intrusion" not in core:
                core["base_intrusion"] = core["personality_obj"].init_intrusion
            if "base_destruction" not in core:
                core["base_destruction"] = core["personality_obj"].init_destruction
            if "position" not in core:
                core["position"] = ""
            report_data = self._reports.generate(core, selected_quip_styles)
            if report_data is None or report_data.get("stuck"):
                return None

        if isinstance(source, CharacterSnapshot):
            state = source
            refund = self._character.apply_size_unlocks_from_report(state, report_data)
            if consume_points and refund > 0:
                self.state_service.refund_action_points(state, refund)
                print(f"✨ 解锁了{refund // 3}个部位尺寸描述，返还{refund}行动点数。")

            intrusion_after = state.intrusion
            if personality.init_intrusion != 0:
                intrusion_after = report_data["curr_intrusion"]
            destruction_after = state.destruction
            if personality.init_destruction != 0:
                destruction_after = report_data["curr_destruction"]
            # 本次报告记为一行完整演化：步进取报告内各事件步进之和
            quips = report_data.get("quip_results", []) or []
            step = sum(qr.get("step", 0.0) for qr in quips)
            # 环境沉淀：各段落文本因子的步进加权均值（与本行伤亡的实际
            # 结算口径一致），随 position 沉淀为该地址的环境证据
            env_quips = [qr for qr in quips
                         if qr.get("environment_factor") is not None]
            env_weight = sum(abs(qr.get("step", 0.0)) for qr in env_quips)
            settled_env = (sum(qr["environment_factor"] * abs(qr.get("step", 0.0))
                               for qr in env_quips) / env_weight
                           if env_weight > 0 else None)
            state.record_change(step=step, intrusion=intrusion_after,
                                destruction=destruction_after,
                                casualties=state.total_casualties + report_data["total_casualties"],
                                source="report_from_core_or_character",
                                position=report_data.get("position") or state.position or "",
                                env_factor=settled_env)
            # 深度随本次报告演化后的当前值写回角色存储
            state.depth_intrusion = report_data.get("depth_intrusion",
                                                   state.current_depth_intrusion)
            state.depth_destruction = report_data.get("depth_destruction",
                                                     state.current_depth_destruction)
            state.landmark_durability = report_data.get("landmark_durability", {})
            state.landmark_addresses = report_data.get("landmark_addresses",
                                                       dict(state.landmark_addresses or {}))
            new_position = report_data.get("position") or ""
            if new_position and new_position != (state.position or ""):
                if parse_full(new_position) is not None:
                    state.position = new_position
                else:
                    print(f"⚠️ 位置地址无法解析，保留原位置：{new_position}")
            # 世界履历：报告生成成功的旅居记录（始终记录，展示由开关控制）
            self._character.record_world_history(state)
            self.character_repo.save(state)

        return self._render_report(report_data, consume_points)

    def _snapshot_core(self, state):
        personality = state.personality
        return {
            "axis_scene": state.axis_scene,
            "size_unlocks": state.size_unlocks,
            "name": state.name,
            "nick": state.nick,
            "appellation": state.appellation,
            "original_height": state.original_height,
            "height": state.height,
            "body_parts": state.body_parts,
            "personality_obj": personality,
            "preset_obj": None,
            "base_intrusion": state.intrusion,
            "base_destruction": state.destruction,
            "depth_intrusion": state.current_depth_intrusion,
            "depth_destruction": state.current_depth_destruction,
            "greed": state.greed,
            "will": state.will,
            "will_status": state.will_status,
            "selected_tags": state.selected_tags,
            "intro_hidden": state.intro_hidden,
            "intro_visible": state.intro_visible,
            "birthday": state.birthday,
            "uploaded_image": self.character_repo.get_avatar_abspath(state.giantess_id, state.avatar_path) or None,
            "multiplier": state.height / state.original_height if state.original_height > 0 else 1.0,
            "landmark_durability": state.landmark_durability.copy(),
            "landmark_addresses": dict(state.landmark_addresses or {}),
            "position": state.position or "",
            "activity_regions": list(state.activity_regions or []),
            # 角色空间档案（P3a）：到访学习 + TAG 先验 + 活动区域覆盖层，
            # 供选取仲裁器加权（旧档无历史时全中性）
            "spatial_profile": build_spatial_profile(state),
        }

    def _axis_settle_work(self, work, request_id, *, consume_points,
                          resolve_stuck, social, outcome,
                          state_service=None, persist=True, revision=None, selected_quip_styles=None):
        """在一份工作快照上结算一次三轴探索，返回 ``(work, batch)``。

        失败返回 ``(None, None)`` 并把分类写入 ``outcome``。``persist=False``
        时只做内存结算，不读盘校验、不落盘、也不改调用方入参，供无档案试跑。
        正式结算的 ``OSError`` 仍向上抛出（未写盘即未扣费）。
        """
        def note(reason, **detail):
            if outcome is not None:
                outcome.clear()
                outcome.update(reason=reason, detail=detail)

        svc = state_service or self.state_service
        before = work.action_points
        budget = axis_explore.ExplorationBudget.quote(self.settings, consume_points)
        if not budget.attempts:
            note("unavailable", stage="budget")
            return None, None
        if consume_points and not svc.consume_action_points(work, budget.nominal_ap):
            note("insufficient_ap", stage="exploration", nominal=budget.nominal_ap,
                 required=budget.estimate(work.personality), available=before)
            return None, None
        self._axis_inflight = True
        try:
            migrate_snapshot_for_axis(work)
            after_exploration = work.action_points
            runtime = replace(AxisRuntime.from_snapshot(work),
                              params=svc.axis_params_for_character(work.personality))
            core = self._snapshot_core(work)
            for attempt in range(5):
                result = axis_explore.settle(self.catalog, self._addresses, self._arbiter,
                                             core, runtime, request_id, social, budget=budget,
                                             selected_quip_styles=selected_quip_styles)
                if not result.get("stuck"):
                    break
                if attempt == 4 or not resolve_stuck:
                    note("no_reachable_address", stage="exploration", stuck=result["stuck"])
                    return None, None
                decision = resolve_stuck(deepcopy(work), result["stuck"], self)
                if not decision:
                    note("cancelled", stuck=result["stuck"])
                    return None, None
                cost = axis_explore.travel_quote(work, decision)
                if cost is None:
                    note("no_reachable_address", stage="travel", stuck=result["stuck"])
                    return None, None
                if cost and not svc.consume_action_points(work, cost):
                    note("insufficient_ap", stage="travel", nominal=cost,
                         required=axis_explore.estimate_cost(work.personality, cost),
                         available=work.action_points)
                    return None, None
                work.position = core["position"] = decision["address"]
                runtime = replace(runtime, action_points=work.action_points)
            else:
                note("no_reachable_address", stage="exploration")
                return None, None
            final = result["axis_runtime"]
            work.axis_scene = result["axis_scene"]
            work.axis_coordinates = final.state.coordinates
            work.axis_params = params_to_snapshot(final.params)
            work.axis_event_log = list(final.event_log)
            work.landmark_durability = result["landmark_durability"]
            work.landmark_addresses = result["landmark_addresses"]
            work.position = result["batch"]["position"]
            # 按凭据里的实际比对部位解锁，重看与文案不会重复返还。
            before_refund = work.action_points
            measured = {row["part"] for a in result["batch"]["actions"]
                        for row in axis_explore.measurements(a)}
            measured.update(row["part"] for row in result["batch"].get("scale_measurements", ()))
            new_parts = {part for part in measured if part != "身高"
                         and part in work.body_parts and not work.size_unlocks.get(part)}
            work.size_unlocks.update(dict.fromkeys(new_parts, "MEASURED"))
            if consume_points and new_parts:
                svc.refund_action_points(work, 3 * len(new_parts))
            result["batch"].update(occurred_at=datetime.now().isoformat(), paid=consume_points,
                                   exploration_cost=before - after_exploration,
                                   travel_cost=after_exploration - before_refund,
                                   refund=work.action_points - before_refund,
                                   action_points_before=before,
                                   action_points_after=work.action_points)
            work.report_generated = True
            self._character.record_world_history(work)
            if self.dungeon_active():
                note("dungeon_busy")
                return None, None
            if persist:
                # 地址选择回调可能让出控制权。旧快照不能覆盖期间已提交的新存档或已删角色。
                current = self.character_repo.load(work.giantess_id)
                if current is None or current.updated_at != revision:
                    note("archive_changed", current=current)
                    return None, None
                self.character_repo.save(work)
        finally:
            self._axis_inflight = False
        return work, result["batch"]

    def explore_axis(self, state, request_id, *, consume_points=True,
                     state_service=None, resolve_stuck=None, social=None, outcome=None):
        """按请求 ID 原子结算一次，返回可独立呈现的凭据。

        失败或取消时不改入参内存与磁盘；``outcome`` 存在时写入分类后的 ``reason``。
        落盘本身的 ``OSError`` 仍向上抛出（未写盘即未扣费）。
        """
        def note(reason, **detail):
            if outcome is not None:
                outcome.clear()
                outcome.update(reason=reason, detail=detail)

        if not isinstance(request_id, str) or not request_id.strip():
            raise ValueError("探索需要非空请求 ID")
        if not is_axis_track(self.settings) or state.personality is None:
            note("unavailable")
            return None
        log = state.axis_event_log if isinstance(state.axis_event_log, list) else []
        for entry in reversed(log):
            if (isinstance(entry, dict) and entry.get("source") == "exploration"
                    and entry.get("version") in (1, 2, 3)
                    and entry.get("request_id") == request_id):
                note("ok", replay=True, stop=entry.get("stop"))
                return deepcopy(entry)
        if self.dungeon_active():
            note("dungeon_busy")
            return None
        work, batch = self._axis_settle_work(
            deepcopy(state), request_id, consume_points=consume_points,
            resolve_stuck=resolve_stuck, social=social, outcome=outcome,
            state_service=state_service, persist=True, revision=state.updated_at)
        if work is None:
            return None
        state.__dict__.update(vars(work))
        note("ok", replay=False, stop=batch.get("stop"))
        return deepcopy(batch)

    def preview_axis_from_core(self, core, selected_styles=None,
                               selected_quip_styles=None,
                               resolve_stuck=None, outcome=None) -> Optional[AxisPreview]:
        """无档案时的三轴临时试跑：全程只操作内存，不写角色库、不占首次权益。

        用表单核心字典装配一份未落盘的临时角色，按与正式探索完全相同的结算
        口径走一次场景。玩家选择保留时由 ``character_from_preview`` 直接承接
        已结算状态，不重演同一次探索。
        """
        del selected_styles
        if not is_axis_track(self.settings) or not core or core.get("personality_obj") is None:
            return None
        if self.dungeon_active():
            if outcome is not None:
                outcome.update(reason="dungeon_busy", detail={})
            return None
        work_core = core.copy()
        work_core.setdefault("base_intrusion", work_core["personality_obj"].init_intrusion)
        work_core.setdefault("base_destruction", work_core["personality_obj"].init_destruction)
        work_core.setdefault("position", "")
        taken = self.character_repo.list_ids()
        state = CharacterSnapshot(
            giantess_id=make_id(work_core["name"], taken=taken),
            name=work_core["name"],
            nick=work_core.get("nick", ""),
            appellation=work_core.get("appellation", ""),
            original_height=work_core.get("original_height", 1.6),
            height=work_core["height"],
            personality=work_core["personality_obj"],
            greed=work_core.get("greed", 0.0),
            will=work_core.get("will", False),
            will_status=work_core.get("will_status"),
            selected_tags=work_core.get("selected_tags", []),
            intro_hidden=work_core.get("intro_hidden", ""),
            intro_visible=work_core.get("intro_visible", ""),
            birthday=work_core.get("birthday", ""),
            body_parts=work_core["body_parts"],
            action_points=50,
            report_generated=False,
            position=work_core.get("position", "") or "",
        )
        state.__dict__.update(initial_axis_fields(state.personality))
        request_id = uuid4().hex
        settled, batch = self._axis_settle_work(
            state, request_id, consume_points=False, resolve_stuck=resolve_stuck,
            social=None, outcome=outcome, persist=False, selected_quip_styles=selected_quip_styles)
        if settled is None:
            return None
        report_data = axis_explore.present(self._snapshot_core(settled), batch)
        return AxisPreview(
            report=self._render_report(report_data, False),
            state=settled, batch=batch, request_id=request_id,
            uploaded_image=core.get("uploaded_image") or "",
        )

    @staticmethod
    def dungeon_active():
        return False

    def axis_report(self, state, batch, consume_points=True):
        core = self._snapshot_core(state)
        core.update(deepcopy(batch.get("header", {})))
        consume_points = batch.get("paid", consume_points)
        core["height"] = batch["height"]
        data = axis_explore.present(core, batch)
        return self._render_report(data, consume_points)

    def _render_report(self, report_data, consume_points):
        # 展示门只派生展示文本与 trace；结算读的仍是 report_data 原条目。
        display_data = resolve_report_display(report_data, self.settings)
        document = compose_document(display_data, self.settings, not consume_points)
        return ReportData(
            name=report_data["name"],
            nick=report_data["nick"],
            appellation=report_data.get("appellation", ""),
            height=report_data["height"],
            original_height=report_data["original_height"],
            body_parts=report_data["body_parts"],
            personality=report_data["personality_obj"],
            preset=report_data["preset_obj"],
            comparisons=report_data["comparisons"],
            quip_results=display_data["quip_results"],
            final_intrusion=report_data["curr_intrusion"],
            final_destruction=report_data["curr_destruction"],
            size_category=report_data["size_cat"],
            document=document, report_text=build_report_text(document),
            detail_text=build_detail_text(report_data["body_parts"], report_data["height"]),
            uploaded_image_path=report_data.get("uploaded_image"),
            greed=report_data.get("greed", 0),
            will=report_data.get("will", False),
            will_status=report_data.get("will_status"),
            selected_tags=report_data.get("selected_tags", []),
            intro_hidden=report_data.get("intro_hidden", ""),
            intro_visible=report_data.get("intro_visible", ""),
            birthday=report_data.get("birthday", ""),
            total_casualties=report_data["total_casualties"],
            casualty_breakdown=display_data["quip_results"],
            curr_intrusion=report_data["curr_intrusion"],
            curr_destruction=report_data["curr_destruction"],
            depth_intrusion=report_data.get("depth_intrusion", 0.0),
            depth_destruction=report_data.get("depth_destruction", 0.0),
            position=report_data.get("position", ""),
        )

    def stuck_options(self, state: CharacterSnapshot, stuck: dict) -> dict:
        """无路可走时可供角色选择的目标（实现见 services.exploration.address_plan）。"""
        return self._addresses.stuck_options(state, stuck)

    # ---------- 创建角色（实现已迁至 services.exploration.character） ----------

    def character_from_core_or_report(self, source: Union[dict, ReportData]) -> CharacterSnapshot:
        """报告 / 核心字典 → 角色档案。"""
        return self._character.character_from_core_or_report(source)

    def character_from_preview(self, preview: AxisPreview) -> CharacterSnapshot:
        """承接无档案试跑结果，落盘为正式角色而不重演探索。"""
        return self._character.character_from_preview(preview)

    def size_unlocks_from_report(self, report: ReportData) -> Dict[str, str]:
        """从一份报告现推部位解锁表（未持角色档案时看尺寸一览用）。"""
        return self._character.size_unlocks_from_report(report)

    # ---------- 副本准备 ----------

    def dungeon_data_from_any(self, source: Union[dict, CharacterSnapshot, ReportData]) -> dict:
        """规范化出副本所需的角色数据。"""
        return self._character.dungeon_data_from_any(source)

    # ---------- 头像兜底 ----------

    def ensure_avatar_for_state(self, state: "CharacterSnapshot") -> str:
        """未上传形象时把身材预览渲染为 PNG 当头像。"""
        return self._character.ensure_avatar_for_state(state)

    def ensure_avatar_for_state_id(self, giantess_id: str) -> str:
        """按角色 id 加载并确保头像（角色列表等只持有 id 的展示路径）。"""
        return self._character.ensure_avatar_for_state_id(giantess_id)

    # ==================== 状态管理 ====================

    def load_character_state(self, giantess_id: str) -> Optional[CharacterSnapshot]:
        """加载角色。新轨只做迁移与头像补全（不补离线演化、不回离线 AP），旧轨继续离线恢复与负面演化。"""
        state = self.character_repo.load(giantess_id)
        if not state:
            return None
        if state.personality is None:
            return None

        saved_at = state.updated_at  # 本次加载前的保存时间（用于新闻七天判断）
        if is_axis_track(self.settings):
            migrated = migrate_snapshot_for_axis(state)
            avatar_before = state.avatar_path
            self.ensure_avatar_for_state(state)
            # ensure_avatar_for_state 生成头像时内部已保存（含内存里已完成的迁移）
            if migrated and state.avatar_path == avatar_before:
                self.character_repo.save(state)
            state._news_saved_at = saved_at
            state._offline_report = ""
            return state
        # 时间恢复：每分钟恢复行动点并回落属性，超1小时按日间步进结算离线伤亡
        offline_report = OfflineService().recover_offline(state)
        if offline_report:
            # 世界履历：离线结算完成的旅居记录（始终记录，展示由开关控制）
            self._character.record_world_history(state)
        self.state_service.apply_negative_evolution(state)
        self.ensure_avatar_for_state(state)
        self.character_repo.save(state)
        state._news_saved_at = saved_at
        # 离线结算展示文案随状态透出，与 _news_saved_at 一样不持久化
        state._offline_report = offline_report or ""
        return state

    def tick_online_idle(self, state: "CharacterSnapshot", *, expected_revision=None) -> Optional["CharacterSnapshot"]:
        """在线分钟闲置入口，双端计时器共用；返回 ``None`` 表示本次跳过。

        - 副本活动或轴探索进行中不写入；调用方传入快照的 ``updated_at``（或显式
          ``expected_revision``）与磁盘不一致时不覆盖磁盘，只把内存对齐到磁盘最新档。
        - 新轨仅自然回复 AP（上限 100）并刷新闲置时间基准，不改旧演化表、三轴读数、
          近期偏移或 ``scene.tick``；旧轨保持自然回点 + ``apply_step_decay(0.1)``。
        - 修改先落在工作副本上，保存成功才同步回调用方内存对象；保存抛 ``OSError``
          时磁盘与调用方内存均不变。
        """
        if (state is None or getattr(state, "giantess_id", None) is None
                or self.dungeon_active() or getattr(self, "_axis_inflight", False)):
            return None
        expected = expected_revision if expected_revision is not None else state.updated_at
        disk = self.character_repo.load(state.giantess_id)
        if disk is None:
            return None
        if disk.updated_at != expected:
            state.__dict__.update(vars(disk))
            return state
        work = deepcopy(disk)
        svc = self.state_service
        svc.recover_action_points(work)
        if not is_axis_track(self.settings):
            svc.apply_step_decay(work, 0.1)
        try:
            self.character_repo.save(work)
        except OSError as exc:
            print(f"⚠️ 在线闲置保存失败：{exc}")
            state.__dict__.update(vars(disk))
            return state
        state.__dict__.update(vars(work))
        return state

    def prepare_news_for_character_load(self, state: CharacterSnapshot):
        saved_at = getattr(state, "_news_saved_at", None) or state.updated_at
        article = self.news_service.choose_for_load(
            state,
            self.settings.get("info_update_rate", 0.5),
            saved_at=saved_at,
        )
        if article is not None:
            self.character_repo.save(state)
        return article

    # ==================== 角色卡导出（实现已迁至 services.exploration.export） ====================

    def build_export_card_data(self, name: str, nick: str, original_height: float,
                                personality_obj, preset_obj,
                                intro_hidden: str, intro_visible: str,
                                selected_tags: list, birthday: str,
                                uploaded_image_path: str,
                                appellation: str = "") -> dict:
        """构建角色卡导出数据字典"""
        return _build_export_card_data(
            name, nick, original_height, personality_obj, preset_obj,
            intro_hidden, intro_visible, selected_tags, birthday,
            uploaded_image_path, appellation)

    def build_export_card_from_state(self, state: CharacterSnapshot) -> dict:
        """从已加载角色还原性格/身材并构建角色卡数据。

        出身始终导出；世界履历只在 ``world_history_enabled`` 开启时导出
        （履历始终记录，开关只控制读取 / 展示）。
        """
        return _build_export_card_from_state(
            state, self.character_repo,
            world_history_enabled=self.settings.get(
                "world_history_enabled", True))
