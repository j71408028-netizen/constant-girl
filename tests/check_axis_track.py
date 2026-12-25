# -*- coding: utf-8 -*-
"""三轴默认轨道与旧档一次写入自检。

用法：``python tests/check_axis_track.py``
只跑纯决策与内存快照，不建窗口、不联网、不写 data/。

覆盖：默认三轴与非法值回退、显式 legacy 回退、与 RHC 内核开关解耦、旧档按 B1
一次写入、幂等与坏值重映射、旧两轴字段不反写、迁移后事件入口可用。
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import axis_model as am  # noqa: E402
from core.models import CharacterSnapshot, EvolutionRecord, Personality  # noqa: E402
from persistence.settings_repo import SettingsRepo  # noqa: E402
from services.axis_runtime import AxisRuntime  # noqa: E402
from services.axis_sources import SourceEventRequest as R, apply_source_event, settle_source_idle  # noqa: E402
from services.axis_track import (  # noqa: E402
    DEFAULT_TRACK, TRACK_AXIS, TRACK_LEGACY, TRACK_SETTING_KEY,
    is_axis_track, migrate_snapshot_for_axis, resolve_track,
)

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


def legacy_snapshot(gid, name, personality=None, intrusion=0.0,
                    destruction=0.0, **kwargs):
    """旧档坐标来自演化表最后一行（快照上没有直接的 intrusion 字段）。"""
    return CharacterSnapshot(
        giantess_id=gid, name=name, personality=personality,
        evolution=[EvolutionRecord(
            changed_at="2026-12-20T03:00:00", step=0.0,
            intrusion=intrusion, destruction=destruction, casualties=0.0,
            source="test")],
        **kwargs)


# ---------------- 1. 开关默认与回退 ----------------

check("缺省 / 空设置走三轴",
      DEFAULT_TRACK == TRACK_AXIS
      and resolve_track() == TRACK_AXIS
      and resolve_track({}) == TRACK_AXIS
      and is_axis_track())
check("显式旧轨仍可回退",
      resolve_track({TRACK_SETTING_KEY: TRACK_LEGACY}) == TRACK_LEGACY
      and not is_axis_track({TRACK_SETTING_KEY: TRACK_LEGACY}))
check("非法值回退默认三轴",
      all(resolve_track({TRACK_SETTING_KEY: value}) == TRACK_AXIS
          for value in ("", "Axis", "new", None, 1, [])))
check("设置默认值与 RHC 解耦且默认三轴",
      SettingsRepo(tempfile.mkdtemp())._defaults[TRACK_SETTING_KEY]
      == TRACK_AXIS)
check("轨道判定不读 RHC 开关（内核已无 enabled）",
      not hasattr(am.RhcParams(), "enabled")
      and resolve_track({TRACK_SETTING_KEY: TRACK_LEGACY,
                         "rhc_enabled": False}) == TRACK_LEGACY
      and resolve_track({"rhc": {"enabled": True}}) == TRACK_AXIS)


# ---------------- 2. 旧档一次写入 ----------------

_person = Personality(
    name="t", init_intrusion=2.0, depth_intrusion=0.0,
    init_destruction=3.0, depth_destruction=0.0,
    sensitivity=-1.5, gravity=2.0, skip_base_prob=4.0,
    tolerance=1.0, public_restraint=0.7, interpersonal_need=0.3)
_old = legacy_snapshot(
    "legacy", "旧档", _person, 3.0, 4.0, action_points=20,
    depth_intrusion=1.0, depth_destruction=2.0)
_before_intrusion = _old.intrusion
_before_destruction = _old.destruction
_before_depth = (_old.depth_intrusion, _old.depth_destruction)

check("旧档按 B1 映射一次写入三轴字段",
      migrate_snapshot_for_axis(_old)
      and _old.axis_coordinates == (3.0, 3.0, 4.0)
      and _old.axis_params["baseline"] == (2.0, 2.0, 3.0)
      and _old.axis_event_log == [])

check("旧两轴 / 深度 / 行动点一律不反写",
      _old.intrusion == _before_intrusion
      and _old.destruction == _before_destruction
      and (_old.depth_intrusion, _old.depth_destruction) == _before_depth
      and _old.action_points == 20)

_migrated = (_old.axis_coordinates, _old.axis_params)
check("已迁移档案重复调用不再写入",
      not migrate_snapshot_for_axis(_old)
      and _old.axis_coordinates == _migrated[0]
      and _old.axis_params == _migrated[1])

_bad = legacy_snapshot(
    "bad", "坏坐标", _person, 2.0, 2.0, axis_coordinates=(1.0, 2.0))
check("坏坐标按旧档重映射",
      migrate_snapshot_for_axis(_bad)
      and _bad.axis_coordinates == (2.0, 2.0, 2.0))
_bad_str = legacy_snapshot(
    "bad2", "坏值", _person, 2.5, 3.5,
    axis_coordinates=(1.0, "x", 3.0))
check("坐标含非数值也按旧档重映射",
      migrate_snapshot_for_axis(_bad_str)
      and _bad_str.axis_coordinates == (2.5, 2.5, 3.5))

_no_person = legacy_snapshot("np", "无性格", intrusion=2.0, destruction=3.0)
check("无性格旧档也能迁移（参数走默认）",
      migrate_snapshot_for_axis(_no_person)
      and _no_person.axis_coordinates == (2.0, 2.0, 3.0)
      and _no_person.axis_params["baseline"] == (None, None, None))

# ---------------- 3. 迁移后新轨可用，且不回写快照 ----------------

_runtime = AxisRuntime.from_snapshot(_old)
check("迁移后的快照可恢复为事件运行态",
      _runtime is not None
      and _runtime.state.coordinates == (3.0, 3.0, 4.0)
      and _runtime.params.baseline == (2.0, 2.0, 3.0)
      and _runtime.traits.trait_anchor == 4.0
      and _runtime.action_points == 20.0)

_event = apply_source_event(
    _runtime, R("dungeon", "contact.advance"), at="2026-12-20T04:00:00")
check("新轨事件在独立运行态上结算并追加日志",
      _event.coordinates_after != _event.coordinates_before
      and len(_event.runtime.event_log) == 1
      and _event.log_entry["source"] == "dungeon")
check("新轨事件不反写角色卡旧字段或三轴字段",
      _old.intrusion == _before_intrusion
      and _old.destruction == _before_destruction
      and _old.axis_coordinates == (3.0, 3.0, 4.0)
      and _old.axis_event_log == [])

_idle = settle_source_idle(_runtime, 1, action_points=49.0)
check("新轨闲置回落与事件互不影响快照",
      len(_idle.settlement.ticks) == 1
      and _idle.runtime.event_log == ()
      and _old.axis_coordinates == (3.0, 3.0, 4.0))

print(f"\n双轨与旧档迁移自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "、".join(failures))
    sys.exit(1)
