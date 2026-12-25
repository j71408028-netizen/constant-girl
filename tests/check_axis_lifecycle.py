# -*- coding: utf-8 -*-
"""轴模型生命周期自检（§1.1）：载入附带工作、在线闲置写入权、探索分类与重试、现场恢复。

只跑离线纯服务与临时目录仓库，不建窗口、不联网、不写 data/。
断言因果顺序、字段与状态不变量，不锁定界面文案或具体分布数值。

用法：``python tests/check_axis_lifecycle.py``
"""

import json
import os
import sys
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.models import CharacterSnapshot, EvolutionRecord, Landmark, Personality  # noqa: E402
from persistence.character_repo import CharacterRepo  # noqa: E402
from services.exploration.address_plan import AddressPlanner  # noqa: E402
from services.exploration.arbiter import SelectionArbiter  # noqa: E402
from services.exploration.axis_explore import travel_quote  # noqa: E402
from services.exploration.character import CharacterAssembler  # noqa: E402
from services.exploration.context import ExplorationContext  # noqa: E402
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


def make_personality():
    return Personality(
        "测试性格", init_intrusion=1.0, depth_intrusion=2.0,
        init_destruction=2.0, depth_destruction=2.0,
        sensitivity=-0.5, gravity=0.8, skip_base_prob=3.0,
        tolerance=0.5, baseline_c=4.0, baseline_e=2.0, baseline_r=2.0,
        explore_depth=.5)


def make_state(gid, ap=60, track_coords=(1.2, 1.5, 1.8)):
    p = make_personality()
    state = CharacterSnapshot(
        giantess_id=gid, name="测试角色", original_height=1.6, height=30.,
        body_parts={"臂长": 12., "手掌长度": 3.}, action_points=ap,
        personality=p, position="10000_100_10@W-A")
    state.record_change(step=0., intrusion=2.5, destruction=2.2, casualties=0., source="test")
    if track_coords is not None:
        state.axis_coordinates = list(track_coords)
    return state


def make_ctx(folder, track="axis"):
    settings = {"comparison_count": 2, "axis_track": track,
                "use_preview_image_as_avatar": False}
    landmarks = [Landmark("高塔", 3., "vertical", "unique")]
    cat = SimpleNamespace(
        settings=settings,
        character_repo=CharacterRepo(folder),
        landmark_repo=Mock(),
        quip_repo=Mock(),
        merged_landmarks=landmarks,
        quips={}, detail_pools={},
        selected_styles=[], selected_quip_styles=[],
        state_service=StateService())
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


def effective_cost(svc, state, nominal):
    probe = deepcopy(state)
    svc.consume_action_points(probe, nominal)
    return state.action_points - probe.action_points


# ==================== 1. 加载附带工作与在线闲置 ====================

