"""结局结算与副本/回放/报告的持久化。"""

import datetime
import os

from dungeon import process_log, replay
from dungeon.characters import CharacterLedger
from dungeon.window.host import (DIALOG_ASK, DIALOG_INFO, DIALOG_WARNING,
                                 HostPort)
from paths import APP_VERSION, DUNGEON_RECORDS_DIR, data_dir
from core.logic import compute_casualty
from core.models import CharacterSnapshot
from persistence.character_repo import id_segment, make_id
from persistence.json_store import load_json_with_backup, write_json_atomic, write_text_atomic
from persistence.resources.envelope import load_envelope
from dungeon.scene import landing_position
from dungeon.terms import SCENARIO_RESOURCE_KEY, scenario_id_of
from services.axis_runtime import initial_axis_fields
from services.state_service import StateService, save_dungeon_character


class DungeonPersistence:
    # ------------------ 收尾提示（经宿主端口，window 层不 import ui） ------------------
    # 兜底宿主：给不带 host 的替身/旧调用用（无宿主时提示打到标准输出）。
    _fallback_host = None

    def _host_port(self):
        host = getattr(self, "host", None)
        if host is not None:
            return host
        if DungeonPersistence._fallback_host is None:
            DungeonPersistence._fallback_host = HostPort()
        return DungeonPersistence._fallback_host

    def _dialog_info(self, title, message):
        """提示类弹框。无宿主时由端口打到标准输出。"""
        return self._host_port().dialog(DIALOG_INFO, title, message)

    def _dialog_warning(self, title, message):
        return self._host_port().dialog(DIALOG_WARNING, title, message)

    def _dialog_ask(self, title, message) -> bool:
        """询问类弹框；无宿主（自检）时按端口缺省回答。"""
        return bool(self._host_port().dialog(DIALOG_ASK, title, message))

    # ------------------ 结局结算与保存 ------------------
    def _auto_replay_enabled(self) -> bool:
        return bool((getattr(self, "dungeon_settings", None) or {}).get(
            "auto_save_replay", False))

    # ------------------ 重要结局索引记录 ------------------
    def _revealed_characters(self) -> list:
        """结局回顾用的已揭示角色快照（账本缺失 / 空时为空列表）。"""
        ledger = getattr(self, "characters", None)
        if not isinstance(ledger, CharacterLedger):
            return []
        return ledger.revealed_snapshot()

    def _characters_snapshot_record(self):
        """回放文件头部的账本快照记录；账本为空时 ``None``（不写这条）。"""
        ledger = getattr(self, "characters", None)
        if not isinstance(ledger, CharacterLedger) or not len(ledger):
            return None
        return {"kind": "characters", "snapshot": ledger.snapshot()}

    def _record_ending_achievement(self):
        """把本次重要结局（配置了图标）的索引写入档案。

        - 探索模式 + 已加载角色：写进角色档案（achieved_endings），每个结局只记录首次达成；
        - 挑战模式：写入 data/user/endings.json 的用户结局索引；
        - 回放模式 / 无图标结局：不记录。
        索引字段（与结局图标一一对应，便于后续以图标展示/悬停/点击查看）：
        scenario_id、trigger_index（结局触发器在 triggers 列表中的下标）、name、
        icon_path（相对副本目录）、ending_text、replay_path、achieved_at、
        characters（结局时已揭示角色的运行期快照，供回顾页展示，不回写方案）。
        """
        if self.is_replay:
            return
        if not getattr(self, "ending_icon_path", ""):
            return  # 未配置图标 -> 该结局不重要，不记录
        idx = getattr(self, "_ending_trigger_index", -1)
        if idx < 0:
            return
        now_str = datetime.datetime.now().isoformat()
        record = {
            "scenario_id": self.scenario_id or "",
            "trigger_index": idx,
            "name": getattr(self, "_ending_name", "") or "",
            "icon_path": self.ending_icon_path,
            "ending_text": self.ending_text or "",
            "replay_path": "",
            "achieved_at": now_str,
            # 本局结束时已揭示的角色快照（运行期状态，不回写方案配置）
            "characters": self._revealed_characters(),
        }
        mode = getattr(self, "mode", "explore")
        if mode == "challenge":
            record["mode"] = "challenge"
            appended = append_user_ending_record(record)
            if appended is not None:
                self._achievement_record = appended
            return

        char = self.character
        if char is None:
            return  # 探索模式但未加载角色，不写入
        if any(scenario_id_of(ex) == record["scenario_id"]
               and ex.get("trigger_index") == idx
               for ex in (char.achieved_endings or [])):
            return  # 同一结局只记录首次达成
        char.achieved_endings = list(char.achieved_endings or []) + [record]
        self._achievement_record = record

    def _save_character(self, *, creating=False):
        """结算与结局索引一起保存；失败后禁止回放回填重试整档写入。"""
        if self.character_repo is None:
            return True
        if getattr(self, "_character_save_failed", False):
            return False
        try:
            save_dungeon_character(self.character_repo, self.character, creating=creating)
        except Exception as exc:
            self._character_save_failed = True
            process_log.log(f"[Ending] 角色保存失败: {exc}")
            self._dialog_warning("角色保存失败", f"本次角色变更未保存。{exc}")
            return False
        return True

    def _backfill_replay_path(self, replay_path: str):
        """保存回放后，把回放路径回填到本次达成的结局索引记录。"""
        record = self._achievement_record
        if not record:
            return
        record["replay_path"] = replay_path
        mode = getattr(self, "mode", "explore")
        if mode == "challenge":
            update_user_ending_record(record)
        elif self.character is not None and self.character_repo is not None:
            self._save_character()

    # ------------------ 结局结算 ------------------

    def _apply_ending_effects(self) -> bool:
        """结算局内增量，返回是否需要保存已有角色。"""
        effects = getattr(self, "ending_effects", None) or {}

        def _num(v, default=0.0):
            try:
                return float(v)
            except (TypeError, ValueError):
                return default

        intr_d = _num(effects.get("intrusion_delta"))
        dest_d = _num(effects.get("destruction_delta"))
        refund = int(_num(effects.get("action_points_refund")))
        custom_deltas = effects.get("custom_deltas", {}) or {}
        # 伤亡由「步进」按探索模式的伤亡公式自动计算
        casualty_step = _num(effects.get("casualty_step"))
        height = max(1.0, self.height or 1.0)

        # 坐标统一夹取 0.5~4.5（与角色坐标边界一致）
        self.dungeon_state.intrusion = max(0.5, min(4.5, self.dungeon_state.intrusion + intr_d))
        self.dungeon_state.destruction = max(0.5, min(4.5, self.dungeon_state.destruction + dest_d))
        cas_d = compute_casualty(height, casualty_step, self.dungeon_state.destruction,
                                 self.ending_text or "")
        self.dungeon_state.total_casualties += cas_d
        for name, delta in custom_deltas.items():
            try:
                self.dungeon_state.custom_attrs[name] = (
                    self.dungeon_state.custom_attrs.get(name, 0.0) + float(delta)
                )
            except (TypeError, ValueError):
                pass

        process_log.log(f"[Ending] 局内结算：介入度{intr_d:+.2f}，破坏性{dest_d:+.2f}，"
                        f"伤亡{cas_d:+.2f}，配置返还{refund:+d}")

        char = self.character
        # 结局传送：副本改写主世界位置的唯一入口。
        # 空 / 解不出的地址一律不动位置——那是绝大多数结局的默认行为。
        exit_position = landing_position(effects.get("exit_address"))
        if char is not None and getattr(self, "mode", "explore") == "explore":
            if refund or not getattr(self, "axis_track", False):
                StateService.refund_action_points(char, refund)
            if exit_position:
                char.position = exit_position
            if getattr(self, "axis_track", False):
                # 场景按地址索引，传送只切换位置，保留各地点记录。
                return bool(refund or exit_position)
            # 结局结算记为一行完整演化：步进取结局配置的伤亡步进；
            # 角色坐标增量经统一方法平移并夹取到 0.5~4.5 边界
            intr_after, dest_after = StateService.shift_coordinates(
                char.intrusion, char.destruction, intr_d, dest_d)
            char.record_change(
                step=casualty_step,
                intrusion=intr_after,
                destruction=dest_after,
                casualties=char.total_casualties + cas_d,
                source="_apply_ending_effects",
                # 到访地址供空间档案学习区域；未传送则为空（不作为到访证据）
                position=exit_position,
            )
            # 副本会话内演化的深度同步到角色存储（未演化为 None 时保留角色现值）
            ds = self.dungeon_state
            if getattr(ds, "depth_intrusion", None) is not None:
                char.depth_intrusion = ds.depth_intrusion
            if getattr(ds, "depth_destruction", None) is not None:
                char.depth_destruction = ds.depth_destruction
            return True
        elif exit_position:
            # 本局还没建角色（挑战模式 / 入口阶段）：先记下，
            # 由 _create_character_from_session 作为初始位置写入
            self._pending_exit_position = exit_position

        return False

    def _build_scenario_report_text(self) -> str:
        """副本报告的正文。只由走到结局的一局生成。"""
        lines = [f"{self.name}    副本报告"]
        lines.append("═" * (12 + max(0, len(str(self.name)) * 2)))
        lines.append("")
        if getattr(self, "axis_track", False) and self.mode == "explore":
            lines.append("本局属性和伤亡仅用于副本，不计入角色档案。")
        lines.append(f"介入度：{self.dungeon_state.intrusion:.2f}")
        lines.append(f"破坏性：{self.dungeon_state.destruction:.2f}")
        if self.dungeon_state.custom_attrs:
            for k, v in self.dungeon_state.custom_attrs.items():
                lines.append(f"{k}：{v:.2f}")
        lines.append(f"总伤亡：{int(self.dungeon_state.total_casualties):,}")
        lines.append(f"总步数：{self.dungeon_state.total_steps}")
        lines.append("")
        lines.append("─── 正文 ───")
        for item in self.story_history:
            lines.append((item.get("type_str") or "") + (item.get("text") or ""))
        return "\n".join(lines)

    def _create_character_from_session(self) -> CharacterSnapshot:
        # 结局传送目的地：本局在创建角色之前就走到结局时由 _apply_ending_effects 暂存
        exit_position = getattr(self, "_pending_exit_position", "") or ""
        repo = getattr(self, "character_repo", None)
        char = CharacterSnapshot(
            giantess_id=make_id(self.name,
                                taken=repo.list_ids() if repo is not None else ()),
            name=self.name,
            nick=self.nick or "",
            original_height=self.original_height or 1.6,
            height=self.height or self.original_height or 1.6,
            body_parts=self.body_parts or {},
            personality=self.personality,
            greed=self.greed,
            action_points=50,
            selected_tags=list(self.tags or []),
            intro_hidden=self.intro_hidden or "",
            intro_visible=self.intro_visible or "",
            position=exit_position,
        )
        self._pending_exit_position = ""
        if getattr(self, "axis_track", False):
            char.__dict__.update(initial_axis_fields(self.personality))
            intr, dest = StateService.clamp_coordinates(
                self.personality.init_intrusion, self.personality.init_destruction)
            char.record_change(intrusion=intr, destruction=dest,
                               source="_create_character_from_session")
            return char
        # 初始演化行：记录副本结束时的介入度/破坏性/累计伤亡
        # （副本会话内坐标为 0~5，写入角色时统一夹取到角色的 0.5~4.5 边界）
        session_intr, session_dest = StateService.clamp_coordinates(
            getattr(self.dungeon_state, "intrusion", 0.0),
            getattr(self.dungeon_state, "destruction", 0.0))
        char.record_change(
            step=0.0,
            intrusion=session_intr,
            destruction=session_dest,
            casualties=getattr(self.dungeon_state, "total_casualties", 0.0),
            source="_create_character_from_session",
            position=exit_position,
        )
        # 副本会话内演化的深度同步到角色存储
        char.depth_intrusion = getattr(self.dungeon_state, "depth_intrusion", None)
        char.depth_destruction = getattr(self.dungeon_state, "depth_destruction", None)
        return char

    def _write_replay_file(self, char) -> str:
        """写入角色档案下的「副本记录」（档案不读此目录）。"""
        replay_dir = os.path.join(data_dir(), "archives", char.giantess_id,
                                  DUNGEON_RECORDS_DIR)
        os.makedirs(replay_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        filename = f"{id_segment(char.name) or '角色'}_回放_{timestamp}.replay.json"
        path = os.path.join(replay_dir, filename)
        try:
            # 原子写：半截回放文件不会被读到（后缀仍为 .replay.json，回放加载照旧）
            write_json_atomic(path, self._replay_payload(), backup=False)
        except Exception as e:
            process_log.log(f"[Replay] 回放保存失败: {e}")
            return ""
        return path

    def _write_report_file(self, char) -> str:
        """把副本报告写进「副本记录」，与测量报告分目录。"""
        report_dir = os.path.join(data_dir(), "archives", char.giantess_id,
                                  DUNGEON_RECORDS_DIR)
        os.makedirs(report_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        filename = f"{id_segment(char.name) or '角色'}_副本报告_{timestamp}.txt"
        path = os.path.join(report_dir, filename)
        try:
            write_text_atomic(path, self._build_scenario_report_text(), backup=False)
        except Exception as e:
            process_log.log(f"[Replay] 报告保存失败: {e}")
            return ""
        return path

    def _write_user_replay_file(self) -> str:
        """挑战模式/无角色场景：把回放写入 data/user/replays，不创建/更新任何角色。"""
        replay_dir = os.path.join(data_dir(), "user", "replays")
        os.makedirs(replay_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        scenario_key = (self.scenario_id or "副本").replace("/", "_").replace("\\", "_")
        filename = f"{scenario_key}_回放_{timestamp}.replay.json"
        path = os.path.join(replay_dir, filename)
        try:
            write_json_atomic(path, self._replay_payload(), backup=False)
        except Exception as e:
            process_log.log(f"[Replay] 用户回放保存失败: {e}")
            return ""
        return path

    def _replay_payload(self) -> list:
        """回放文件的内容：身份记录 → 人物账本快照 → 记录本体。

        头部两条都不参与步进：身份记录让回放不必靠素材反查猜方案（``_init_replay``
        先取它），快照让回放里的人物档案与实际一致。
        """
        payload = [self._replay_meta_record(), *self.replay_data]
        snapshot = self._characters_snapshot_record()
        if snapshot is not None:
            payload.insert(1, snapshot)
        return payload

    def _replay_meta_record(self) -> dict:
        """回放身份：所属方案 + 当时的版本 + 用到的素材。

        方案侧取 ``<id>.meta.json`` 信封里已有的 ``id`` / ``version`` /
        ``content_hash``（不重新算哈希：整目录摘要的开销与噪声都不值当）。
        ``assets`` 只记记录里真正引用的那几张图 / 音频的字节数，用来发现同名文件
        被重新导入——那是唯一「路径还在、内容已换」的失效，存在性检查抓不到。
        """
        scenario_id = str(getattr(self, "scenario_id", "") or "")
        scenario = {"id": scenario_id} if scenario_id else {}
        repo = getattr(self, "scenario_repo", None)
        if scenario_id and repo is not None:
            directory = repo.scenario_dir(scenario_id)
            envelope = load_envelope(directory, SCENARIO_RESOURCE_KEY, scenario_id)
            scenario["content_hash"] = envelope.get("content_hash") or ""
            scenario["version_tag"] = envelope.get("version") or ""
            scenario["assets"] = self._replay_asset_entries(directory)
        return replay.meta_record(
            scenario=scenario, app=APP_VERSION,
            saved_at=datetime.datetime.now().isoformat(timespec="seconds"),
            speaker_notation=getattr(self, "speaker_notation", ""))

    def _replay_asset_entries(self, directory) -> list:
        """记录里用到的方案素材：``[{"path", "size"}]``（读不到大小的跳过）。"""
        entries = []
        for path in replay.material_paths(replay.parse_all(self.replay_data)):
            try:
                size = os.path.getsize(os.path.join(directory, path))
            except OSError:
                continue
            entries.append({"path": path, "size": size})
        return entries

    def _write_user_report_file(self) -> str:
        """挑战模式/无角色场景：报告写入 data/user/reports（与回放同层级）。"""
        report_dir = os.path.join(data_dir(), "user", "reports")
        os.makedirs(report_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        scenario_key = (self.scenario_id or "副本").replace("/", "_").replace("\\", "_")
        filename = f"{scenario_key}_副本报告_{timestamp}.txt"
        path = os.path.join(report_dir, filename)
        try:
            write_text_atomic(path, self._build_scenario_report_text(), backup=False)
        except Exception as e:
            process_log.log(f"[Replay] 用户报告保存失败: {e}")
            return ""
        return path

    def _save_replay_record(self, auto: bool = False):
        """保存副本回放及其附带报告。

        两种调用时机都**不静默**：

        - ``auto=False``：玩家在窗口收尾时回答「保存」，或点了面板里的
          「立即保存」；完成后弹「保存成功」。
        - ``auto=True``：自动保存开关打开，结局一触发就保存；成功后不弹框
          （玩家没主动要求，不该被打断）。

        两条时机在「没有角色」时走**同一条**询问链：保存必须落在某个角色
        档案下，而副本本身没有接续能力，凭空建角色等于替玩家做决定。自动
        保存因此也可能被玩家拒绝——拒绝就等同于本次不保存，这与未完成退出
        「不创建角色」的口径一致。
        """
        if self._replay_saved:
            return
        mode = getattr(self, "mode", "explore")
        char = self.character
        if mode != "challenge" and char is None:
            if not self._dialog_ask(
                    "创建角色", "保存本次副本回放需要角色。\n是否现在创建角色？"):
                process_log.log("[Replay] 玩家拒绝为保存回放创建角色，本次不保存")
                self._dialog_warning("未保存", "未创建角色，本次副本回放未保存。")
                return
            char = self._create_character_from_session()
            self.character = char
            if getattr(self, "axis_track", False):
                self._record_ending_achievement()
            if not self._save_character(creating=True):
                self.character = None
                return
        if mode == "challenge":
            # 挑战模式：不更新角色状态，只把回放写入 data/user
            replay_path = self._write_user_replay_file()
            self._replay_saved = True
            if replay_path:
                self._backfill_replay_path(replay_path)
            self.replay_path = replay_path
            if not auto and replay_path:
                self._dialog_info(
                    "保存成功", f"挑战包回放已保存。\n回放：{replay_path}")
            return
        replay_path = self._write_replay_file(char)
        report_path = self._write_report_file(char)
        self._replay_saved = True
        if replay_path:
            self._backfill_replay_path(replay_path)
        self.replay_path = replay_path
        self.report_path = report_path
        if not auto and replay_path:
            self._dialog_info(
                "保存成功",
                "已保存到「副本记录」。这份回放含你在故事里的称呼，分享前请确认。")

    # ------------------ 统一收尾 ------------------
    def _finalize(self, completed: bool, reason: str = ""):
        """副本收尾的单一入口：正常结局与用户中断两条路径共用。

        ``completed=True``（走到结局）：结算结局增量 → 记录重要结局索引 →
        自动保存开关打开时保存回放（无角色先询问，见 :meth:`_save_replay_record`）。

        ``completed=False``（未触发结局就结束）：**不**结算结局增量、**不**写
        ``data/user/endings.json``、**不**记挑战达成、**不**落盘任何回放或报告——
        没真正走完的一局不能算达成，而本版也没有「中途存档续玩」的能力，留一份
        接不上的半成品只会让玩家手里多一个读不懂的文件。调用方负责先确认玩家
        确实要放弃（见 :meth:`_handle_exit`）。
        """
        if getattr(self, "is_replay", False) or getattr(self, "_finalized", False):
            return
        self._finalized = True
        self._ending_generating = False
        if completed:
            self.dungeon_ended = True
            # 最后结算一次增量并写入角色
            changed = self._apply_ending_effects()
            # 记录本次达成的重要结局索引（探索模式写角色档案，挑战模式写 data/user）
            self._record_ending_achievement()
            if (self.mode == "explore" and self.character is not None
                    and (changed or self._achievement_record)):
                self._save_character()
            # 自动保存回放开关
            if self._auto_replay_enabled():
                self._save_replay_record(auto=True)
            return
        process_log.log(f"[Dungeon] 未完成退出，不落盘（{reason}）")

    def _confirm_abandon(self) -> bool:
        """未完成退出前的一次确认：告诉玩家这一局会消失。

        与「保存回放」是两种语义。这里不是问要不要存档——本版没有中途存档，
        也就没有接续；确认的是「放弃」这个动作本身。用户点「否」表达的是
        「我不想现在退」，但窗口此时已经销毁，无法回到游戏里，所以两种情况
        都不落盘，只是提示文案不同（见 :meth:`_handle_exit`）。
        """
        if not self.replay_data and not self.story_history:
            return True  # 什么都没生成，没什么可失去的，不必打断
        errors = list(getattr(self, "_session_errors", None) or [])
        hint = f"\n（本次会话出现 {len(errors)} 次生成异常）" if errors else ""
        return self._dialog_ask(
            "放弃本次副本",
            "本次副本还没有走到结局。\n"
            "副本不支持中途存档，退出后这一局的内容不会保留，也无法接续。\n"
            f"确定放弃吗？{hint}")

    def _handle_exit(self):
        """用户关闭副本窗口后的退出处理（在主线程、``hello_imgui.run()`` 返回后调用）。

        语义分两档，与「能不能接续」对齐：

        - 结局已达成：值得留档，则问「是否保存本次回放」（自动保存已存过就
          不再重复问）。
        - 未达成结局：本版没有中途存档能力，只有「放弃」这一种结果。确认一次
          之后什么都不落盘——不留接不上的半成品，也不创建角色。
        """
        if self.is_replay:
            return
        thread = getattr(self, "_ending_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=15)
        if not self.dungeon_ended:
            if self.pending_ending is not None:
                # 结局已触发、文本生成未结束（线程仍在跑）：结局文本兜底为结局名，
                # 让落盘的回放/报告与后续线程 finally 的写法一致
                name = (self.pending_ending or {}).get("name", "")
                if not self.ending_text:
                    self.ending_text = f"结局：{name}"
                self._record_ending()
                self._finalize(completed=True, reason="结局已触发，生成未结束")
            else:
                self._finalize(completed=False, reason="未触发结局就退出")
                if not self._confirm_abandon():
                    # 窗口已销毁，回不到游戏里；只能把「没保住」说清楚，
                    # 而不是让玩家以为点了「否」就还能继续
                    self._dialog_info(
                        "本次副本已结束",
                        "窗口已关闭，这一局没有保留。\n"
                        "下次请走到结局再退出——未达成结局的一局没有可保存的内容。")
            return
        if self._replay_saved:
            return
        if getattr(self, "mode", "explore") == "challenge":
            # 挑战模式：不涉及角色，仅询问是否保存回放到 data/user
            if self._dialog_ask(
                    "保存回放", "结局已达成。\n是否保存本次挑战的回放？"):
                self._save_replay_record(auto=False)
            return
        if self._dialog_ask(
                "保存回放", "结局已达成。\n是否保存本次副本回放？\n"
                            "（保存回放需要角色，或现在创建角色）"):
            self._save_replay_record(auto=False)


# ------------------ data/user 结局索引文件 ------------------
# 挑战模式达成的重要结局统一记录于此，索引结构便于后续按图标展示、
# 悬停查看结局文本或点击进入对应回放。

def _user_endings_path() -> str:
    return os.path.join(data_dir(), "user", "endings.json")


def _load_user_endings() -> list:
    data = load_json_with_backup(_user_endings_path())
    if not isinstance(data, dict):
        return []
    records = data.get("records", [])
    return records if isinstance(records, list) else []


def _save_user_endings(records: list):
    # 原子写 + .bak：结局索引是玩家的长期收集成果，不能因一次崩溃写坏
    write_json_atomic(_user_endings_path(), {"version": 1, "records": records})


def append_user_ending_record(record: dict) -> dict:
    """把挑战模式达成的重要结局索引追加到 data/user/endings.json（去重）。"""
    records = _load_user_endings()
    for existing in records:
        if (scenario_id_of(existing) == scenario_id_of(record)
                and existing.get("trigger_index") == record.get("trigger_index")):
            return existing
    records.append(record)
    try:
        _save_user_endings(records)
    except Exception as e:
        process_log.log(f"[Ending] 用户结局索引写入失败: {e}")
        return None
    return record


def update_user_ending_record(updated: dict):
    """保存回放后回填其 replay_path。"""
    records = _load_user_endings()
    for existing in records:
        if (scenario_id_of(existing) == scenario_id_of(updated)
                and existing.get("trigger_index") == updated.get("trigger_index")):
            existing["replay_path"] = updated.get("replay_path", "")
            existing["ending_text"] = updated.get("ending_text", existing.get("ending_text", ""))
            break
    try:
        _save_user_endings(records)
    except Exception as e:
        process_log.log(f"[Ending] 用户结局索引回填失败: {e}")
