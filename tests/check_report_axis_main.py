# -*- coding: utf-8 -*-
"""U1a 报告新轨主路径自检（步骤 1~3）。

覆盖：新轨参数装配（新列优先 / 哨兵 / 缺列回退 / 旧映射不变）、三轴适用状态
距离与通配、资源层三轴列读入、generate 的新轨事件链（坐标推进 / 事件日志 /
旧轨逐位不变 / 空语料与重放不改变结算）。不建窗口、不联网、不写 data/。

用法：``python tests/check_report_axis_main.py``
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


def close(a, b, tol=1e-9):
    return abs(a - b) <= tol


from core import axis_model as am  # noqa: E402
from core.models import Personality  # noqa: E402
from services.state_service import StateService as SS  # noqa: E402
from services.exploration import axis_selection as ax  # noqa: E402
from services.exploration import report as report_mod  # noqa: E402
from services.exploration.quips import select_quip_selection  # noqa: E402
from services.axis_runtime import AxisRuntime  # noqa: E402
from persistence.quip_repo import read_quips_csv  # noqa: E402

# ---------------- 1. 新轨参数装配 ----------------
new_p = Personality(
    "新", init_intrusion=1.0, depth_intrusion=0.0,
    init_destruction=2.0, depth_destruction=0.0,
    sensitivity=-0.5, gravity=0.8, skip_base_prob=3.0,
    baseline_c=1.0, baseline_e=None, baseline_r=3.0,
    r_in=-0.7, r_out=0.4, gamma=9.9, explore_depth=-0.25)
p = SS.axis_params_for_character(new_p)
check("新列优先：基线取 baseline_c/e/r、none 未定",
      p.baseline == (1.0, None, 3.0))
check("新列增益：r_in/r_out 直接作入射/出射增益",
      close(p.inbound_feedback_gain, -0.7)
      and close(p.outbound_feedback_gain, 0.4))
check("explore_depth 映射到 rhc.alpha_a，gamma 退役不读取",
      close(p.rhc.alpha_a, -0.25) and p.action_point_strength == 0.0)

old_p = Personality(
    "旧", init_intrusion=2.0, depth_intrusion=0.0,
    init_destruction=3.0, depth_destruction=0.0,
    sensitivity=-1.5, gravity=2.0, skip_base_prob=3.0)
legacy = SS.axis_params_from_personality(old_p)
check("新列全缺省回退旧映射，且与旧 hook 逐位一致",
      SS.axis_params_for_character(old_p) == legacy)


class _NoNewColumns:
    """旧表行风格：完全没有新列属性。"""

    init_intrusion = 2.0
    init_destruction = 3.0
    sensitivity = -1.5
    gravity = 2.0


back = SS.axis_params_for_character(_NoNewColumns())
check("整表缺列回退旧映射",
      back.baseline == legacy.baseline
      and close(back.inbound_feedback_gain, legacy.inbound_feedback_gain)
      and close(back.outbound_feedback_gain, legacy.outbound_feedback_gain))
check("None 性格走旧映射（默认参数）",
      SS.axis_params_for_character(None) == SS.axis_params_from_personality(None))

# ---------------- 2. 三轴适用状态距离 ----------------
check("三轴距离：none 通配不贡献距离",
      close(ax.axis_pool_distance((2.0, 2.5, 3.0), (2, None, 3)), 0.0)
      and close(ax.axis_pool_distance((2.0, 2.5, 3.0), (3, None, 3)), 1.0))
check("三轴邻域命中：距离 <= 2.0",
      ax.axis_pool_matches((2.0, 2.0, 2.0), (3, 3, 3))
      and not ax.axis_pool_matches((1.0, 1.0, 1.0), (4, 4, 4)))
check("旧条目缺字段按全通配命中",
      ax.axis_pool_matches((4.5, 4.5, 4.5), None)
      and ax.axis_pool_matches((4.5, 4.5, 4.5), ("bad", 1)))

# ---------------- 3. 资源层三轴列 ----------------
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
axis_data = read_quips_csv(
    os.path.join(root, "data", "packs", "quips", "events_axis", "quips.csv"),
    "events_axis")
concrete = sum(
    1 for matrix in axis_data.values() for items in matrix.values()
    for item in items if any(x is not None for x in item.get("axis_applicable", ())))
check("events_axis 读入三轴列（157/159 有具体档）", concrete == 157,
      f"got {concrete}")

# ---------------- 4. 新轨主路径 ----------------
from core.models import Landmark  # noqa: E402
from services.exploration.arbiter import SlotRuling  # noqa: E402


class _StubQuipRepo:
    def load_style_registers(self, styles):
        return dict.fromkeys(styles, "")

    def load_meta(self, style):
        return {"custom_types": {}}


class _StubCatalog:
    def __init__(self, settings, quips):
        self.settings = settings
        self.quip_repo = _StubQuipRepo()
        self.merged_landmarks = []
        self.quips = quips
        self.detail_pools = {}
        self.state_service = SS()


class _StubAddresses:
    def durability_key(self, lm):
        return "k:" + lm.name

    def landmark_address(self, lm):
        return ""


class _StubArbiter:
    def __init__(self, n=2):
        self.n = n

    def arbitrate(self, candidates, position, height, durability, **kwargs):
        chosen = []
        for _ in range(self.n):
            lm = Landmark("楼", 30.0, "vertical", "common")
            chosen.append(SlotRuling(
                cand={"landmark": lm, "part": "腿", "ratio": 1.0,
                      "size": 30.0, "posture": []},
                addr="", lanes=[("events_axis", 1.0)], env_estimate=None))
        return {"chosen": chosen, "position": position or "", "stuck": None,
                "engaged": [], "coverage": {}, "promotions": []}


def _core_state():
    return {
        "base_intrusion": 2.0, "base_destruction": 2.0,
        "name": "她", "appellation": "她", "height": 30.0,
        "body_parts": {}, "personality_obj": new_p, "preset_obj": None,
        "selected_tags": [], "greed": 0.0, "will": False,
        "depth_intrusion": 0.0, "depth_destruction": 0.0,
        "landmark_durability": {}, "landmark_addresses": {}, "position": "",
    }


from core.shallow_layer import ShallowTraits  # noqa: E402

runtime = AxisRuntime(
    state=am.AxisState((2.0, 2.0, 2.0)),
    params=SS.axis_params_for_character(new_p),
    traits=ShallowTraits.neutral(),
    action_points=50.0)
engine = report_mod.ReportEngine(
    _StubCatalog({"comparison_count": 2}, axis_data),
    _StubAddresses(), arbiter=_StubArbiter(2))
data = engine.generate(_core_state(), ["events_axis"], axis_runtime=runtime)
results = data["quip_results"]
batch = data["axis_runtime"].event_log[-1]
check("重复目标只处理一次，超尺度离开不制造证据",
      len(results) == len(batch["actions"]) == 1
      and results[0]["axis_coordinates"] == runtime.state.coordinates
      and results[0]["event_type"] == "leave")
def _runtime_outcome(rt):
    """行动与读数，不含随描述语料变化的叙述文本。"""
    log = []
    for batch in rt.event_log:
        b = dict(batch)
        b["actions"] = [{k: v for k, v in a.items()
                         if k not in ("description", "csv_description", "quip_style")}
                        for a in batch.get("actions", [])]
        log.append(b)
    return rt.state, rt.action_points, log


for matrix in ({}, {"small": {(2, 2): [{"type": "contact.advance", "step": 99,
                                        "text": "完全不同的描述"}]}}):
    engine.catalog.quips = matrix
    other = engine.generate(_core_state(), [], axis_runtime=runtime)
    check("替换或移除语料不改变行动和读数",
          _runtime_outcome(other["axis_runtime"]) == _runtime_outcome(data["axis_runtime"]))
check("旧二维展示仅为投影",
      all((r["intrusion"], r["destruction"]) ==
          (r["axis_coordinates"][0], r["axis_coordinates"][2]) for r in results))

from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from dataclasses import asdict, replace
from core.models import CharacterSnapshot
from services.exploration.context import ExplorationContext
from services.exploration.arbiter import SelectionArbiter
from services.exploration.address_plan import AddressPlanner
from persistence.character_repo import CharacterRepo

with TemporaryDirectory() as folder:
    ctx = ExplorationContext.__new__(ExplorationContext)
    cat = ctx.catalog = _StubCatalog({"comparison_count": 2, "axis_track": "axis"}, {})
    cat.character_repo = CharacterRepo(folder)
    cat.landmark_repo = Mock()
    cat.landmark_repo.load_style_registers.return_value = {}
    cat.selected_styles = []
    cat.merged_landmarks = [Landmark("塔", 3., "vertical", "unique")]
    ctx._addresses = AddressPlanner(cat)
    ctx._arbiter = SelectionArbiter(cat, ctx._addresses)
    ctx._character = Mock()
    state = CharacterSnapshot("one", "她", height=30., personality=replace(new_p, baseline_c=4., explore_depth=.5),
                              body_parts={"臂长": 10., "手掌长度": 3.}, action_points=80)
    state.record_change(step=0., intrusion=1., destruction=2., casualties=0., source="test")
    state.axis_event_log = [{"source": "old"}]
    cat.character_repo.save(state)
    migrated = ctx.load_character_state("one")
    loaded = ctx.load_character_state("one")
    original = asdict(loaded)
    check("迁移保留旧日志且重复加载无推进",
          migrated.updated_at == loaded.updated_at and
          loaded.axis_event_log == state.axis_event_log and
          asdict(ctx.load_character_state("one")) == original)
    with patch.object(cat.character_repo, "save", side_effect=OSError):
        try:
            ctx.explore_axis(loaded, "first")
        except OSError:
            pass
        else:
            raise AssertionError("未尝试存档")
    check("存档失败内存与磁盘均不扣费",
          asdict(loaded) == original == asdict(cat.character_repo.load("one")))
    from services.exploration.axis_explore import settle
    outcomes = []
    for coords in [(0., 0., 0.), (4.5, 4.5, 4.5)]:
        rt = replace(AxisRuntime.from_snapshot(loaded), state=am.AxisState(coords))
        result = settle(cat, ctx._addresses, ctx._arbiter, ctx._snapshot_core(loaded), rt,
                        "same-world", {"塔": {"visible": True}})
        outcomes.append(([a["action"] for a in result["batch"]["actions"]],
                         result["landmark_durability"], result["batch"].get("exposure_lock")))
    check("只换先验不改变行动、耐久或锁", outcomes[0] == outcomes[1])
    with patch("core.axis_scene.reaction_roll", side_effect=[0., 1.]):
        receipt = ctx.explore_axis(loaded, "first")
    check("无报告结算，实际接触仅更新接触轴，旧轨不变",
          receipt["actions"] and loaded.axis_coordinates[0] > original["axis_coordinates"][0]
          and loaded.axis_coordinates[1:] == original["axis_coordinates"][1:]
          and asdict(loaded)["evolution"] == original["evolution"]
          and loaded.action_points < original["action_points"])
    restored = ctx.load_character_state("one")
    saved = asdict(restored)
    check("重启重试返回同一凭据", ctx.explore_axis(restored, "first") == receipt)
    with patch("services.exploration.context.build_report_text", side_effect=ValueError):
        try:
            ctx.axis_report(restored, receipt)
        except ValueError:
            pass
        else:
            raise AssertionError("应模拟呈现中断")
    check("呈现中断后仍能恢复同一凭据",
          ctx.explore_axis(ctx.load_character_state("one"), "first") == receipt)
    ctx.report_from_core_or_character(restored, [], [], True, request_id="first")
    ctx.axis_report(restored, receipt)
    check("重看不改存档", saved == asdict(restored) == asdict(cat.character_repo.load("one")))
    from services.exploration.report_text import build_report_document, build_report_text, display_lines
    from persistence.report_layout import read_layout, save_report
    from services.character.archive_export import _build_reports_section
    from pathlib import Path

    report = ctx.axis_report(restored, receipt)
    group, = report.document.groups
    check("遇阻后再试合并为一组，常规测量只返还一次",
          group.kind == "sequence" and group.ticks == (0, 1)
          and len(report.document.evidence) > len(group.ticks)
          and receipt["actions"][1]["retry"] and len(report.comparisons) == 1
          and receipt["refund"] == 3 and restored.size_unlocks[report.comparisons[0]["part"]])
    check("收支可核对", receipt["action_points_after"] == receipt["action_points_before"]
          - receipt["exploration_cost"] - receipt["travel_cost"] + receipt["refund"])
    changed = replace(restored, name="新名字", height=99., body_parts={}, intro_visible="新简介")
    check("重看使用事件时的角色和测量快照",
          ctx.axis_report(changed, receipt).report_text == report.report_text)
    path = Path(folder) / "r.txt"
    save_report(path, report.report_text, report.document)
    check("归档按类型恢复", list(display_lines(read_layout(path, path.read_text(encoding="utf8"))))
          == list(display_lines(report.document)))
    edited = "修改后的文本"
    path.write_text(edited, encoding="utf8")
    check("手工修改后索引失效，档案以当前文本为准",
          read_layout(path, edited) is None and edited in _build_reports_section([str(path)], True))
    legacy_sample = {**ctx._snapshot_core(restored), "total_casualties": 10,
                     "quip_results": [dict(part="身高", size_str="10", compare_text="对比",
                                           quip_text='本报告总计 "引文"\n📏 身高：<test>')]}
    doc = build_report_document(legacy_sample, {})
    text = build_report_text(doc)
    save_report(path, text, doc)
    html = _build_reports_section([str(path)], False)
    check("多行描述含排版符号仍保持类型，隐藏合计不误删正文",
          "ln-casualty'" not in html and "ln-quip" in html and "&lt;test&gt;" in html
          and list(display_lines(read_layout(path, text))) == list(display_lines(doc)))
    old = {k: receipt[k] for k in ("source", "request_id", "position", "coordinates",
                                   "height", "action_points", "action_points_before",
                                   "action_points_after")}
    old["version"] = 1
    old["actions"] = [dict(tick=0, key="old", action="take", before=[2.] * 3,
                           coordinates=[2.] * 3, durability_before=1., durability_after=.5,
                           comparison=dict(landmark=asdict(cat.merged_landmarks[0]),
                                           part="手掌长度", size=3., ratio=1.))]
    replay = ctx.explore_axis(replace(restored, axis_event_log=[old]), "first")
    old_doc = ctx.axis_report(restored, replay).document
    check("历史凭据仍可重看，不补造依据和分项收支",
          replay == old and old_doc.groups[0].kind == "take"
          and not old_doc.evidence and len(old_doc.footer) == bool(old["position"]))
    v2 = dict(old, version=2, budget=receipt["budget"], targets=1, remaining=0,
              actions=[dict(old["actions"][0], reason="contact", axis=0,
                            retry=False, candidates=1, score=.8)])
    check("第二版沿用地标和原选取依据",
          ctx.explore_axis(replace(restored, axis_event_log=[v2]), "first") == v2
          and ctx.axis_report(restored, v2).document.evidence)
    ctx.dungeon_active = lambda: True
    check("副本期间拒绝新探索", ctx.explore_axis(restored, "next") is None
          and asdict(restored) == saved)
    ctx.dungeon_active = lambda: False
    restored.action_points = 0
    check("预算不足整组拒绝", ctx.explore_axis(restored, "next") is None
          and restored.axis_event_log == loaded.axis_event_log)
    broken = CharacterSnapshot.from_dict({**saved, "axis_coordinates": [float("nan"), 1, 2],
                                          "axis_event_log": 42})
    check("损坏字段清理", broken.axis_coordinates is None and broken.axis_event_log == [])
    cat.settings["axis_track"] = "legacy"
    legacy_probe = CharacterSnapshot.from_dict({**saved, "giantess_id": "legacy-setting"})
    cat.character_repo.save(legacy_probe)
    probe_outcome = {}
    probe_receipt = ctx.explore_axis(legacy_probe, "next", outcome=probe_outcome)
    check("显式 legacy 设置不再切换探索主路径",
          probe_receipt is not None and probe_outcome.get("reason") == "ok"
          and asdict(ctx.load_character_state("one")) == saved)
    cat.settings["axis_track"] = "axis"

    cat.merged_landmarks = []
    wait = ctx.explore_axis(loaded, "empty")
    wait_report = ctx.axis_report(loaded, wait)
    check("无目标可完成探索且不伪造测量或事件",
          not wait["actions"] and not wait_report.comparisons
          and wait_report.document.groups[0].kind == "wait"
          and wait["stop"] == "no_target" and wait["exploration_cost"] > 0)
    before_cancel = asdict(loaded)
    disk_before = asdict(cat.character_repo.load("one"))
    with patch.object(ctx._arbiter, "arbitrate", return_value={"stuck": {"reason": "no_reachable"}}):
        cancelled = ctx.explore_axis(loaded, "cancel", resolve_stuck=lambda *_: None)
    check("取消不等于等待，整组不扣费不入档",
          cancelled is None and before_cancel == asdict(loaded)
          and disk_before == asdict(cat.character_repo.load("one")))

    from services.exploration.axis_explore import travel_quote, estimate_cost

    origin, mid, end = ("10000_100_10@W-" + part for part in ("A", "B", "B-C"))
    route = replace(loaded, position=origin, action_points=300)
    cat.character_repo.save(route)
    stuck = {"stuck": {"reason": "no_reachable"}}
    empty = {"stuck": None, "chosen": [], "position": end}
    seen = []

    def choose(snapshot, *_):
        seen.append((snapshot.position, snapshot.action_points))
        destination = mid if snapshot.position == origin else end
        snapshot.action_points = 0
        return {"kind": "address", "address": destination}

    with patch.object(ctx._arbiter, "arbitrate", side_effect=[stuck, stuck, empty]):
        moved = ctx.explore_axis(route, "route", resolve_stuck=choose)
    first, second = [estimate_cost(route.personality, travel_quote(
        replace(route, position=start), {"address": target}))
        for start, target in ((origin, mid), (mid, end))]
    available = moved["action_points_before"] - moved["exploration_cost"]
    check("连续移动逐段扣费，最终等待也保留落点和实际余额",
          seen == [(origin, available), (mid, available - first)]
          and moved["travel_cost"] == first + second and not moved["actions"]
          and moved["action_points"] == route.action_points == available - first - second
          and route.position == end and ctx.explore_axis(ctx.load_character_state("one"), "route") == moved)

    for dest in (None, {"address": "Other"}, {"kind": "world", "address": "Other"}):
        trial = replace(route, action_points=first)
        cat.character_repo.save(trial)
        baseline = asdict(trial)
        disk = asdict(cat.character_repo.load("one"))
        with patch.object(ctx._arbiter, "arbitrate", return_value=stuck):
            result = ctx.explore_axis(trial, "rollback", consume_points=False,
                                      resolve_stuck=Mock(side_effect=[{"address": mid}, dest]))
        check("改址后取消、跨维度方式错误或余款不足均不提交",
              result is None and asdict(trial) == baseline
              and asdict(cat.character_repo.load("one")) == disk)

    cat.character_repo.save(route)
    switch = {"kind": "world", "address": "Other"}
    quoted = estimate_cost(route.personality, travel_quote(route, switch))
    with patch.object(ctx._arbiter, "arbitrate", side_effect=[stuck, empty]):
        switched = ctx.explore_axis(route, "switch", consume_points=False,
                                    resolve_stuck=lambda *_: switch)
    check("免费探索仍单独结算切换维度", switched["travel_cost"] == quoted > 0
          and route.position == switch["address"] and not switched["exploration_cost"])

    # 用相同现场分别核对唯一归属、歧义、对比部位不可用和普通接触。
    from services.exploration.axis_explore import ExplorationBudget
    from core.axis_scene import explore as journey, observe_level, negotiate, build_zone, relations
    from core.axis_action import Mind
    from copy import deepcopy
    import json

    site = origin + "-B-C"
    landmark = Landmark("东塔", 3., "vertical", "unique", address=site)
    other = replace(landmark, name="西塔")
    scene_core = dict(ctx._snapshot_core(loaded), position=site, axis_scene={})
    runtime = AxisRuntime.from_snapshot(loaded)

    def damage_sample(objects, roll):
        rulings = [SlotRuling(cand={"landmark": lm}, addr=site, lanes=[], env_estimate=None)
                   for lm in objects]
        plan = dict(chosen=rulings, position=site, stuck=None)
        with patch.object(ctx._arbiter, "arbitrate", return_value=plan),                 patch("core.axis_scene.reaction_roll", return_value=roll):
            return settle(cat, ctx._addresses, ctx._arbiter, scene_core, runtime,
                          "damage", budget=ExplorationBudget(1, 0))

    unique = damage_sample([landmark], .3)
    ambiguous = damage_sample([landmark, other], .3)
    undamaged = damage_sample([landmark], .9)
    protected = damage_sample([replace(landmark, destructible="no")], .3)
    check("不可损线索不产生当地破坏或具名归属",
          not protected["axis_scene"]["damage"] and not protected["landmark_durability"])
    hit = unique["batch"]["actions"][0]
    check("唯一同址破坏产生对比，歧义只留当地后果",
          bool(unique["landmark_durability"]) and [m["source"] for m in hit["measurements"]] == ["reference", "contact"]
          and not ambiguous["landmark_durability"]
          and len(ambiguous["batch"]["actions"][0]["measurements"]) == 1
          and unique["axis_scene"] == ambiguous["axis_scene"])
    check("响应先改变现场与内部偏移，不额外改变本次观测",
          not undamaged["landmark_durability"] and len(undamaged["batch"]["actions"][0]["measurements"]) == 2
          and unique["batch"]["coordinates"] == undamaged["batch"]["coordinates"]
          and unique["axis_scene"]["offsets"] != undamaged["axis_scene"]["offsets"])
    cat.settings["selected_parts"] = []
    unmeasured = damage_sample([landmark], .3)
    del cat.settings["selected_parts"]
    check("测量不可用不抹掉地标破坏",
          unmeasured["landmark_durability"] == unique["landmark_durability"]
          and not ctx.axis_report(loaded, unmeasured["batch"]).comparisons)
    check("无需测量也能成文，歧义不点名",
          landmark.name in ctx.axis_report(loaded, unmeasured["batch"]).report_text
          and landmark.name not in ctx.axis_report(loaded, ambiguous["batch"]).report_text)
    cat.selected_quip_styles = ["test"]
    cat.merged_landmarks = [Landmark("小塔", 3., "vertical", "common")]
    with patch.object(cat.quip_repo, "load_meta", return_value={"scene_descriptions": {
            "use": ["{name}倚住{landmark}。"], "leave": ["无关动作"]}}):
        common = damage_sample([replace(landmark, name="小塔", frequency="common")], .3)
    cat.selected_quip_styles = []
    cat.merged_landmarks = []
    story = ctx.axis_report(loaded, common["batch"]).report_text
    check("常见地标按动作取句，重看无需风格，只作常规对比且无具名扣损",
          "倚住高约" in story and "塔楼" in story and "小塔" in story and "无关动作" not in story and "当地耐久" not in story
          and not common["landmark_durability"] and len(common["batch"]["actions"][0]["measurements"]) == 1
          and common["axis_scene"] == unique["axis_scene"])
    check("接触独特地标另加一条，保护状态不阻止测量",
          all(len(ctx.axis_report(loaded, result["batch"]).comparisons) == 2
              for result in (unique, protected, undamaged))
          and len(ctx.axis_report(loaded, ambiguous["batch"]).comparisons) == 1)

    from core.logic import ALL_PART_NAMES
    from core.axis_scene import _nearby
    from services.exploration.axis_explore import _reconcile
    from services.exploration.axis_measurements import attach_measurements

    from core.models import BodyPreset
    from services.creation_service import CreationService

    for height in (3., 30., 300., 3000.):
        parts = CreationService.get_body_parts(height, BodyPreset("样本"))
        collected = {}
        for _ in range(len(parts) - 1):
            action = dict(axis=1, action="ordinary")
            attach_measurements([action], [], [], site,
                                dict(height=height, body_parts=parts, size_unlocks=collected), {})
            row, = action["measurements"]
            collected[row["part"]] = "MEASURED"
        check(f"{height:g} 米只有行人也能逐次收齐全部非身高部位",
              set(collected) == set(ALL_PART_NAMES) - {"身高"})

    collector = replace(loaded, giantess_id="collector", position=site, axis_scene={},
                        body_parts=CreationService.get_body_parts(loaded.height, BodyPreset("样本")),
                        axis_event_log=[], action_points=500, size_unlocks={})
    cat.character_repo.save(collector)
    street = SlotRuling(cand={"landmark": Landmark("住宅楼", 12., "vertical", "common")},
                        addr=site, lanes=[], env_estimate=None)
    with patch.object(ctx._arbiter, "arbitrate", return_value=dict(
            chosen=[street], position=site, stuck=None)):
        for index in range(len(ALL_PART_NAMES)):
            batch = ctx.explore_axis(collector, f"collect-{index}")
            collector = ctx.load_character_state("collector")
            story = ctx.axis_report(collector, batch)
            assert len(story.comparisons) == 1 and story.comparisons[0]["part"] in story.report_text
    check("跨轮重载后集齐部位，重复测量不返还",
          set(collector.size_unlocks) == set(ALL_PART_NAMES) - {"身高"} and not batch["refund"])

    zone = dict(number=0, x=0., objects=[dict(key="tower", kind="塔楼", x=2., local=True,
                size=3., dimension="vertical", basis="当地线索", durability=1.)])
    ruling = SlotRuling(cand={"landmark": landmark}, addr=site, lanes=[], env_estimate=None)
    def approach(tick):
        action = dict(axis=1, action="ordinary", zone_number=0,
                      facts=dict(nearby=_nearby(zone, 30., tick)))
        durability, locations = {}, {}
        matches = _reconcile([action], [ruling], site, ctx._addresses, durability, locations)
        attach_measurements([action], matches, [ruling], site, scene_core, {})
        assert not durability and not locations
        return [m["source"] for m in action["measurements"]]
    check("短暂停留和跨址间断不计，持续接近可额外对比且不扣损",
          all(approach(t) == ["reference"] for t in (1, 2, 4, 5))
          and approach(6) == ["reference", "nearby"])

    clue = dict(kind="货箱", size=1., dimension="vertical", local=True)
    drive = Mind(2., 6., .95, .1, .1, 1.)

    tiny = dict(clue, size=.001)
    small_scene, small_actions, _, _ = journey(
        {}, "place", [tiny], drive, .2, [2.] * 3, 30., 2, True, "seed")
    check("微小物件只作背景，不消耗行动或产生接触证据",
          not small_actions and not small_scene["damage"] and not any(small_scene["previous"]))
    mixed = [dict(tiny, size=tiny["size"] * i) for i in range(1, 20)] + [clue]
    _, actions, _, _ = journey({}, "place", mixed, drive, .2, [2.] * 3, 30., 1, True, "seed")
    check("微小线索不能挤掉可操作对象", actions and actions[0]["facts"]["size"] == clue["size"])

    saved_zone = build_zone("place", 0, 42, [tiny])
    saved_zone["retry"] = saved_zone["objects"][0]["key"]
    saved = dict(zones={"place": saved_zone})
    restored_scene, replay, _, _ = journey(saved, "place", [tiny], drive, 0., [2.] * 3, 30., 1, True, "seed")
    check("重载后过小的待重试物件不再占用行动",
          not replay and restored_scene["zones"]["place"]["retry"] is None)

    def step(saved, budget, coords, depth=.2):
        return journey(saved, "place", [clue], drive, depth, coords, 30., budget, True, "seed")

    with patch("core.axis_scene.reaction_roll", return_value=.3):
        midway, first_half, _, _ = step({}, 1, [2.] * 3)
        resumed, second_half, _, _ = step(json.loads(json.dumps(midway)), 1, first_half[-1]["coordinates"])
        full, complete, _, _ = step({}, 2, [2.] * 3)
        reverse, _, _, _ = step({}, 1, [2.] * 3, -.2)
    check("预算暂停保留已取用对象、角度、损坏和带符号偏移",
          resumed == full and second_half[0]["key"] == first_half[0]["key"]
          and second_half[0]["durability_before"] == first_half[0]["durability_after"]
          and second_half[0]["facts"]["occupied"] and second_half[0]["interrupted"]
          and midway["offsets"][0] > reverse["offsets"][0]
          and complete[0]["level"] < complete[1]["level"])
    check("单侧限制不产生虚假的回落或提高",
          observe_level([4.] * 3, 0, 3, [1, 2, 3], 30.) == [4.] * 3
          and observe_level([1.] * 3, 1, 2, [2], 30.) == [1.] * 3)

    zone = build_zone("test", 0, 42, [dict(clue, kind="街区")])
    person, observer = zone["agents"]
    person["x"], observer["x"] = 15., 5.
    zone["objects"] = [dict(x=10., size=20., dimension="vertical", key="wall",
                            durability=1., done=True)]
    view, _ = relations(zone, 30.)
    check("通行者可被遮挡，旁观者不阻路",
          view["crossing"] == [person["key"]] and view["visible"] == [observer["key"]])
    negotiate(person, 3, .65)
    remaining = deepcopy(person)
    negotiate(person, 4, .65)
    check("放弃抵抗保留未决诉求，最后处置后交涉结束",
          remaining["request"] and remaining["surrendered"] and not person["request"])


    # 制造一次同组先受阻、再破坏的成功请求，完整经过扣款、解锁和重载。
    sample = replace(loaded, giantess_id="sample", position=site, axis_scene={},
                     axis_event_log=[], action_points=80, size_unlocks={})
    cat.character_repo.save(sample)
    ruling = SlotRuling(cand={"landmark": landmark}, addr=site, lanes=[], env_estimate=None)
    with patch.object(ctx._arbiter, "arbitrate", return_value=dict(
            chosen=[ruling], position=site, stuck=None)),             patch("core.axis_scene.reaction_roll", side_effect=[0., .3]):
        paid = ctx.explore_axis(sample, "paid-damage")
    resumed = ctx.load_character_state("sample")
    paid_report = ctx.axis_report(resumed, paid)
    check("先受阻再破坏两项测量各返还一次，跨次重看不重扣",
          paid["actions"][0]["measurements"][0]["source"] == "reference"
          and paid["actions"][1]["measurements"][0]["source"] == "contact"
          and paid["refund"] == 6 and len(paid_report.comparisons) == 2
          and set(resumed.size_unlocks) == set(sample.body_parts) - {"身高"}
          and all(m["part"] in paid_report.report_text for m in paid_report.comparisons)
          and "└─" not in paid_report.report_text and "📏" not in paid_report.report_text
          and len(paid_report.document.groups) == 1 and resumed.axis_scene == sample.axis_scene
          and resumed.landmark_durability == sample.landmark_durability
          and ctx.explore_axis(resumed, "paid-damage") == paid
          and resumed.action_points == paid["action_points_after"])

    from core.axis_scene import encounter

    def expression(previous, unlocked, tendency, cover):
        area = build_zone("test", 0, 42, [dict(clue, kind="街区")])
        viewer = area["agents"][1]
        viewer["x"] = -1.
        area["agents"] = [viewer]
        area["objects"] = [dict(x=2., size=20., dimension="vertical", key="wall",
                                durability=1., done=True)] if cover else []
        view, ahead = relations(area, 3.)
        return encounter(area, view, ahead, [0., tendency, 0.], [0, previous, 0],
                         unlocked, 3., drive, 1)

    hidden = expression(2, False, 0., True)
    locked = expression(2, False, 1., False)
    expressive = expression(2, True, 1., False)
    full = expression(expressive[3], True, 1., False)
    check("遮挡可隐身，锁定不可越级，无处遮挡也能逐次主动展露",
          hidden[4] == "conceal" and locked[4] == "ordinary"
          and expressive[4] == "expressive" and full[4] == "full")

    street_clues = [dict(clue, kind="街区"), dict(clue, kind="桥梁", size=30000., local=False)]

    def district(h, restraint, care, saved=None, limit=1):
        actor = Mind(h / 10, h * .4, .9, restraint, care, 1.)
        return journey(saved or {}, "test", street_clues, actor, 0., [2.] * 3, h, limit, False, "city")

    nearby_state = dict(zones={"test": build_zone("test", 0, 42, street_clues)})
    _, area_actions, _, _ = district(2000., .6, .9, nearby_state, 15)
    check("长到千米后退出旧街道，连续街区只遇到可操作地物与远处视线",
          any(a["axis"] == 0 and a["facts"]["dimension"] == "horizontal" for a in area_actions)
          and all(a["facts"]["regional"] and a["axis"] != 2 and a["options"]
                  and not a["facts"]["people"] for a in area_actions))
    check("千米档低示人按天气收敛，不再寻找街边遮挡",
          all(a["action"] == ("wait_cloud" if a["facts"]["weather"] == "晴" else "reserved")
              for a in area_actions if a["axis"] == 1))
    for care, action in ((.9, "screen"), (.1, "disable_outlook")):
        state, rows, _, _ = district(20000., .8, care)
        restored = json.loads(json.dumps(state))
        _, later, _, _ = district(20000., .8, care, restored)
        check("高空主动遮挡或破坏观测设施后，重载不会再次触发同一视线",
              rows[0]["action"] == action and later[0]["axis"] == 0
              and not later[0]["facts"]["visible"]
              and (rows[0]["key"] in state["damage"]) == (action == "disable_outlook"))

    # 同一体型、性格和尺寸，只有物件的现场意义不同。
    attentive = Mind(3., 12., .6, .8, .9, .3)
    site_zone = build_zone("test", 0, 42, [clue] * 5)
    for obj, kind in zip(site_zone["objects"], ("路边花坛", "消防栓", "路旁货箱", "消防栓", "货箱")):
        obj["kind"] = kind

    def visit(saved, count, coords):
        return journey(saved, "test", [clue], attentive, 0., coords, 30., count, True, "features")

    start = dict(zones={"test": site_zone})
    end_scene, actions, _, _ = visit(start, 5, [2.] * 3)
    paused, first, _, _ = visit(start, 1, [2.] * 3)
    again, tail, _, _ = visit(json.loads(json.dumps(paused)), 4, first[-1]["coordinates"])
    check("同尺寸的景致、民生设施和常见物引出不同反应",
          [a["facts"]["response"] for a in actions[:3]] == ["惜景", "避让", "略过"]
          and actions[0]["action"] == "touch" and actions[1]["action"] == "leave")
    check("换姿后保持姿势，恢复站立后冷却约束施力，跨请求保持一致",
          paused["posture"] == "bent" and actions[1]["facts"]["posture"] == "bent"
          and actions[3]["facts"]["posture_before"] == "bent"
          and tail[-1]["facts"]["contact_side"] == "foot"
          and again == end_scene and [a["facts"] for a in tail] == [a["facts"] for a in actions[1:]])
    from services.exploration.axis_measurements import _select
    ref = Landmark("长堤", 500., "horizontal", "common")
    sizes = {"脚长": 500., "手掌长度": 2.}
    choice = _select(sizes, [(actions[0], ref, 0)], set(), set(), "contact")[2]
    check("实际手部接触优先于等长足部，换算不会生成姿势",
          choice["part"] == "手掌长度" and "posture" not in choice)

    from services.exploration.axis_narrative import (
        _release_probability, describe, snapshot_narrative, translate_landmark,
    )
    pools = [Landmark("消防栓", .8, "vertical", "common"),
             Landmark("六层砖混住宅", 18., "vertical", "common"),
             Landmark("山区峡谷", 1000., "vertical", "common")]
    sample = dict(key="k", axis=0, action="leave", reason="choice", label="沿街楼房", tick=0, level=1,
                  facts=dict(size=18.5, dimension="vertical", feature="日常", local=True),
                  coordinates=(2., 2., 2.), durability_before=1., durability_after=1.)
    check("沙盒对象按尺寸与属性就近转译为常见地标",
          translate_landmark(sample, pools, set(), "", False)["name"] == "六层砖混住宅")
    alien = dict(sample, label="塔楼", facts=dict(size=600., dimension="vertical",
                                                  feature="日常", local=True))
    check("常见地标只是假设性参照，不硬凑沙盒名也不要求同址类别",
          translate_landmark(alien, pools, set(), "", False)["name"] == "山区峡谷")
    style_cat = _StubCatalog({"blocked_words": []}, {})
    style_cat.merged_landmarks = pools
    style_cat.quip_repo = _StubQuipRepo()
    cond = dict(sample, tick=1, facts=dict(sample["facts"], posture="bent"))
    plain = dict(sample, tick=2, facts=dict(sample["facts"], posture="standing"))
    style_cat.quips = {"small": {(2, 2): [
        {"summary": "观察", "text": "她[b:4:俯身细看]{landmark}。", "style": "test", "step": .5,
         "axis_applicable": (2, None, 2)},
        {"summary": "观察", "text": "她[b:1:站着打量]{landmark}。", "style": "test", "step": .9,
         "axis_applicable": (2, None, 2)},
        {"summary": "观察", "text": "远处才有{landmark}。", "style": "test", "step": .5,
         "axis_applicable": (4, 4, 4)},
    ]}}
    with patch.object(style_cat.quip_repo, "load_meta", return_value={"scene_csv": {"观察": ["leave"]}, "scene_descriptions": {
            "leave": ["经过{landmark}时，{name}只是看了看。"]}}):
        with patch("services.exploration.axis_narrative.Random") as rng_cls:
            rng_cls.return_value.random.side_effect = [0., 0.]
            rng_cls.return_value.choices.side_effect = (
                lambda seq, weights=None, k=1: [seq[0]])
            snapshot_narrative([cond], [], "", style_cat, ["test"], "阿恒", "cond",
                               size_cat="small")
            snapshot_narrative([plain], [], "", style_cat, ["test"], "阿恒", "plain", size_cat="small")
    check("按 CSV 现成坐标与姿势选句生成独立描述行",
          "俯身细看" in cond["csv_description"] and "俯身细看" not in describe(cond)
          and "站着打量" in plain["csv_description"] and "站着打量" not in describe(plain)
          and "只是看了看" in describe(cond) and "远处才有" not in describe(cond)
          and "沿街楼房" in describe(cond) and "六层砖混住宅" not in describe(cond))
    check("累积步进越多释放概率越高",
          _release_probability(0.) == 0. and _release_probability(1.) < _release_probability(2.)
          < _release_probability(3.) < 1.)
    steps = [dict(sample, tick=3 + i, facts=dict(sample["facts"], posture="standing"))
             for i in range(4)]
    with patch.object(style_cat.quip_repo, "load_meta", return_value={"scene_csv": {"观察": ["leave"]}, "scene_descriptions": {
            "leave": ["{name}只是看了看。"]}}):
        with patch("services.exploration.axis_narrative.Random") as rng_cls:
            rng_cls.return_value.random.side_effect = [.8, .5, .7, .1]
            rng_cls.return_value.choices.side_effect = (
                lambda seq, weights=None, k=1: [seq[0]])
            snapshot_narrative(steps, [], "", style_cat, ["test"], "阿恒", "credit",
                               size_cat="small")
    check("步进累积后释放，每份至多一段旁注",
          "csv_description" not in steps[0] and "csv_description" in steps[1]
          and "csv_description" not in steps[2] and "csv_description" not in steps[3])
    from services.exploration.report_text import _scene_group
    grouped = _scene_group([(sample, dict(
        display_text="阿恒停下来，问行人想从哪边过去。双方商量妥了。",
        comparison_text="她的臂长约 12.00 米，是广州塔高度的 1/50。",
        description_text="阿恒的轮廓在夕阳下维持着少女特有的柔和。",
        narrative=True))])
    check("日志行、地标对比行与描述行各自独立成行",
          [(line.kind, line.text) for line in grouped.lines[:-1]]
          == [("body", "阿恒停下来，问行人想从哪边过去。双方商量妥了。"),
              ("compare", "她的臂长约 12.00 米，是广州塔高度的 1/50。"),
              ("quip", "阿恒的轮廓在夕阳下维持着少女特有的柔和。")])
    no_measure = dict(cond, measurements=[])
    from services.exploration.axis_explore import present
    no_measure.update(before=cond["coordinates"])
    row = present(dict(height=30.), dict(version=3, height=30., actions=[no_measure],
                  coordinates=cond["coordinates"], position=""))["quip_results"][0]
    row["display_text"] = row["quip_text"]
    check("没有测量的行动也呈现已选旁注",
          [line.kind for line in _scene_group([(no_measure, row)]).lines] == ["body", "quip", "blank"])

    from core.axis_scene import _attention_floor, _noticed
    from types import SimpleNamespace
    tower = dict(kind="办公高楼", size=150., dimension="vertical", basis="环境生成", key="tower")
    low = dict(tower, kind="立体车库", size=18.)
    zone = dict(objects=[low, tower])
    floor = _attention_floor(zone, 500., SimpleNamespace(reach=200.))
    seen = [_noticed(dict(low, key=str(i)), zone, floor) for i in range(200)]
    check("同区高楼更醒目，低楼仍可能被留意，持续接触不丢失",
          _noticed(tower, zone, floor) and 0 < sum(seen) < len(seen) / 2
          and _noticed(dict(low, occupied=True), zone, floor)
          and _noticed(low, dict(zone, retry=low["key"]), floor)
          and not _attention_floor(dict(objects=[low]), 500., SimpleNamespace(reach=200.)))

    from core.axis_scene import build_zone
    from core.axis_action import Mind
    from services.exploration.axis_explore import _environment

    address_env = dict(title="住宅区", activity=1., groups=[
        dict(name="住宅楼", meters=[80, 120], feature="民生")],
        alternative=dict(title="绿地", width_m=100., activity=0., groups=[
            dict(name="空地", meters=[25, 50], dimension="horizontal", surface=True)]))
    bundle = dict(templates={"home": address_env}, environments={site: "home"})
    env_catalog = SimpleNamespace(environments=[bundle])
    check("环境按地址解析，同层冲突不按包顺序裁决",
          _environment(env_catalog, site) == address_env
          and _environment(SimpleNamespace(environments=[
              bundle, dict(bundle, templates={"home": dict(address_env, title="其他")})]), site) is None)

    def street_sample(h, care):
        return build_zone(site, 0, 123, [], height=h, mind=Mind(h * .1, h * .4, .5, .5, care, .5),
                          environment=address_env)
    calm, direct, giant = street_sample(300, 1.), street_sample(300, 0.), street_sample(900, 1.)
    check("同址转向受顾及程度和通行宽度约束，街区建筑不随身高拉伸",
          calm["turned_from"] == direct["section"] and calm["place"] == direct["place"]
          and not direct["turned_from"] and not giant["turned_from"]
          and direct["objects"][0]["size"] == giant["objects"][0]["size"]
          and calm["objects"][0]["surface"] and not calm["agents"])
    from core.axis_scene import explore as walk_section
    def walk(saved, limit):
        return walk_section(saved, site, [], Mind(30., 120., .9, .5, 1., .8), 0.,
                            (2., 2., 2.), 300., limit, False, "trial", environment=address_env)
    first_scene, first_steps, _, _ = walk({}, 1)
    next_scene, next_steps, _, _ = walk(json.loads(json.dumps(first_scene)), 1)
    check("无具名线索仍能探索，转向后重载不会重复同一区段或破坏地表",
          first_steps and next_steps and first_steps[0]["facts"].get("turned_from")
          and first_steps[0]["zone"] != next_steps[0]["zone"]
          and not next_scene["damage"] and not first_steps[0]["options"])

    ref_only = replace(landmark, scene_kind="reference")
    from services.exploration.axis_explore import _local_clues
    from persistence.landmark_repo import row_to_landmark, _to_row
    check("仅换算的资源往返保存后仍不生成现场物件",
          row_to_landmark(_to_row(ref_only)) == ref_only and not _local_clues(
              [SlotRuling(cand={"landmark": ref_only}, addr=site, lanes=[], env_estimate=None)],
              site, ctx._addresses, None))

    from services.exploration.axis_explore import _birth_position

    class _BirthAddresses:
        def address_ex(self, lm):
            return lm.address, ""

    dense_a = "1e5_1e3_1e2@W-A-B-x"
    dense_b = "1e5_1e3_1e2@W-A-B-y"
    sparse = "1e5_1e3_1e2@W-C-D-x"
    birth_lms = [Landmark(n, 100., "vertical", "unique", address=a)
                 for n, a in (("甲", dense_a), ("乙", dense_a),
                              ("丙", dense_b), ("丁", dense_b), ("戊", sparse))]
    picks = {_birth_position(_BirthAddresses(), birth_lms, f"birth-{i}")
             for i in range(16)}
    check("无位置的新角色随机落在地标密集的地址",
          picks == {dense_a, dense_b} and sparse not in picks)


from core.axis_action import Mind, Target, explore, observe

mind = Mind(1., 4., .9, .9, .9, 1.)
target = Target("one", 3., True, 1., True)
with patch("core.axis_action.Random") as rng:
    rng.return_value.random.return_value = 0.
    attempts = explore([target], mind, 5, "blocked")
    check("遇阻只允许一次连续再试", [a.kind for a in attempts] == ["blocked", "blocked"])
    rng.return_value.random.return_value = 1.
    taken = explore([target], mind, 5, "blocked")
    check("反馈改变后续机会", len(taken) == 1 and taken[0].after < target.durability)
check("目标失效后等待", not explore([replace(target, durability=0.)], mind, 2, "wait"))
for fact, axis in (("visible", 1), ("occupied", 2)):
    scenario = replace(target, **{fact: True})
    action, = explore([scenario], mind, 1, "social", unlocked=True)
    before = (2., 2., 2.)
    after = observe(before, action)
    check("显式社会事实只更新对应轴", [i for i in range(3) if before[i] != after[i]] == [axis])
locked, = explore([replace(target, visible=True)], mind, 1, "social")
check("受限行动不提供证据", observe(before, locked) == before)

# 旧轨逐位不变：不传 axis_runtime 时无 axis_runtime 返回、无 axis 字段。
legacy_engine = report_mod.ReportEngine(
    _StubCatalog({"comparison_count": 2}, axis_data),
    _StubAddresses(), arbiter=_StubArbiter(2))
legacy_data = legacy_engine.generate(_core_state(), ["events_axis"])
check("旧轨返回 axis_runtime=None", legacy_data.get("axis_runtime") is None)
check("旧轨槽位无三轴字段",
      all("axis_coordinates" not in r for r in legacy_data["quip_results"]))

# ---------------- 汇总 ----------------
print(f"报告新轨主路径自检：{total - len(failures)}/{total} 通过")
for name in failures:
    print("  FAIL " + name)
if failures:
    sys.exit(1)
print("PASSED")
