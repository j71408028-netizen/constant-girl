# -*- coding: utf-8 -*-
"""建角三轴初始化、自定义性格保真、无档案试跑与完整存档自检（§1.2）。

只跑离线纯服务与临时目录仓库，不建窗口、不联网、不写 data/。
断言字段来源、首次权益与副作用边界，不锁定具体场景分布或界面文案。

用法：``python tests/check_axis_creation.py``
"""

import json
import os
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core.models import BodyPreset, CharacterSnapshot, Landmark, Personality, ReportData  # noqa: E402
from persistence.character_repo import CharacterRepo  # noqa: E402
from services.axis_runtime import AxisPreview, initial_axis_fields  # noqa: E402
from services.creation_service import CreationService, customize_personality, merge_personality_preserve  # noqa: E402
from services.exploration.address_plan import AddressPlanner  # noqa: E402
from services.exploration.arbiter import SelectionArbiter  # noqa: E402
from services.exploration.character import CharacterAssembler  # noqa: E402
from services.exploration.context import ExplorationContext  # noqa: E402
from services.exploration.export import (  # noqa: E402
    build_export_card_data, build_full_save_data, restore_full_save)
from services.state_service import StateService  # noqa: E402

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


def make_personality(**kwargs):
    values = {
        "name": "温柔", "init_intrusion": 1.5, "depth_intrusion": 0.5,
        "init_destruction": 1.0, "depth_destruction": 0.0,
        "sensitivity": -0.5, "gravity": 0.0, "skip_base_prob": 3.0,
        "interpersonal_need": 0.7, "tolerance": 0.6,
        "public_restraint": 0.4, "description": "敬畏与悲悯",
        "baseline_c": 1.0, "baseline_e": 1.0, "baseline_r": 0.6,
        "r_in": -0.2, "r_out": -0.5, "explore_depth": -0.2,
    }
    values.update(kwargs)
    return Personality(**values)


def make_core(name="试跑娘", personality=None, uploaded_image=""):
    p = personality or make_personality()
    return {
        "name": name, "nick": "小试", "appellation": "",
        "original_height": 1.6, "height": 30.0,
        "body_parts": {"身高": 30.0, "臂长": 12.0, "手掌长度": 3.0},
        "personality_obj": p, "preset_obj": None,
        "base_intrusion": p.init_intrusion,
        "base_destruction": p.init_destruction,
        "greed": 0.0, "will": False, "will_status": None,
        "selected_tags": [], "intro_hidden": "", "intro_visible": "",
        "birthday": "", "uploaded_image": uploaded_image,
        "position": "",
    }


def make_ctx(folder, track="axis"):
    settings = {"comparison_count": 2, "axis_track": track,
                "use_preview_image_as_avatar": False}
    landmarks = [Landmark("高塔", 3.0, "vertical", "unique")]
    cat = SimpleNamespace(
        settings=settings,
        character_repo=CharacterRepo(folder),
        landmark_repo=Mock(),
        quip_repo=Mock(),
        merged_landmarks=landmarks,
        quips={}, detail_pools={},
        selected_styles=[], selected_quip_styles=[],
        state_service=StateService(),
    )
    cat.landmark_repo.load_style_registers.return_value = {}
    cat.quip_repo.load_meta.return_value = {"custom_types": {}}
    ctx = ExplorationContext.__new__(ExplorationContext)
    ctx.catalog = cat
    ctx._addresses = AddressPlanner(cat)
    ctx._arbiter = SelectionArbiter(cat, ctx._addresses)
    ctx._character = CharacterAssembler(cat.character_repo, settings)
    ctx._axis_inflight = False
    ctx._pending_requests = {}
    return ctx


# ==================== 1. 独立初始化与五条建角路径 ====================

p_table = make_personality()
fields = initial_axis_fields(p_table)
params = StateService.axis_params_for_character(p_table)
check("推荐值：出生读数取三轴基线",
      fields["axis_coordinates"] == (1.0, 1.0, 0.6))
check("有符号深度进入参数快照的 rhc.alpha_a",
      fields["axis_params"]["rhc"]["alpha_a"] == -0.2
      and fields["axis_event_log"] == [])
check("未定基线取中性 2.5 而非 0",
      am.initial_state(am.params_from_snapshot({"baseline": [None, None, None]})).coordinates
      == (am.NEUTRAL_COORDINATE,) * 3)
