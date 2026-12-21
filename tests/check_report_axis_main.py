# -*- coding: utf-8 -*-
"""U1a 报告新轨主路径自检（步骤 1~3）。

覆盖：新轨参数装配（新列优先 / 哨兵 / 缺列回退 / 旧映射不变）、三轴适用状态
距离与通配、资源层三轴列读入、generate 的新轨事件链（坐标推进 / 事件日志 /
旧轨逐位不变 / 未选中不写日志）。不建窗口、不联网、不写 data/。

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
check("新轨产出与槽位数一致的 quip_results", len(results) == 2)
selected = [r for r in results if r.get("event_type")]
check("新轨选中槽位并写入事件日志",
      len(selected) == 2 and len(data["axis_runtime"].event_log) == 2)
check("新轨槽位带事件前后坐标与三轴字段",
      all("axis_coordinates" in r and "axis_coordinates_before" in r
          for r in selected))

# 确定性坐标推进：全 contact.advance 条目，选中必推接触轴。
_det_mat = {
    "small": {(2, 2): [
        {"text": "接触推进", "style": "events_axis", "step": 0.3,
         "type": "contact.advance", "rating": "general",
         "axis_applicable": (2, 2, 2)}]}}
_det_engine = report_mod.ReportEngine(
    _StubCatalog({"comparison_count": 1}, _det_mat),
    _StubAddresses(), arbiter=_StubArbiter(1))
_det = _det_engine.generate(_core_state(), ["events_axis"],
                            axis_runtime=runtime)
_det_sel = [r for r in _det["quip_results"] if r.get("event_type")]
check("新轨确定性事件推进接触轴",
      len(_det_sel) == 1
      and _det_sel[0]["axis_coordinates"][0] > _det_sel[0]["axis_coordinates_before"][0],
      f"types={[r.get('event_type') for r in _det['quip_results']]}")
check("新轨旧二维字段保留为投影 (contact, regard)",
      all(close(r["intrusion"], r["axis_coordinates"][0])
          and close(r["destruction"], r["axis_coordinates"][2])
          for r in results if r.get("event_type")))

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