with TemporaryDirectory() as folder:
    ctx = make_ctx(folder, "axis")
    repo = ctx.character_repo
    svc = ctx.state_service

    # 1a. 旧档载入新轨：只迁移 + 头像补全，不补离线 AP / 演化，新闻参照取载入前时间
    old_saved = (datetime.now() - timedelta(days=8)).isoformat()
    legacy_state = make_state("legacy-one", ap=40, track_coords=None)
    legacy_state.axis_coordinates = None
    repo.save(legacy_state)
    info_path = os.path.join(repo.states_dir, "legacy-one", "info.json")
    with open(info_path, encoding="utf-8") as fh:
        raw = json.load(fh)
    raw["updated_at"] = old_saved
    with open(info_path, "w", encoding="utf-8") as fh:
        json.dump(raw, fh, ensure_ascii=False)

    evo_before = deepcopy(raw["evolution"])
    with patch.object(ctx, "ensure_avatar_for_state", wraps=ctx.ensure_avatar_for_state) as avatar_spy:
        loaded = ctx.load_character_state("legacy-one")
    check("新轨载入补齐头像兜底且不触碰 AP / 旧演化表",
          avatar_spy.called and loaded.action_points == 40
          and [r.source for r in loaded.evolution]
          == [r["source"] for r in evo_before]
          and loaded.axis_coordinates is not None)
    check("新轨载入保留载入前新闻时间参照且不冒充离线文案",
          getattr(loaded, "_news_saved_at", None) == old_saved
          and loaded.updated_at != old_saved
          and getattr(loaded, "_offline_report", None) == "")
    check("新轨二次载入幂等不再落盘刷新时间",
          ctx.load_character_state("legacy-one").updated_at == loaded.updated_at)

    # 主路径已单轨：显式 legacy 设置不再触发旧离线恢复与负向演化
    ctx.settings["axis_track"] = "legacy"
    legacy_loaded = ctx.load_character_state("legacy-one")
    legacy_sources = [r.source for r in legacy_loaded.evolution]
    check("显式 legacy 设置载入也不写旧离线演化",
          "recover_evolution" not in legacy_sources
          and "apply_negative_evolution" not in legacy_sources
          and legacy_loaded.axis_coordinates is not None)

    # 1b. 在线闲置：新轨只回 AP（上限 100），不动旧表 / 偏移 / 现场时刻
    ctx.settings["axis_track"] = "axis"
    idle_state = make_state("idle-axis", ap=30)
    idle_state.axis_scene = {
        "tick": 7, "offsets": [.2, -.1, .05], "previous": [1, 2, 3],
        "zones": {}, "damage": {}}
    repo.save(idle_state)
    before = asdict(idle_state)
    disk_rev_before = repo.load("idle-axis").updated_at
    out_idle = ctx.tick_online_idle(idle_state)
    check("新轨在线闲置恢复 AP 且不改旧表/偏移/坐标/现场 tick",
          out_idle is idle_state and 30 < idle_state.action_points <= 100
          and asdict(idle_state)["evolution"] == before["evolution"]
          and idle_state.axis_scene == before["axis_scene"]
          and tuple(idle_state.axis_coordinates) == tuple(before["axis_coordinates"])
          and repo.load("idle-axis").updated_at != disk_rev_before)

    full_state = make_state("idle-full", ap=100)
    repo.save(full_state)
    ctx.tick_online_idle(full_state)
    check("自然回复上限 100 不被闲置突破", full_state.action_points == 100)

    # 闲置已单轨：显式 legacy 设置也只回点不写 step decay
    ctx.settings["axis_track"] = "legacy"
    legacy_idle = make_state("idle-legacy", ap=30)
    repo.save(legacy_idle)
    ctx.tick_online_idle(legacy_idle)
    check("显式 legacy 设置在线闲置也不写 apply_step_decay",
          legacy_idle.action_points > 30
          and not any(r.source == "apply_step_decay" for r in legacy_idle.evolution))
    ctx.settings["axis_track"] = "axis"

    # 1c. 写入权守卫：副本中、探索中、磁盘已有新修订、保存失败
    guarded = make_state("guarded", ap=20)
    repo.save(guarded)
    ctx.dungeon_active = lambda: True
    disk_before = asdict(repo.load("guarded"))
    check("副本活动期闲置回调直接跳过不写盘",
          ctx.tick_online_idle(guarded) is None
          and asdict(repo.load("guarded")) == disk_before)
    ctx.dungeon_active = lambda: False

    external = repo.load("guarded")
    external.action_points = 66
    repo.save(external)  # 外部写入更新 revision
    disk_after_external = asdict(repo.load("guarded"))
    stale_mem = deepcopy(guarded)
    stale_mem.action_points = 21
    returned = ctx.tick_online_idle(stale_mem)
    check("磁盘修订较新时回调不覆盖新档并把内存对齐到磁盘",
          returned is stale_mem and stale_mem.action_points == 66
          and asdict(repo.load("guarded")) == disk_after_external)

    with patch.object(repo, "save", side_effect=OSError("io")):
        res_save_fail = ctx.tick_online_idle(external)
    check("闲置保存抛 OSError 时不留下内存里未落盘的回点、磁盘也不变",
          res_save_fail is external and external.action_points == 66
          and asdict(repo.load("guarded")) == disk_after_external)

    # 探索进行中（含改址弹窗泵事件）触发闲置回调：不写盘
    inflight_state = make_state("inflight", ap=200)
    repo.save(inflight_state)
    seen_inflight = {}

    def stuck_then_idle(st, *_):
        disk_now = asdict(repo.load("inflight"))
        seen_inflight["tick_ret"] = ctx.tick_online_idle(inflight_state)
        seen_inflight["unchanged"] = asdict(repo.load("inflight")) == disk_now
        return None  # 随后取消本次探索

    with patch.object(ctx._arbiter, "arbitrate", return_value={"stuck": {"reason": "no_reachable"}}):
        out_inf = {}
        ctx.report_from_core_or_character(
            inflight_state, [], [], consume_points=True,
            resolve_stuck=stuck_then_idle, outcome=out_inf)
    check("轴探索进行中触发闲置回调被跳过，随后取消也不扣费",
          seen_inflight.get("tick_ret") is None and seen_inflight.get("unchanged") is True
          and out_inf.get("reason") == "cancelled"
          and inflight_state.action_points == 200)

