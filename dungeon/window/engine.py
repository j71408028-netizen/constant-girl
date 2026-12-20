"""副本推进核心逻辑：AI 生成、固定文本推进、伤亡结算、回放步进与关闭处理。"""

import os
import threading
import time

from dungeon import process_log
from dungeon import replay
from dungeon import script_text
from dungeon.audio.chapters import find_chapter, is_terminating_chapter, overflow_jump_target
from dungeon.characters import CharacterLedger
from dungeon.details import (build_detail_query_prompt, format_detail_label,
                             parse_character_updates, parse_detail_queries)
from dungeon.models import DungeonTextType
from dungeon.response import canonical_history_entry, extract_stream_text, parse_final_json
from dungeon.splitter import (split_full_text, split_stream_units,
                              strip_display_markers, strip_speaker_markers)
from dungeon.speaker_notation import LITERARY
from core.ai import describe_ai_error
from core.content_rating import resolve_display_text
from core.logic import apply_size_unlock_updates, compute_casualty

#: 预生成等细节提问落地的上限；超时按现有上下文继续，不让预生成无限停摆
DETAIL_QUERY_WAIT_SECONDS = 8.0


class DungeonStoryEngine:
    # ---------- 核心逻辑 ----------
    def _on_next_step(self):
        # 覆盖层（对话记录等）打开时进入阅读模态：键盘推进也挂起
        # （鼠标点击由 _on_mouse_click 处理为「关闭覆盖层」）
        if self.overlay_open():
            return
        if self._click_debounced():
            return
        if self.is_replay:
            self._last_click_time = time.time()
            # 回放与实时共用同一条点击机：点一下补满当前段，再点才揭下一句；
            # 队列见底才去取下一条记录
            if self._try_advance_paragraph():
                return
            self._replay_next_step()
            return

        if self._generating:
            return
        self._last_click_time = time.time()

        if self.pending_option is not None:
            return  # 选项弹窗进行中，打断正常的生成过程

        if getattr(self, "pending_mini_game", None) is not None:
            return  # 小游戏窗口进行中，等结果回传后再继续

        if self.dungeon_ended or self.pending_ending is not None:
            return  # 结局已生成或正在生成，故事结束

        # 显示段落推进：上屏不足最小字数则吞掉、未补满则补满、已补满才切段。
        # 三种情况都由 _try_advance_paragraph 消化；本逻辑段落没有待揭示的
        # 显示段落（队列空且无游标）时它返回 False，落到下面的生成链——
        # 本次点击转为一个新的逻辑段落。
        if self._try_advance_paragraph():
            return

        pending = self._peek_pending_insertion()
        if pending and not pending["delayed"]:
            self._consume_pending_insertion()
        elif self._in_fixed_text_chapter():
            # 固定文本章节：一次点击推进一个逻辑段落，全程不碰 AI
            self._advance_script()
        else:
            self._generate_next_text()

    def _click_debounced(self) -> bool:
        """0.4 秒内的第二次推进视为同一次点击（实时与回放共用）。

        回放也吃这条：没有它，连点会连着跨过好几条记录。
        """
        last = getattr(self, "_last_click_time", None)
        return last is not None and (time.time() - last) < 0.4

    def _generate_next_text(self):
        if self._generating:
            return

        self._generating = True

        def task():
            delayed_insert_pending = False
            success = False
            try:
                if getattr(self, "ai_client", None) is None:
                    self._frame.call(self._show_ai_error)
                    return
                # 预演化收养：优先使用提前生成好的下一段（在途则等待完成）
                pregen = self._take_pregen_for_next()
                if pregen is not None:
                    next_type = pregen["text_type"]
                    turn = pregen["turn"]
                    self.messages = list(pregen["messages_before"])
                    full_response_buffer = pregen["response"]
                    request_messages = None
                else:
                    next_type = self.dungeon_logic.get_next_text_type(self.current_text_type)
                    # 结束章节：所有段落类型被覆盖为「结局」，步进为 0
                    if self._in_terminating_chapter():
                        next_type = DungeonTextType.BACKGROUND
                    turn = self.prompt_builder.build_turn(next_type)
                    # 请求带完整提示词；历史只写 canonical（不存本轮现场快照）
                    request_messages = self.messages + [
                        {"role": "user", "content": turn.text}]
                    full_response_buffer = ""
                # 本段是延迟插入的衔接段：生成成功后插入段晋升为下一段
                delayed_insert_pending = bool(self.pending_insertions
                                              and self.pending_insertions[0].get("delayed"))

                prefix = self._display_type_prefix(next_type)

                self._pending_units = []
                current_item = {"type_str": prefix, "text": "", "speaker": None,
                                "highlight": False}
                self.story_history.append(current_item)

                if pregen is None:
                    # 空响应重试一次：流式路径对空串无处兜底，且空响应
                    # 偶发（实测约 1/20），重试对用户不可见（首趟没上屏）
                    for _attempt in range(2):
                        stream_generator = self.ai_client.generate_stream(
                            request_messages, temperature=0.8)

                        for chunk in stream_generator:
                            if self._closing:
                                return
                            full_response_buffer += chunk

                            partial_text = extract_stream_text(full_response_buffer)
                            if partial_text is not None:
                                # 记法强制：literary 方案的流式过程也不许把
                                # @说话人@ 带上屏；归一在进入分句器前完成
                                # （同一段的定稿归一下方 _parse_final_json 之后）。
                                partial_text = self._normalize_ai_text(partial_text)
                                # 内置分句器：首句进游标限速上屏，完整即定格；
                                # 后续完成句排队待点击
                                self._update_stream_units(current_item, partial_text)
                            else:
                                # 正文还没从响应里抽出（JSON 前导 / 输出不合规）：
                                # 整块送进分句器，首句进游标、其余排队——与正常
                                # 流式同构，不把原文整段直写上屏
                                cleaned_buf = full_response_buffer.replace("```json", "").replace("```", "").strip()
                                if not cleaned_buf.startswith("{"):
                                    cleaned_buf = self._normalize_ai_text(cleaned_buf)
                                    self._update_stream_units(current_item, cleaned_buf)

                            self._schedule_text_update()
                        if full_response_buffer.strip():
                            break

                    if self._closing:
                        return

                if not full_response_buffer.strip():
                    # 连续空响应（重试一次仍为空）：本段没有任何正文可提交。
                    # 提交历史、推进一步、写回放、跑触发判断都会在没有正文的
                    # 情况下消耗进度（甚至走进结局），所以整段撤回，让玩家再点。
                    self._drop_empty_step(current_item)
                    self._note_session_error(ValueError(
                        "AI 连续返回空内容（已重试一次），请再点一次继续"))
                    return

                ai_text, direction, custom_directions = self._parse_final_json(full_response_buffer)
                # 记法强制：literary 方案下模型偶尔串味写出的 @说话人@ 在这里
                # 剥掉，落盘 / 历史 / 回放 / 定稿切分一律用归一后的正文。
                ai_text = self._normalize_ai_text(ai_text)

                # 最终切分：整段正文按内置分句器定格，首句已由游标展示（或由此起
                # 始），其余排队。说话人（@X@）与高亮（==）标记在切分时解析进显示
                # 单元，落盘与下游一律用净文本
                final_units = split_full_text(ai_text)
                self._pending_units = final_units[1:]
                first_text = strip_display_markers(ai_text)
                if final_units:
                    current_item["speaker"] = final_units[0].speaker
                    current_item["highlight"] = final_units[0].highlight
                    current_item["text"] = final_units[0].text
                    first_text = final_units[0].text
                else:
                    current_item["text"] = first_text
                self._schedule_text_update()
                # 首句进游标：预生成整段就绪 / 实时流式都走同一条限速上屏。
                # 真流式下游标通常已在跑（_update_stream_units 已 start），
                # 此处把游标目标对齐到最终定稿的首句——流式分句与定稿切分之间
                # 有归一化差异，且不合规 JSON 的原文兜底目标远长于首句，必须收缩。
                if first_text:
                    if self._reveal_active():
                        self._reveal_align(current_item, first_text)
                    else:
                        self._reveal_start(current_item, first_text)
                # 首句定稿：带结构化说话人的台词才交给语音导演
                self._speak_item(current_item)

                # user 回合只存稳定上下文（章节 / 地点 / 叙事指令）；
                # 在场行、坐标、细节补充等现场快照留在本轮请求里，不进历史
                self.messages.append({"role": "user", "content": turn.canonical})
                # 对话历史中的 assistant 回合一律存规范 JSON 形状（见
                # canonical_history_entry）：原始响应跑格式时若原样入史，
                # 模型会模仿纯文本导致格式漂移自我强化
                self.messages.append({"role": "assistant", "content": canonical_history_entry(
                    ai_text, direction, custom_directions)})
                # 回合已解析并写入历史：提交首次出场 / 已提示部位 / 细节疑问消费
                self.prompt_builder.commit_turn(turn.effects)
                window = self._message_window_size()
                if len(self.messages) > window + 1:
                    self.messages = [self.messages[0]] + self.messages[-window:]

                # 落盘与结算链统一用剥离显示层标记后的净文本
                clean_text = strip_display_markers(ai_text)
                before_state = self.dungeon_state
                step_override = 0.0 if self._in_terminating_chapter() else None
                self.dungeon_state = self.dungeon_logic.evolve_attributes(
                    before_state, next_type, direction, self.personality,
                    custom_attrs_def=self.evolution_attrs,
                    custom_directions=custom_directions,
                    sensitivity_mods=self._apply_sensitivity_mods(),
                    action_points=self._current_action_points(),
                    step_override=step_override,
                )
                self.step_num = self.dungeon_state.total_steps

                step_info = {
                    "step": self.step_num,
                    "type": next_type.value,
                    "text": clean_text,
                    # 回放以逻辑段落为单位，把「本段有高亮」整体记下（显示层按
                    # 显示段落渲染，回放只出整段）
                    "highlight": any(u.highlight for u in final_units),
                    # 前缀随记录走：回放没有章节配置，现算会把结束章节算成「环境」
                    "type_prefix": prefix,
                    "intrusion_before": before_state.intrusion,
                    "destruction_before": before_state.destruction,
                    "depth_intrusion_before": before_state.depth_intrusion,
                    "depth_destruction_before": before_state.depth_destruction,
                    "custom_before": before_state.custom_attrs.copy(),
                    "direction": direction,
                    "custom_directions": custom_directions
                }
                if step_override is not None:
                    step_info["ending_chapter"] = True
                # 说话人只活在显示层，回放要靠它才知道这句念不念、念谁的声音；
                # 没标记的段落不写这个键（多数段落如此）
                display_text = replay.display_text_field(ai_text)
                if display_text:
                    step_info["display_text"] = display_text

                self._observe_characters(final_units, clean_text,
                                         step_info["step"])
                self._apply_prompted_unlocks(
                    clean_text, turn.effects.prompted_parts)
                self._finish_step(next_type, clean_text, step_info, check_unlock=True)
                # 本逻辑段落定稿：游标目标已不再增长，直接把首句补满。
                # 否则真流式下若首句比队列长，游标会继续按 30 字/秒慢慢爬，
                # 玩家点「生成下一段」时被 _try_advance_paragraph 拦在 ②。
                self._reveal_snap(current_item)
                # 细节探究：立即在后台询问 AI 想了解的细节，下次生成前解答；
                # 同一次调用搭车抽取角色状态（不增加请求次数）
                self._start_detail_query(clean_text, step_info["step"])
                success = True

            except Exception as e:
                process_log.log(f"流式任务执行异常: {e}")
                # 异常不再静默：写入会话错误清单（退出确认与日志会引用它）
                # 并在故事区提示一行，玩家可再次点击推进重试
                self._note_session_error(e)
            finally:
                self._generating = False
                # 延迟插入：本段为其衔接段，生成成功后插入段晋升为下一段
                if success and delayed_insert_pending:
                    if self.pending_insertions and self.pending_insertions[0].get("delayed"):
                        self.pending_insertions[0]["delayed"] = False
                # 预演化：下一次点击必然触发生成时，立即后台预生成下一段
                if success:
                    self._maybe_pregen_next()

        threading.Thread(target=task, daemon=True).start()

    def _observe_characters(self, units, text, step):
        """把本段落里的说话人 / 点名登记进运行期账本（确定性通道）。

        未知的 ``@X@`` 建临时角色；正文点名的已知角色记为「被提起」；
        连续两段出现升级为「在场」。只在回合成功后调用，构建提示词不写账本。
        """
        ledger = getattr(self, "characters", None)
        if not isinstance(ledger, CharacterLedger) or self.is_replay:
            return
        chapter = str(getattr(self, "current_chapter", "") or "")
        ledger.decay(step)
        ledger.note_mentions(text, step=step, chapter=chapter)
        for unit in units or ():
            speaker = getattr(unit, "speaker", None)
            if speaker:
                ledger.observe_speaker(speaker, step=step, chapter=chapter)

    def _apply_character_updates(self, updates, text, step, chapter):
        """吸收细节探究搭车抽取的角色状态（主线程执行）。"""
        ledger = getattr(self, "characters", None)
        if not isinstance(ledger, CharacterLedger) or self._closing:
            return
        changed = ledger.apply_updates(updates, text=text, step=step,
                                       chapter=chapter)
        if changed:
            process_log.log(f"[Characters] 吸收 {changed} 个角色更新")

    # ---------- 固定文本章节（章节字段 fixed_text） ----------
    def _advance_script(self):
        """推进一个逻辑段落；文本已播完则按章节收口（超限跳转 / 终止）。"""
        script = self._ensure_script()
        if script is None or self._script_index >= len(script.paragraphs):
            self._finish_script_chapter()
            return
        paragraph = script.paragraphs[self._script_index]
        self._script_index += 1
        self._present_script_paragraph(paragraph)

    def _ensure_script(self):
        """按当前章节的 fixed_text 取脚本（按「章节 + 路径」缓存，换章即失效）。

        文件缺失 / 读不动时降级为空脚本（没有任何段落）——下一次点击直接走
        :meth:`_finish_script_chapter` 收口，不会把会话卡死；作者那边由校验器
        （``validate._validate_fixed_text``）在保存与启动前报 error 拦住。
        """
        config = self._current_fixed_text()
        rel = str(config.get("path") or "")
        if not rel:
            self._script = None
            self._script_key = None
            return None
        key = (self.current_chapter or "", rel)
        if self._script is not None and self._script_key == key:
            return self._script
        absolute = self._resolve_scenario_file(rel)
        if absolute is None:
            process_log.log(f"[Script] 固定文本文件不存在：{rel}")
            script = script_text.parse_script("")
        else:
            loaded, error = script_text.load_script_file(absolute)
            if loaded is None:
                process_log.log(f"[Script] 固定文本读取失败（{rel}）：{error}")
                script = script_text.parse_script("")
            else:
                script = loaded
        for warning in script.warnings:
            process_log.log(f"[Script] {rel} {warning}")
        self._script = script
        self._script_key = key
        self._script_index = 0
        self._script_exhausted = False
        process_log.log(f"[Script] 已载入固定文本「{rel}」："
                        f"{len(script.paragraphs)} 个逻辑段落")
        return script

    def _resolve_scenario_file(self, rel_path):
        """把方案内的相对路径解析成绝对路径；找不到返回 None。"""
        rel = str(rel_path or "").strip()
        if not rel:
            return None
        if os.path.isabs(rel):
            return rel if os.path.isfile(rel) else None
        candidates = []
        repo = getattr(self, "scenario_repo", None)
        scenario_id = getattr(self, "scenario_id", None)
        if repo is not None and scenario_id:
            try:
                # asset_dir 与 scenario_dir 同源（世界包根 / 自由根），挑战包
                # 这类素材在包外解出的会话会把它指向解包目录
                dir_of = (getattr(repo, "asset_dir", None)
                          or getattr(repo, "scenario_dir", None))
                if callable(dir_of):
                    candidates.append(os.path.join(dir_of(scenario_id), rel))
            except Exception:
                pass
        resolved = self._background.resolve_path(rel)
        if resolved:
            candidates.append(resolved)
        for path in candidates:
            if path and os.path.isfile(path):
                return path
        return None

    def _present_script_paragraph(self, paragraph):
        """上屏一个逻辑段落，并按它的指令演化属性。

        与 AI 段落同构：首句立即上屏、其余排队等点击揭示；段落本身（净文本）
        进对话历史、进剧情压缩、进回放，结算链走同一个 :meth:`_finish_step`。
        """
        directive = paragraph.directive
        in_ending = self._in_terminating_chapter()
        # 没有声明类型的段落按「环境」推进（步进值最小）；结束章节一律覆盖为结局
        text_type = directive.text_type or DungeonTextType.BACKGROUND
        display_type = DungeonTextType.BACKGROUND if in_ending else text_type

        # 没写段落类型的段落不显示类型前缀（纯叙述），有类型的照常显示
        prefix = (self._display_type_prefix(display_type)
                  if directive.text_type is not None else "")
        # 脚本正文里的高亮标记同样只作用于显示层，对话历史与回放存净文本
        clean_text = strip_display_markers(paragraph.text)
        # 固定文本章节的章节级 rating 只决定展示；指令演化、伤亡与历史仍读原文。
        config = self._current_fixed_text()
        adult_enabled = (getattr(self, "settings", None) or {}).get(
            "adult_content_display", True)
        decision = resolve_display_text(
            config.get("rating", "general"), adult_enabled, paragraph.text)
        shown_text = decision.text
        units = self._present_paragraph(clean_text, prefix=prefix,
                                        display_text=shown_text)

        custom_directions = directive.custom_directions
        # 固定文本段与 AI 段落一样进对话历史，后续 AI 章节才接得上上下文；
        # 一律用规范 JSON 形状（见 response.canonical_history_entry）
        self.messages.append({"role": "assistant", "content": canonical_history_entry(
            clean_text, directive.direction,
            {**directive.builtin_directions, **custom_directions})})
        window = self._message_window_size()
        if len(self.messages) > window + 1:
            self.messages = [self.messages[0]] + self.messages[-window:]

        # 只有「类型 + 方向」都写全的段落参与演化；否则冻结（仅累计计数）。
        # 结束章节的段落一律冻结（步进为 0，与 AI 段落同一条规则）。
        step_override = 0.0 if (in_ending or not directive.complete) else None

        before_state = self.dungeon_state
        self.dungeon_state = self.dungeon_logic.evolve_attributes(
            before_state, text_type, directive.direction, self.personality,
            custom_attrs_def=self.evolution_attrs,
            custom_directions=custom_directions,
            builtin_directions=directive.builtin_directions,
            sensitivity_mods=self._apply_sensitivity_mods(),
            action_points=self._current_action_points(),
            step_override=step_override,
        )
        self.step_num = self.dungeon_state.total_steps

        step_info = {
            "step": self.step_num,
            "type": display_type.value,
            "text": clean_text,
            "highlight": any(u.highlight for u in units),
            "intrusion_before": before_state.intrusion,
            "destruction_before": before_state.destruction,
            "depth_intrusion_before": before_state.depth_intrusion,
            "depth_destruction_before": before_state.depth_destruction,
            "custom_before": before_state.custom_attrs.copy(),
            "direction": directive.direction,
            "custom_directions": custom_directions,
            "step_override": step_override,
            "type_prefix": prefix,
        }
        if in_ending:
            step_info["ending_chapter"] = True
        display_text = replay.display_text_field(shown_text)
        if display_text:
            step_info["display_text"] = display_text
        if decision.replaced:
            step_info["display_trace"] = decision.as_trace()
        self._finish_step(display_type, clean_text, step_info)

    def _finish_script_chapter(self):
        """固定文本播完：与「段落数超限」走同一个收口。

        编辑器中作者配 ``overflow_target`` 决定去向（空串 = 离开章节）；结束章节
        按章节结算字段生成结局并终止。只收口一次——重复点击不会再触发跳转。
        """
        if self._script_exhausted:
            return
        if self.dungeon_ended or self.pending_ending is not None:
            return
        self._script_exhausted = True
        chapter = find_chapter(getattr(self, "chapters", None),
                               getattr(self, "current_chapter", None))
        if chapter is None:
            return
        target = overflow_jump_target(chapter, self.chapters)
        if is_terminating_chapter(chapter):
            process_log.log(f"[Script] 结束章节「{chapter.get('name')}」文本播完，终止副本")
            self._terminate_from_ending_chapter(chapter)
        else:
            process_log.log(f"[Script] 章节「{chapter.get('name')}」文本播完，"
                            f"跳转到「{target or '离开章节'}」")
            self._enter_chapter(target, record=True)

    # ---------- 细节探究 ----------
    def _should_ask_detail(self) -> bool:
        """本章是否还没问过细节（每章只问一次，换章由 _enter_chapter 复位）。"""
        return getattr(self, "_detail_query_chapter", None) is None

    def _start_detail_query(self, paragraph_text, step=None):
        """本章第一段写完后，在后台问一次 AI 想了解哪些细节。

        **按章降频**：逐段提问的产物寿命只有一段（第 N 段问、第 N+1 段注入），
        只允许问「下一段就能解释的疑问」，因此必然退化成泛泛的废话，还让
        ``_start_pregen`` 每段都要等它落地。现在整章只问一次，结果留在
        ``_detail_queries`` 里整章有效，由 ``build_turn`` 在正文提到该线索时
        才注入、``commit_turn`` 累加注入次数。

        同一请求搭车抽取角色更新（``characters``）；失败时复位「问过」标记，
        下一次生成会重试一次，不让一次网络抖动废掉整章。
        """
        if self._in_fixed_text_chapter():
            return  # 固定文本章节没有 AI 生成，细节探究无处消费
        if getattr(self, "_detail_querying", False):
            return
        if not self._should_ask_detail():
            return  # 本章已经问过
        client = getattr(self, "ai_client", None)
        if client is None or self._closing:
            return
        self._detail_querying = True
        # 先占位再起线程：避免同一章被并发问两遍（异常时在 finally 里复位）
        self._detail_query_chapter = str(getattr(self, "current_chapter", "") or "")
        done = getattr(self, "_detail_query_done", None)
        if done is not None:
            done.clear()
        chapter = self._detail_query_chapter

        def run():
            ok = False
            try:
                replay = getattr(self, "replay_data", [])
                recent = [e.get("text") for e in replay[:-1]
                          if isinstance(e, dict) and e.get("text")]
                chapter_obj = find_chapter(getattr(self, "chapters", None), chapter)
                chapter_note = str((chapter_obj or {}).get("note") or "").strip()
                summarizer = getattr(self, "story_summary", None)
                memory = (summarizer.prompt_block()
                          if summarizer is not None else "")
                messages = build_detail_query_prompt(
                    paragraph_text, recent_texts=recent,
                    chapter_name=chapter,
                    coupling_level=getattr(self, "coupling_level", None),
                    memory_block=memory, chapter_note=chapter_note)
                raw = client.generate(messages, temperature=0.5)
                # 校验语料只取剧情文本：提示词模板里的示例词不能充当对象
                corpus = "\n".join(
                    [str(paragraph_text), str(memory)]
                    + [str(t) for t in recent if t]
                    + [str(e.get("text") or "") for e in replay[-5:]
                       if isinstance(e, dict)])
                queries = parse_detail_queries(raw, corpus=corpus)
                updates = parse_character_updates(raw)
                if not self._closing:
                    self._detail_queries = queries
                    self._detail_injected = {}
                    ok = True
                    if queries:
                        labels = [format_detail_label(q) for q in queries]
                        process_log.log(
                            f"[DetailQuery] 本章线索（写满一章，按关键词注入）: "
                            f"{labels}")
                    if updates:
                        # 账本只在主线程改：后台线程把结果投递回帧时钟
                        self._frame.call(
                            self._apply_character_updates,
                            updates, paragraph_text, step, chapter)
            except Exception as e:
                process_log.log(f"[DetailQuery] 细节提问失败: {e}")
            finally:
                self._detail_querying = False
                if not ok:
                    # 没拿到结果就不算问过：留给后面的段落再试一次
                    self._detail_query_chapter = None
                if done is not None:
                    done.set()

        threading.Thread(target=run, daemon=True).start()

    # ---------- 预演化 ----------
    def _maybe_pregen_next(self):
        """下一次点击必然触发生成时，立即在后台预生成下一段（消除首字延迟）。

        预生成只在「世界状态已定、点击不可能转向」的时机发起：选项弹窗、
        插入段排队、结局待生成期间一律跳过（这些路径在各自收尾处补射）。
        生成的调用次数不变——只是把下一次的请求提前发出。
        """
        if getattr(self, "is_replay", False) or self._closing:
            return
        if self._in_fixed_text_chapter():
            return  # 固定文本章节的下一次点击只推进脚本，不必预生成
        if self.dungeon_ended or self.pending_ending is not None:
            return
        if self.pending_option is not None or self.pending_insertions:
            return
        if getattr(self, "pending_mini_game", None) is not None:
            return
        if getattr(self, "_pregen", None) is not None or getattr(self, "_pregen_inflight", False):
            return
        if getattr(self, "ai_client", None) is None:
            return
        self._start_pregen()

    def _start_pregen(self):
        """后台预生成下一段：缓存 (turn, 生成前历史, 原始响应, 段落类型)。

        细节提问现在每章只发一次，所以这条等待一章里最多真正生效一次（第一次
        预生成与本章提问几乎同时起跑）；其余时候 Event 已是置位状态，直接放行。
        等待发生在后台线程里，不占帧循环；超时则按现有上下文继续。
        """
        # build_turn 不写会话状态；预生成失败直接丢弃产物即可，无需快照还原。
        messages_before = list(self.messages)
        self._pregen_inflight = True

        def run():
            response = ""
            next_type = None
            turn = None
            try:
                done = getattr(self, "_detail_query_done", None)
                if done is not None and not done.wait(
                        timeout=DETAIL_QUERY_WAIT_SECONDS):
                    process_log.log("[Pregen] 等细节提问超时，按现有上下文生成")
                if self._closing:
                    return
                next_type = self.dungeon_logic.get_next_text_type(
                    self.current_text_type)
                # 结束章节：所有段落类型被覆盖为「结局」，步进为 0
                if self._in_terminating_chapter():
                    next_type = DungeonTextType.BACKGROUND
                turn = self.prompt_builder.build_turn(next_type)
                request_messages = messages_before + [
                    {"role": "user", "content": turn.text}]
                for chunk in self.ai_client.generate_stream(
                        request_messages, temperature=0.8):
                    if self._closing:
                        return
                    response += chunk
            except Exception as e:
                process_log.log(f"[Pregen] 预生成失败，改回实时路径: {e}")
                return
            finally:
                self._pregen_inflight = False
            if not self._closing and response.strip() and turn is not None:
                self._pregen = {
                    "turn": turn,
                    "messages_before": messages_before,
                    "response": response,
                    "text_type": next_type,
                }
                process_log.log("[Pregen] 下一段已预生成")

        threading.Thread(target=run, daemon=True).start()

    def _take_pregen_for_next(self):
        """取用预生成结果；仍在途则等待完成（收养，不重复发请求）。

        预生成后、点击前世界状态不会变化（选项/插入/结局存在时不会预生成），
        因此无需校验有效性。失败或无预生成返回 None，走实时请求路径。
        """
        pregen = getattr(self, "_pregen", None)
        if pregen is None and getattr(self, "_pregen_inflight", False):
            while self._pregen_inflight and not self._closing:
                time.sleep(0.05)
            pregen = getattr(self, "_pregen", None)
        self._pregen = None
        return pregen

    def _normalize_ai_text(self, text: str) -> str:
        """按方案记法归一 AI 正文：literary 下不允许出现 ``@说话人@``。

        提示词已声明强制写法，但模型偶尔串味；这里做运行时兜底，保证
        「方案内不许混用」不依赖模型自觉。高亮 ``==`` 与记法无关，保留。
        """
        if getattr(self, "speaker_notation", None) == LITERARY:
            return strip_speaker_markers(text)
        return text

    def _update_stream_units(self, current_item, partial_text):
        """流式中用内置分句器更新显示：首句（未完句尾）流式展示，完整即定格。

        后续已完成的句不直接上屏，排队到 ``_pending_units``，等用户点击后
        由 ``_try_advance_paragraph`` 逐句揭示。同一文本整体重算，天然幂等。
        显示单元携带说话人（``@说话人@``）与高亮（``==``）标记的解析结果
        （见 dungeon/splitter.py）。记法归一由调用方在进入本方法前完成，
        本方法只做显示投影。

        **上屏速度与 chunk 到达解耦**：这里只起游标（``_reveal_start``）或延长
        游标目标（``_reveal_extend``），实际出字由帧时钟按 30 字/秒推进，因此
        AI 吐字再快也不会加速上屏。分句器读的是 ``partial_text``（已收全文），
        不受限速影响、始终领先。
        """
        units, tail = split_stream_units(partial_text)
        head = units[0] if units else tail
        current_item["speaker"] = head.speaker
        current_item["highlight"] = head.highlight
        self._pending_units = list(units[1:])
        # 只延长目标，不直写 current_item["text"]——游标位置由限速循环掌握。
        # current_item["text"] 仍是落盘/回放用的净文本（见 _finish_step），
        # 游标收尾后会由 _reveal_snap 对齐到全文。
        if head.text:
            # 真流式的首个 chunk 起游标（JSON 前导分支没起、定稿又远未到）；
            # 已有游标则只延长目标
            if self._reveal_active():
                self._reveal_extend(current_item, head.text)
            else:
                self._reveal_start(current_item, head.text)

    def _apply_prompted_unlocks(self, text: str, parts=None):
        """把 AI 针对被注意到部位返回的段落写入该部位解锁信息（写入规则与报告正文一致）。

        在 AI 段落返回后、触发器判定前调用，避免触发器（选项/插入/结局）打断正常流程时漏写。
        ``parts`` 取本回合构建产物的 effects；不传时回退会话上的旧字段。
        """
        if parts is None:
            parts = getattr(self, "prompted_parts", None) or set()
        if not parts:
            return
        char = self.character
        if char is None:
            return
        text = (text or "").strip()
        if not text:
            return
        try:
            info_update_rate = float((self.settings or {}).get("info_update_rate", 0.5))
        except (TypeError, ValueError):
            info_update_rate = 0.5
        char.size_unlocks = apply_size_unlock_updates(
            char.size_unlocks, {part: text for part in parts}, info_update_rate)

    # ---------- 结束章节 / 章节段落上限 ----------
    def _in_terminating_chapter(self) -> bool:
        """当前是否处于结束章节（段落类型被覆盖为结局、步进为 0）。"""
        chapter = find_chapter(getattr(self, "chapters", None),
                               getattr(self, "current_chapter", None))
        return is_terminating_chapter(chapter)

    def _record_story_summary(self, text_type, text):
        """把本段写入剧情压缩器，并按块触发压缩。

        实时路径把满块的 AI 压缩放到后台线程（切块在主线程、写回按序号
        保序），避免每 20 段在主线程同步等 AI。回放 / 无 AI 客户端沿用
        同步压缩（只走快速的内部算法，行为不变）。
        """
        summarizer = getattr(self, "story_summary", None)
        if summarizer is None:
            return
        try:
            type_value = text_type.value if hasattr(text_type, "value") else str(text_type)
        except Exception:
            type_value = str(text_type)
        chapter = getattr(self, "current_chapter", "") or ""
        summarizer.record(type_value, text, chapter_name=chapter)
        ai_client = getattr(self, "ai_client", None)
        if getattr(self, "is_replay", False) or ai_client is None:
            summarizer.maybe_compress(self.dungeon_state.total_steps,
                                      chapter_name=chapter, ai_client=ai_client)
            self._apply_summary_character_updates(summarizer)
            return
        taken = summarizer.detach_chunk(chapter_name=chapter)
        if taken is not None:
            self._start_summary_compress(summarizer, taken, ai_client)
        # 喂给账本的是已写回的搭车更新（异步写回后由后台再投递一次）
        self._apply_summary_character_updates(summarizer)

    def _start_summary_compress(self, summarizer, taken, ai_client):
        """后台压缩一块；写回后把搭车的角色更新投递回主线程喂账本。"""
        seq, chunk, label = taken

        def run():
            try:
                result = summarizer.compress_chunk(chunk, ai_client)
            except Exception as e:
                process_log.log(f"[Summary] 后台压缩异常，改用内部算法: {e}")
                result = (summarizer._fallback_summary(
                    [t for _t, t, _c in chunk if t]), [], [])
            summarizer.apply_result(seq, label, result, chunk)
            self._frame.call(self._apply_summary_character_updates, summarizer)

        threading.Thread(target=run, name="dungeon-summary", daemon=True).start()

    def _apply_summary_character_updates(self, summarizer):
        """把摘要压缩搭车抽取的角色更新喂给运行期账本（主线程执行）。"""
        ledger = getattr(self, "characters", None)
        if not isinstance(ledger, CharacterLedger) or self._closing \
                or self.is_replay:
            return
        step = int(getattr(self.dungeon_state, "total_steps", 0) or 0)
        chapter = str(getattr(self, "current_chapter", "") or "")
        for anchor, updates in summarizer.drain_character_updates():
            changed = ledger.apply_updates(updates, text=anchor, step=step,
                                           chapter=chapter)
            if changed:
                process_log.log(f"[Characters] 摘要搭车吸收 {changed} 个角色更新")

    def _check_chapter_overflow(self):
        """章节段落数超限：普通章节跳转到 overflow_target，结束章节终止副本。"""
        if self.is_replay or self.dungeon_ended or self.pending_ending is not None:
            return
        chapter = find_chapter(getattr(self, "chapters", None),
                               getattr(self, "current_chapter", None))
        if not chapter:
            return
        try:
            limit = int(chapter.get("max_paragraphs", 99) or 99)
        except (TypeError, ValueError):
            limit = 99
        if self.dungeon_state.chapter_steps < max(1, limit):
            return
        target = overflow_jump_target(chapter, self.chapters)
        if is_terminating_chapter(chapter):
            process_log.log(f"[Chapter] 结束章节「{chapter.get('name')}」达到最大段落数（{limit}），终止副本")
            self._terminate_from_ending_chapter(chapter)
        else:
            process_log.log(f"[Chapter] 章节「{chapter.get('name')}」达到最大段落数（{limit}），"
                  f"跳转到「{target or '离开章节'}」")
            self._enter_chapter(target, record=True)

    def _terminate_from_ending_chapter(self, chapter: dict):
        """结束章节段落数耗尽：按章节结算配置生成结局并终止副本。

        结算字段直接取章节自身配置（键名与 :meth:`_apply_ending_effects` 读的那套
        一致），装进 ``pending_ending`` 交给结局生成管线。
        """
        name = str(chapter.get("name") or "结局").strip()
        effects = {
            "name": name,
            "intrusion_delta": chapter.get("intrusion_delta", 0),
            "destruction_delta": chapter.get("destruction_delta", 0),
            "casualty_step": chapter.get("casualty_step", 0),
            "action_points_refund": chapter.get("action_points_refund", 0),
            "custom_deltas": dict(chapter.get("custom_deltas") or {}),
            "icon_path": chapter.get("icon_path", ""),
            # 结局决定她出来后站在哪（结局传送是副本改写主世界位置的唯一入口）
            "exit_address": chapter.get("exit_address", ""),
        }
        self.pending_ending = {"name": name, "effects": effects,
                               "trigger_index": -1, "chapter": chapter.get("name")}
        self._start_ending_generation()

    def _finish_step(self, text_type, text, step_info, check_unlock: bool = False):
        """步进收尾：结算章节效果覆盖与伤亡、写入回放，并检查解锁与触发器。"""
        self._apply_effect_overrides()
        casualty_increase = self._record_casualties(
            text_type, text, step_override=step_info.get("step_override"))

        step_info["intrusion_after"] = self.dungeon_state.intrusion
        step_info["destruction_after"] = self.dungeon_state.destruction
        step_info["depth_intrusion_after"] = self.dungeon_state.depth_intrusion
        step_info["depth_destruction_after"] = self.dungeon_state.depth_destruction
        step_info["custom_after"] = self.dungeon_state.custom_attrs.copy()
        step_info["casualty_increase"] = casualty_increase
        step_info["total_casualties_after"] = self.dungeon_state.total_casualties
        self.replay_data.append(step_info)

        if check_unlock:
            self._check_unlock_coord()
        self.current_text_type = text_type
        self.last_ai_text = text
        # 确定性关键事件：介入度/破坏性跨过整数阈值时登记里程碑
        summarizer = getattr(self, "story_summary", None)
        if summarizer is not None:
            before_i, after_i = step_info["intrusion_before"], step_info["intrusion_after"]
            before_d, after_d = step_info["destruction_before"], step_info["destruction_after"]
            if int(before_i) != int(after_i):
                if after_i > before_i:
                    summarizer.record_key_event(f"介入度突破{int(after_i)}，人们对她的态度升级")
                else:
                    summarizer.record_key_event(f"介入度回落到{int(after_i)}以下")
            if int(before_d) != int(after_d):
                if after_d > before_d:
                    summarizer.record_key_event(f"破坏性突破{int(after_d)}，周围环境遭到更大改变")
                else:
                    summarizer.record_key_event(f"破坏性回落到{int(after_d)}以下")
        # 剧情压缩：记录本段并按块（默认 20 段）压缩
        self._record_story_summary(text_type, text)
        # 步进收尾开启新一轮判定：本轮含它派生的结算重判（见 _begin_trigger_round）
        self._begin_trigger_round()
        self.check_triggers()
        # 触发器判定后再检查章节段落数上限，避免同一步内先跳转又被覆盖
        self._check_chapter_overflow()

    def _record_casualties(self, text_type: DungeonTextType, text: str,
                           step_override: float = None) -> float:
        """按探索模式的伤亡定义计算本段伤亡，追加到数组并累加总计。

        结束章节内步进为 0，本段不产生伤亡；固定文本里没写全指令的段落同样
        冻结（``step_override == 0``），只推进计数、不产生伤亡。
        """
        frozen = step_override is not None and float(step_override) == 0.0
        if self._in_terminating_chapter() or frozen:
            self.dungeon_state.casualty_evolution.append(0.0)
            return 0.0
        step = text_type.step_value
        if self.dungeon_logic is not None:
            step = self.dungeon_logic.step_overrides.get(text_type.value, step)
        height = max(1.0, self.height or 1.0)
        increase = compute_casualty(height, step, self.dungeon_state.destruction, text)
        self.dungeon_state.total_casualties += increase
        self.dungeon_state.casualty_evolution.append(increase)
        return increase

    def _replay_next_step(self, auto_close: bool = True):
        """推进到下一个「看得见东西」的记录，一次点击只消耗这么一条。

        章节进入、跳转、效果覆盖、窗口视效这些记录没有正文，随同一次点击落地
        后继续往下取——否则玩家会连点几次却看不到任何反应（开场若首条是章节
        记录，画面就一直停在上一条）。可见记录是正文、选项行、小游戏行与结局。

        ``auto_close`` 为假时（刚进入回放的那一次调用）播完记录也不关窗：整份
        记录只有环境、没有正文时（例如开局就中断的短回放），一开窗就自动关闭
        看起来像闪退；留给玩家自己点关。
        """
        def finish(message):
            process_log.log(message)
            if auto_close:
                self._request_close()

        if self.dungeon_ended:
            finish("回放结束")
            return
        while self.current_replay_index < len(self.loaded_replay):
            record = self.loaded_replay[self.current_replay_index]
            self.current_replay_index += 1
            # 账本快照与身份记录都不参与步进（前者已在 _init_replay 里还原，
            # 后者在那里已经用于确定所属方案）
            if isinstance(record, (replay.CharactersRecord, replay.ScenarioRecord)):
                continue
            if isinstance(record, replay.ChapterRecord):
                self._replay_chapter(record)
                continue
            if isinstance(record, replay.TriggerRecord):
                if self._replay_trigger(record):
                    return
                continue
            if isinstance(record, replay.EndingRecord):
                self._replay_ending(record)
                return
            self._replay_step(record)
            return
        finish("回放结束（记录已播完）")

    def _replay_step(self, record):
        """复现一个逻辑段落：正文 + 状态快照，并按一步消耗效果覆盖时长。

        ``display_text``（原文带说话人 / 高亮标记时才有）交给同一条显示管线：
        说话人决定这一句念不念、念谁的声音，高亮按显示段落渲染。旧记录没有这个
        字段，退回净文本——照旧逐句渐显，只是不念。
        """
        self._present_paragraph(record.text, prefix=record.prefix,
                                highlight=record.highlight,
                                display_text=record.display_text)
        state = self.dungeon_state
        if record.intrusion_after is not None:
            state.intrusion = record.intrusion_after
        if record.destruction_after is not None:
            state.destruction = record.destruction_after
        if record.depth_intrusion_after is not None:
            state.depth_intrusion = record.depth_intrusion_after
        if record.depth_destruction_after is not None:
            state.depth_destruction = record.depth_destruction_after
        if record.custom_after is not None:
            state.custom_attrs = dict(record.custom_after)
        if record.total_casualties_after is not None:
            state.total_casualties = record.total_casualties_after
        state.casualty_evolution.append(record.casualty_increase)
        # 步数随记录还原：回放不经过 evolve_attributes，缺这一步 total_steps 恒为
        # 起始值——剧情压缩的分块节奏、结算报告的「总步数」都读它。记录没写步数
        # （旧文件）时是 0，与不回填等价
        state.total_steps = record.step
        self.step_num = record.step
        # 回放同样喂给剧情压缩器，保证概要/最近段落与实际推进一致
        self._record_story_summary(record.text_type, record.text)
        # 效果覆盖的时长以步计：实时在 _finish_step 里消耗，回放没有那一步，
        # 只能在这里对齐——否则滤镜/语音/音量一旦覆盖就持续到换章
        self._apply_effect_overrides()

    # ---------- 生成错误 ----------
    def _drop_empty_step(self, item):
        """撤回本段的占位：清掉排队句式与故事区里的空段落。

        空响应路径不产出正文，占位条目要是留在 ``story_history`` 里，故事区
        会多出一个空气泡（回放与截图也会带上）。
        """
        self._pending_units = []
        if self.story_history and self.story_history[-1] is item:
            self.story_history.pop()
        self._schedule_text_update()

    def _note_session_error(self, error) -> None:
        """记录一次生成异常：会话仍可重试，但异常必须可见。

        此前这里只有一行 ``print``，玩家看到的是"点了没反应"。现在异常写入
        ``_session_errors``（退出确认会提示本次出现几次异常，同时进过程日志），
        并在故事区插一行提示；副本不因此自动结束，玩家可再次点击推进重试。
        """
        message = f"{type(error).__name__}: {error}"
        errors = getattr(self, "_session_errors", None)
        if errors is None:
            self._session_errors = errors = []
        errors.append(message)
        # 玩家看的是可读原因（「连不上服务器」「API Key 无效」…），不是 SDK 原文；
        # 原文仍留在 ``_session_errors`` 里供收尾报告与日志排查。
        self._frame.call(lambda: self._show_ai_error(
            f"生成失败：{describe_ai_error(error)}"))

    def _show_ai_error(self, message: str = ""):
        """在故事区提示 AI 错误（未配置客户端 / 生成失败）。"""
        if self._closing:
            return
        self.story_history.append({
            "type_str": "【错误】",
            "text": message or "未配置 AI 客户端，请到“设置 → 副本AI设置”中完成配置后重试。",
            "speaker": None,
        })
        self._update_text_display()

    def _on_close(self):
        """收尾钩子：由 ``ui._on_before_exit``（库决定收尾时触发，GL 上下文仍在）
        经 ``base._finalize_close_once`` 调用一次，这里只做清理标记。迁移前这里会
        调 ``stop_dearpygui()``，imgui 下那一步已随迁移删除；业务侧主动关窗一律走
        ``base._request_close()``（§5-C1），契约由
        ``check_dungeon_window_contract.py`` 守住。"""
        self._closing = True
        # 尚未进入运行阶段（仍在入口选择页）直接关闭窗口时，
        # 不触发退出处理（未触发结局的数据丢失警告只对运行阶段有意义）
        if getattr(self, "_is_entry_phase", False):
            self._exit_from_entry = True
        # 挂起的重采样任务不必再跑：帧时钟会在 _finish_session 里连同其余任务一起丢掉
        self._background.cancel_pending_refresh()
        self._unregister_with_parent()

    # ---------- 辅助方法 ----------
    def _parse_final_json(self, response_text: str):
        custom_names = {
            attr["name"] for attr in self.evolution_attrs
            if attr["type"] == "custom"
        }
        return parse_final_json(response_text, custom_names)