p_zero = make_personality(baseline_c=0.0, baseline_e=None, baseline_r=0.0)
check("显式零是合法下界而非未定",
      initial_axis_fields(p_zero)["axis_coordinates"] == (0.0, 2.5, 0.0))
# 旧档一次映射口径保持不变：接触=示人=旧介入度、俯视=旧破坏性，0 洗成 2.5
legacy_state = CharacterSnapshot(
    giantess_id="legacy", name="旧档", personality=make_personality(
        init_intrusion=0.0, init_destruction=2.2))
legacy_state.record_change(intrusion=0.0, destruction=2.2)
legacy_fields = StateService.axis_runtime_from_legacy(legacy_state)
check("旧档一次映射仍按旧两轴反推，不改为新基线",
      legacy_fields["axis_coordinates"] == (2.5, 2.5, 2.2))

with TemporaryDirectory() as folder:
    ctx = make_ctx(folder)
    repo = ctx.character_repo
    core = make_core()
    created = ctx.character_from_core_or_report(core)

    check("普通表单建角：独立写入三轴读数、参数与空日志",
          created.axis_coordinates == (1.0, 1.0, 0.6)
          and created.axis_params["rhc"]["alpha_a"] == -0.2
          and created.axis_event_log == [])
    check("普通表单建角：首次免费标志为未用，旧两轴保留旧潜质供回退",
          created.report_generated is False
          and created.intrusion == 1.5
          and created.destruction == 1.0)
    reloaded = repo.load(created.giantess_id)
    check("建角结果经角色库往返仍保真",
          reloaded.axis_coordinates == (1.0, 1.0, 0.6)
          and am.params_from_snapshot(reloaded.axis_params)
          == am.params_from_snapshot(created.axis_params))

    # 随机路径：randomized 只抖旧列，三轴列原样保留
    rng_p = p_table.randomized(
        SimpleNamespace(uniform=lambda lo, hi: (lo + hi) / 2))
    check("随机路径：三轴列不参与抖动、原样保留",
          rng_p.baseline_c == p_table.baseline_c
          and rng_p.baseline_e == p_table.baseline_e
          and rng_p.baseline_r == p_table.baseline_r
          and rng_p.explore_depth == p_table.explore_depth
          and rng_p.r_in == p_table.r_in)

    # 角色卡往返：性格全字段（含三轴列、日常特质）不丢失
    card = build_export_card_data(
        "卡片娘", "小卡", 1.6, p_table, BodyPreset("身材"), "", "", [], "", "")
    imported = Personality.from_dict(card["personality_data"])
    check("角色卡往返：性格、日常特质与三轴列逐项一致",
          imported == p_table
          and initial_axis_fields(imported) == fields)

    # 从报告建角：已有报告，不享首次免费
    report = ReportData(
        name="报告娘", nick="", height=30.0, original_height=1.6,
        body_parts=core["body_parts"], personality=p_table, preset=None,
        comparisons=[], quip_results=[], final_intrusion=1.2,
        final_destruction=0.9, size_category="huge", report_text="",
        detail_text="", curr_intrusion=1.2, curr_destruction=0.9)
    from_report = ctx.character_from_core_or_report(report)
    check("从报告建角：报告已用掉首次免费，三轴运行态留待首探映射",
          from_report.report_generated is True
          and from_report.axis_coordinates is None)

# ==================== 2. 自定义性格保真 ====================

base = make_personality()
values = {key: getattr(base, key) for key in (
    "init_intrusion", "depth_intrusion", "init_destruction",
    "depth_destruction", "sensitivity", "gravity", "skip_base_prob")}
values["init_intrusion"] = 3.3
customized = customize_personality(base, "自定义", True, values)
check("自定义性格手调旧滑块后仍保留三轴列与日常特质",
      customized.init_intrusion == 3.3
      and customized.baseline_c == base.baseline_c
      and customized.baseline_e == base.baseline_e
      and customized.baseline_r == base.baseline_r
      and customized.r_in == base.r_in
      and customized.r_out == base.r_out
      and customized.explore_depth == base.explore_depth
      and customized.interpersonal_need == base.interpersonal_need
      and customized.tolerance == base.tolerance
      and customized.public_restraint == base.public_restraint
      and customized.description == base.description)
check("未手动修改时直接返回基础性格对象",
      customize_personality(base, "温柔", False, values) is base)
card_p = make_personality(
    baseline_c=2.2, explore_depth=0.35, tolerance=0.8)