# ==================== 2. 探索结果分类、去重重试与旧凭据 ====================

with TemporaryDirectory() as folder:
    ctx = make_ctx(folder, "axis")
    repo = ctx.character_repo
    svc = ctx.state_service

    def fresh(gid, ap=200):
        s = make_state(gid, ap=ap)
        repo.save(s)
        return repo.load(gid)

    # 2a. 余额不足（探索阶段 / 移动阶段分开标记）
    poor = fresh("poor", ap=0)
    o_poor = {}
    r_poor = ctx.report_from_core_or_character(poor, [], [], consume_points=True, outcome=o_poor)
    check("探索预算不足分类为 insufficient_ap 且不扣费",
          r_poor is None and o_poor.get("reason") == "insufficient_ap"
          and o_poor["detail"].get("stage") == "exploration"
          and poor.action_points == 0 and repo.load("poor").action_points == 0)

    travel_target = "10000_50000_10@W-A"
    rich_enough = make_state("travel-poor", ap=500)
    exp_cost = effective_cost(svc, rich_enough, 10)
    rich_enough.action_points = exp_cost
    repo.save(rich_enough)
    o_travel = {}
    with patch.object(ctx._arbiter, "arbitrate",
                      side_effect=[{"stuck": {"reason": "no_reachable"}},
                                   {"stuck": None, "chosen": [], "position": travel_target}]):
        r_travel = ctx.report_from_core_or_character(
            rich_enough, [], [], consume_points=True,
            resolve_stuck=lambda *_: {"kind": "address", "address": travel_target},
            outcome=o_travel)
    check("移动段费用不足单独归类且工作副本整组回滚",
          r_travel is None and o_travel.get("reason") == "insufficient_ap"
          and o_travel["detail"].get("stage") == "travel"
          and rich_enough.action_points == exp_cost
          and repo.load("travel-poor").action_points == exp_cost)

    # 2b. 取消、等待、无路可走、副本占用互不混淆
    st = fresh("states", ap=100)
    mem0, disk0 = asdict(st), asdict(repo.load("states"))
    with patch.object(ctx._arbiter, "arbitrate", return_value={"stuck": {"reason": "no_reachable"}}):
        o_cancel = {}
        rc = ctx.report_from_core_or_character(
            st, [], [], consume_points=True, resolve_stuck=lambda *_: None, outcome=o_cancel)
        o_nostuck = {}
        rn = ctx.report_from_core_or_character(
            st, [], [], consume_points=True, resolve_stuck=None, outcome=o_nostuck)
    check("用户取消与未处理卡址区分且都不扣费入档",
          rc is None and rn is None
          and o_cancel.get("reason") == "cancelled"
          and o_nostuck.get("reason") == "no_reachable_address"
          and asdict(st) == mem0 and asdict(repo.load("states")) == disk0)

    cat_landmarks = ctx.catalog.merged_landmarks
    ctx.catalog.merged_landmarks = []
    o_wait = {}
    rw = ctx.report_from_core_or_character(st, [], [], consume_points=True, outcome=o_wait)
    ctx.catalog.merged_landmarks = cat_landmarks
    check("无可目标等待是正常停止（ok / no_target）而非取消或失败",
          rw is not None and o_wait.get("reason") == "ok"
          and o_wait["detail"].get("stop") == "no_target")

    ctx.dungeon_active = lambda: True
    ap_before_d = st.action_points
    o_busy = {}
    rb = ctx.report_from_core_or_character(st, [], [], consume_points=True, outcome=o_busy)
    ctx.dungeon_active = lambda: False
    check("副本占用返回 dungeon_busy 不扣费",
          rb is None and o_busy.get("reason") == "dungeon_busy"
          and st.action_points == ap_before_d)

    # 2c. 档案已变化 / 角色在探索中被删除：不抛笼统异常、不覆盖新档、不复活档案
    ext_state = fresh("external-writer", ap=120)
    real_arbitrate = ctx._arbiter.arbitrate

    def external_write_then_move(snapshot, stuck, _ctx):
        other = repo.load("external-writer")
        other.action_points = 77
        repo.save(other)
        return {"kind": "address", "address": travel_target}

    with patch.object(ctx._arbiter, "arbitrate",
                      side_effect=[{"stuck": {"reason": "no_reachable"}},
                                   {"stuck": None, "chosen": [], "position": travel_target}]):
        o_ext = {}
        r_ext = ctx.report_from_core_or_character(
            ext_state, [], [], consume_points=True,
            resolve_stuck=external_write_then_move, outcome=o_ext)
    check("改址期间外部写入使档案变化时拒绝覆盖并分类 archive_changed",
          r_ext is None and o_ext.get("reason") == "archive_changed"
          and repo.load("external-writer").action_points == 77)

    del_state = fresh("to-be-deleted", ap=120)

    def delete_midway(*_):
        repo.delete("to-be-deleted")
        return {"kind": "address", "address": travel_target}

    with patch.object(ctx._arbiter, "arbitrate",
                      side_effect=[{"stuck": {"reason": "no_reachable"}},
                                   {"stuck": None, "chosen": [], "position": travel_target}]):
        o_del = {}
        r_del = ctx.report_from_core_or_character(
            del_state, [], [], consume_points=True, resolve_stuck=delete_midway, outcome=o_del)
    check("探索中角色被删时不重建档案，分类 archive_changed",
          r_del is None and o_del.get("reason") == "archive_changed"
          and repo.load("to-be-deleted") is None)

    # 2d. 保存前 OSError 无扣款；保存后呈现异常凭 pending request_id 找回且不重复扣费
    retried = fresh("retried", ap=200)
    mem_before_save, disk_before_save = asdict(retried), asdict(repo.load("retried"))
    with patch.object(repo, "save", side_effect=OSError("disk full")):
        o_save = {}
        r_save = ctx.report_from_core_or_character(
            retried, [], [], consume_points=True, outcome=o_save)
    check("保存前 OSError 分类 save_failed 且内存磁盘均无扣款",
          r_save is None and o_save.get("reason") == "save_failed"
          and asdict(retried) == mem_before_save
          and asdict(repo.load("retried")) == disk_before_save)

    o_first = {}
    with patch.object(ctx, "axis_report", side_effect=ValueError("render boom")):
        r_first = ctx.report_from_core_or_character(
            retried, [], [], consume_points=True, outcome=o_first)
    first_req = o_first.get("request_id")
    ap_after_settle = retried.action_points
    check("已落盘后呈现失败分类 presentation_failed 并保留 pending 请求 ID",
          r_first is None and o_first.get("reason") == "presentation_failed"
          and first_req and ctx.pending_request_id("retried") == first_req
          and ap_after_settle < 200
          and repo.load("retried").action_points == ap_after_settle)

    # 重新载入（模拟重启/重开）后再点一次：凭 pending 找回同一批行动，不重复扣费
    ctx_restarted = make_ctx(folder, "axis")
    # 新 ctx 的 pending map 为空；同一 ctx 模拟未重启重试，另测显式 request_id 跨重启重放
    o_retry = {}
    r_retry = ctx.report_from_core_or_character(
        retried, [], [], consume_points=True, outcome=o_retry)
    check("呈现失败后再次点击凭原请求找回同一组行动且余额不变",
          r_retry is not None and o_retry.get("reason") == "ok"
          and o_retry.get("request_id") == first_req
          and o_retry.get("batch") == o_first.get("batch")
          and retried.action_points == ap_after_settle
          and ctx.pending_request_id("retried") is None)

    restored_disk = ctx.load_character_state("retried")
    o_replay = {}
    r_replay = ctx_restarted.report_from_core_or_character(
        restored_disk, [], [], consume_points=True,
        request_id=first_req, outcome=o_replay)
    check("跨实例重开用原 request_id 重放命中去重不改余额",
          r_replay is not None and o_replay.get("batch") == o_first.get("batch")
          and restored_disk.action_points == ap_after_settle)

    o_new = {}
    r_new = ctx.report_from_core_or_character(
        retried, [], [], consume_points=True, outcome=o_new)
    check("pending 清除后下一次生成发起新请求而非无限重播旧报告",
          r_new is not None and o_new.get("request_id") != first_req
          and retried.action_points < ap_after_settle)

    # 2e. 畸形 axis_scene 各形态可结算、可 JSON 序列化且不复活已损物件
    from core.axis_scene import build_zone

    place_key = "10000_100_10"
    clues = [{"kind": "楼房", "size": 10., "dimension": "vertical"}]
    z0 = build_zone(place_key, 0, 987654, clues)
    o_a, o_b = z0["objects"][0], z0["objects"][1]
    # 把现场里的对象耐久改回满值，但 damage 仍记录历史破坏（复生场景）
    z_corrupt = deepcopy(z0)
    for obj in z_corrupt["objects"]:
        obj["durability"] = 1.
        obj["done"] = False
        obj["angles"] = 4
    z_corrupt["pending"] = "不存在的行人键"
    z_corrupt["retry"] = 12345
    damaged_scene = {
        "tick": "坏值", "offsets": [0.2, "坏", float("nan")], "previous": None,
        "zones": {place_key: z_corrupt}, "damage": {o_a["key"]: 0.0, o_b["key"]: 0.5}}
    scene_owner = fresh("scene-owner", ap=200)
    scene_owner.axis_scene = damaged_scene
    o_scene = {}
    r_scene = ctx.report_from_core_or_character(
        scene_owner, [], [], consume_points=True, outcome=o_scene)
    cleaned_zone = scene_owner.axis_scene["zones"].get(place_key, {})
    cleaned_objs = {o["key"]: o for o in cleaned_zone.get("objects", [])}
    json.dumps(scene_owner.axis_scene, allow_nan=False)
    check("畸形 offsets/tick/pending/retry 的现场仍可结算并落盘合法 JSON",
          r_scene is not None and o_scene.get("reason") == "ok"
          and isinstance(scene_owner.axis_scene["tick"], int))
    check("历史 damage 压低现场对象耐久，归零对象标记 done 不复生",
          o_a["key"] not in cleaned_objs or cleaned_objs[o_a["key"]]["durability"] <= 0.
          and (o_a["key"] not in cleaned_objs or cleaned_objs[o_a["key"]]["done"]))
    if o_b["key"] in cleaned_objs:
        check("局部受损对象耐久不超过历史损坏值", cleaned_objs[o_b["key"]]["durability"] <= .5)
    else:
        check("局部受损对象耐久不超过历史损坏值", False, "对象意外丢失")

    # 更多畸形顶层形态直接走 core 结算
    from core.axis_scene import explore as raw_explore
    from core.axis_action import Mind
    mind = Mind(3., 12., .5, .5, .5, .5)
    shapes = [
        {"zones": []}, {"zones": {"p": None}}, {"zones": {"p": {"length": "x", "objects": "bad"}}},
        {"offsets": 5, "previous": "x"}, {"tick": None, "damage": {"k": float("inf")}},
        {"zones": {place_key: dict(z0, agents=[None, {"key": 1}], objects=[None, {}])}},
    ]
    ok_shapes = True
    for idx, bad in enumerate(shapes):
        try:
            st_out, _, _, _ = raw_explore(bad, place_key, clues, mind, 0., (1., 1., 1.), 30., 2, False, f"s{idx}")
            json.dumps(st_out, allow_nan=False)
        except Exception as exc:
            ok_shapes = False
            print("   shape error:", bad, exc)
    check("多种残缺 axis_scene 结构直接结算均不抛异常且无 NaN", ok_shapes)

    # 2f. v1 / v2 凭据混入长日志：旧 ID 重放不改余额，坏锁子字段不影响派生，新请求追加 v3
    mixed = fresh("mixed-log", ap=150)
    lm = Landmark("高塔", 3., "vertical", "unique")
    v1 = {
        "source": "exploration", "version": 1, "request_id": "old-v1", "position": mixed.position,
        "coordinates": [1.1, 1.2, 1.3], "height": mixed.height, "action_points": 90,
        "action_points_before": 100, "action_points_after": 90,
        "exposure_lock": {"attempts": "坏子字段", "roll": None},
        "actions": [{"tick": 0, "key": "k1", "action": "take",
                     "comparison": {"landmark": asdict(lm), "part": "手掌长度", "size": 3., "ratio": 1.},
                     "before": [1., 1., 1.],
                     "coordinates": [1.1, 1.2, 1.3], "durability_before": 1., "durability_after": .5}],
    }
    v2 = dict(v1, version=2, request_id="old-v2", budget={"attempts": 1, "nominal_ap": 5},
              targets=1, remaining=0,
              actions=[dict(v1["actions"][0], reason="contact", axis=0,
                            retry=False, candidates=1, score=.8)])
    filler = [{"source": "exploration", "version": 3, "request_id": f"filler-{i}",
               "exposure_lock": {"unlocked": False}} if i % 2 else {"source": "legacy", "i": i}
              for i in range(60)]
    mixed.axis_event_log = [v1, *filler[:30], v2, *filler[30:]]
    mixed.action_points = 140
    repo.save(mixed)
    mixed_loaded = repo.load("mixed-log")
    ap_mixed = mixed_loaded.action_points
    single_cost = effective_cost(svc, mixed_loaded, 10)
    o_r1, o_r2, o_r3 = {}, {}, {}
    rep1 = ctx.report_from_core_or_character(mixed_loaded, [], [], consume_points=True,
                                             request_id="old-v1", outcome=o_r1)
    after_old = mixed_loaded.action_points
    rep2 = ctx.report_from_core_or_character(mixed_loaded, [], [], consume_points=True,
                                             request_id="old-v2", outcome=o_r2)
    rep3 = ctx.report_from_core_or_character(mixed_loaded, [], [], consume_points=True,
                                             outcome=o_r3)
    versions = [e.get("version") for e in mixed_loaded.axis_event_log if e.get("source") == "exploration"]
    check("长日志中 v1/v2 旧凭据重放正常呈现且不扣费",
          rep1 is not None and rep2 is not None
          and o_r1.get("batch", {}).get("request_id") == "old-v1"
          and o_r2.get("batch", {}).get("request_id") == "old-v2"
          and after_old == ap_mixed)
    check("混排旧凭据后新请求追加 v3 凭据且只扣一次探索费",
          rep3 is not None and o_r3.get("reason") == "ok" and versions[-1] == 3
          and mixed_loaded.action_points == after_old - single_cost + o_r3["batch"]["refund"])

# ==================== 汇总 ====================
print(f"轴模型生命周期自检：{total - len(failures)}/{total} 通过")
for name in failures:
    print("  FAIL " + name)
if failures:
    sys.exit(1)
print("PASSED")