merged = merge_personality_preserve(base, card_p)
check("同名表项导入角色卡后保留卡上的三轴列与日常特质",
      merged.baseline_c == 2.2 and merged.explore_depth == 0.35
      and merged.tolerance == 0.8
      and merge_personality_preserve(None, card_p) is None)

# ==================== 3. 无档案试跑与承接 ====================

with TemporaryDirectory() as folder:
    ctx = make_ctx(folder)
    repo = ctx.character_repo
    core = make_core(name="试跑娘")
    outcome = {}
    preview = ctx.preview_axis_from_core(core, [], [], outcome=outcome)
    check("无档案试跑产出报告、工作快照与请求凭据",
          isinstance(preview, AxisPreview)
          and preview.report is not None
          and preview.batch["paid"] is False
          and preview.batch["exploration_cost"] == 0
          and preview.request_id)
    check("预览丢弃零副作用：角色库与磁盘都没有新增",
          repo.list_ids() == []
          and not os.path.isdir(os.path.join(repo.states_dir, preview.state.giantess_id)))
    check("试跑起点取自性格推荐基线而非旧潜质",
          tuple(preview.batch["actions"][0]["before"])
          == (1.0, 1.0, 0.6))

    kept = ctx.character_from_preview(preview)
    check("保留后不重演：读数、参数、日志、现场与余额逐项承接",
          kept.axis_coordinates == tuple(preview.batch["coordinates"])
          and kept.axis_params == preview.state.axis_params
          and kept.axis_event_log == preview.state.axis_event_log
          and kept.axis_scene == preview.state.axis_scene
          and kept.action_points == preview.state.action_points
          and kept.position == preview.state.position
          and kept.landmark_durability == preview.state.landmark_durability
          and kept.size_unlocks == preview.state.size_unlocks)
    check("保留后首次免费权益已消耗，不重复领取",
          kept.report_generated is True
          and repo.load(kept.giantess_id).report_generated is True)
    reused = ctx.report_from_core_or_character(kept, [], [],
                                               consume_points=kept.report_generated)
    settled = json.loads(json.dumps(kept.axis_event_log[-1]))
    check("承接后下一次探索按付费预算继续推进",
          reused is not None and settled["paid"] is True
          and settled["exploration_cost"] > 0
          and kept.action_points < preview.state.action_points
          and len(kept.axis_event_log) == len(preview.state.axis_event_log) + 1)

    # 探索主路径已单轨：显式 legacy 设置不再切回旧试跑
    old_ctx = make_ctx(folder, "legacy")
    check("显式 legacy 设置仍走三轴临时试跑",
          old_ctx.preview_axis_from_core(make_core(), [], []) is not None)
    ctx.dungeon_active = lambda: True
    busy_outcome = {}
    check("副本活动期试跑拒绝且不写盘",
          ctx.preview_axis_from_core(make_core(), [], [],
                                     outcome=busy_outcome) is None
          and busy_outcome.get("reason") == "dungeon_busy"
          and len(repo.list_ids()) == 1)

# ==================== 4. 极大体型的独立对比 ====================

with TemporaryDirectory() as folder:
    ctx = make_ctx(folder)
    rng = Mock()
    rng.uniform.return_value = 1.5
    rng.random.return_value = 0.
    height, status = CreationService.calculate_height("random", "", 0., 3., True, 100, rng)
    huge = dict(make_core(), height=height, will=True, will_status=status,
                body_parts=CreationService.get_body_parts(height, BodyPreset("样本")))
    ref = Landmark("天体直径", height, "horizontal", "common", horizontal_type="width")
    ctx.catalog.landmark_repo.get_styles.return_value = ["extension"]
    ctx.catalog.landmark_repo.load.return_value = [ref]
    ctx.catalog.merged_landmarks = []
    empty = ctx.preview_axis_from_core(huge)
    check("未选扩展风格时允许空报告，重看不依赖资源",
          not empty.report.comparisons and not empty.batch["actions"]
          and empty.report.document.groups[0].kind == "wait"
          and not empty.state.size_unlocks and not empty.batch["refund"]
          and ctx.axis_report(empty.state, json.loads(json.dumps(empty.batch))).report_text == empty.report.report_text)
    ctx.catalog.landmark_repo.load.assert_not_called()
    ctx.catalog.selected_styles = ["extension"]
    ctx.catalog.merged_landmarks = [ref]
    preview = ctx.preview_axis_from_core(huge)
    batch = preview.batch
    check("贪婪突破无现场仍有极大尺度对比，且不虚构行动或描述",
          preview.report.comparisons and ref.name in preview.report.report_text
          and all(g.kind == "comparison" for g in preview.report.document.groups)
          and not batch["actions"] and not preview.report.quip_results
          and tuple(batch["coordinates"]) == tuple(initial_axis_fields(huge["personality_obj"])["axis_coordinates"])
          and not preview.state.landmark_durability)
    kept = ctx.character_from_preview(preview)
    saved = ctx.character_repo.load(kept.giantess_id)
    paid = ctx.explore_axis(saved, "extreme-paid")
    balance = saved.action_points
    check("无现场付费测量可解锁，重取同一凭据不重复结算",
          paid["refund"] > 0 and all(row["part"] == "身高" or saved.size_unlocks.get(row["part"])
                                    for row in paid["scale_measurements"])
          and ctx.explore_axis(saved, "extreme-paid") == paid and saved.action_points == balance)
    ctx.catalog.selected_styles = []
    ctx.catalog.merged_landmarks = []
    check("取消扩展风格后仍可按原凭据重看",
          ctx.axis_report(saved, saved.axis_event_log[0]).report_text == preview.report.report_text)
    ctx.catalog.selected_styles = ["extension"]
    ctx.settings["blocked_words"] = [ref.name]
    ctx.catalog.merged_landmarks = [ref, Landmark("高塔", height / 10, "vertical", "unique",
                                             address="10000_100_10@W-A-B-C")]
    encounter = ctx.preview_axis_from_core(huge)
    check("适尺度现场可独立行动，屏蔽参照物不显示且不选描述",
          encounter.batch["actions"]
          and ref.name not in encounter.report.report_text
          and all(a["axis"] == 0 and "description" not in a for a in encounter.batch["actions"])
          and all(not r["quip_text"] for r in encounter.report.quip_results))


# ==================== 5. 完整存档与角色卡分离 ====================

with TemporaryDirectory() as folder:
    ctx = make_ctx(folder)
    repo = ctx.character_repo
    state = ctx.character_from_core_or_report(make_core(name="存档娘"))
    state.action_points = 37
    state.position = "10000_100_10@W-A"
    state.size_unlocks = {"臂长": "MEASURED"}
    state.landmark_durability = {"landmarks:t/高塔": 1.5}
    state.axis_scene = {"10000_100_10@W-A": {"tick": 4}}
    state.axis_event_log = [{"source": "exploration", "version": 3,
                             "request_id": "abc", "paid": False}]
    state.world_history = [{"pack_id": "w", "born": True}]
    repo.save(state)

    data = build_full_save_data(state, repo)
    card = build_export_card_data(
        state.name, state.nick, state.original_height, state.personality,
        BodyPreset("身材"), "", "", [], "", "")
    check("角色卡与完整存档分离：角色卡不含运行态",
          "axis_coordinates" not in card and "axis_event_log" not in card
          and "axis_coordinates" in data["character"]
          and data["format"] == "full_save")
    jsoned = json.loads(json.dumps(data, ensure_ascii=False))
    restored = restore_full_save(jsoned, repo)
    check("完整存档往返：三轴运行态、现场、位置、耐久与解锁接续一致",
          restored.axis_coordinates == state.axis_coordinates
          and am.params_from_snapshot(restored.axis_params)
          == am.params_from_snapshot(state.axis_params)
          and restored.axis_event_log == state.axis_event_log
          and restored.axis_scene == state.axis_scene
          and restored.position == state.position
          and restored.action_points == state.action_points
          and restored.landmark_durability == state.landmark_durability
          and restored.size_unlocks == state.size_unlocks
          and restored.world_history == state.world_history
          and restored.evolution == state.evolution
          and restored.personality == state.personality)
    check("完整存档导入避开重名 id，不覆盖原档",
          restored.giantess_id != state.giantess_id
          and len(repo.list_ids()) == 2
          and repo.load(state.giantess_id).action_points == 37)
    bad = False
    try:
        restore_full_save({"version": "2.0", "name": "伪装卡"}, repo)
    except ValueError:
        bad = True
    check("非完整存档格式被拒绝", bad)

print(f"\n建角与导入自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败：" + "、".join(failures))
    sys.exit(1)
