"""三轴现场沙盒。固定机会回算与自由路线共用生产内核，结果按场景、身高、种子拆分。"""
import json
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "developer_tools/_out/axis_scene_report"

from core import axis_scene as scene
from core.address_model import canonical_key
from core.models import Landmark
from core.logic.sizing import MAX_CATEGORY_HEIGHT
from core.axis_action import Mind
from persistence import PersonalityRepo
from services.axis_runtime import AxisRuntime, initial_axis_fields
from services.exploration.address_index import AddressIndex
from services.exploration.axis_explore import _mind, _identify, estimate_cost, WORLD_SWITCH_AP

BOX = dict(kind="货箱", size=2., dimension="vertical", local=True)
STREET = dict(BOX, kind="街区")
CASES = {
    "空线索": [],
    "单物件": [BOX],
    "无人": [dict(BOX, size=n) for n in range(1, 10)],
    "桥头": [dict(BOX, kind="桥梁", size=3., dimension="horizontal"), dict(BOX, kind="水域")],
    "街区": [STREET],
    "山地": [dict(BOX, kind="坡地")],
    "水岸": [dict(BOX, kind="水域")],
    "遮挡": [STREET, dict(BOX, kind="楼房", size=45.)],
    "旁观": [dict(BOX, visible=True)],
}


def fixed(actions, base, depth, update):
    offsets = [0.] * 3
    changed = Counter()
    for a in actions:
        axis, options = a["axis"], a["options"]
        if len(options) < 2:
            continue
        t = base[axis] + offsets[axis]
        level = (scene.contact_level(t, options, a["facts"].get("response")) if axis == 0
                 else scene.choose_level(axis, t, options))
        changed[axis] += level != a["level"]
        offsets[axis] = update(offsets[axis], depth, a["feedback"])
    return changed


def routes(people):
    update = scene.update_offset
    variants = {"无深度": lambda o, d, f: update(o, 0., f),
                "无回应": lambda o, d, f: update(o, d, 0.)}
    for p in people:
        runtime = AxisRuntime.from_snapshot(SimpleNamespace(personality=p, **initial_axis_fields(p)))
        depth = runtime.params.rhc.alpha_a
        for h in (3, 30, 50, 300, 999, 1000, 3000, 10000, 30000, MAX_CATEGORY_HEIGHT, 3000000):
            mind = _mind(dict(height=h, body_parts={}, personality_obj=p), runtime)
            base = (mind.contact, 1 - mind.restraint, 1 - mind.care)
            for name, clues in CASES.items():
                for seed in (0, 1):
                    for unlocked in (False, True):
                        args = ({}, "site", clues, mind, depth, runtime.state.coordinates,
                                h, 20, unlocked, str(seed))
                        def run():
                            return scene.explore(*args, objects_only=h > MAX_CATEGORY_HEIGHT)

                        state, actions, zones, stop = run()
                        row = dict(person=p.name, height=h, scene=name, seed=seed, unlocked=unlocked,
                                   stop=stop, zones=len(zones), actions=len(actions))
                        for axis in range(3):
                            group = [a for a in actions if a["axis"] == axis]
                            row[f"{axis}/饱和"] = sum(abs(a["offset_after"]) >= .35 for a in group)
                            for tr, count in Counter(a["transition"] for a in group).items():
                                row[f"{axis}/{tr}"] = count
                        row["换姿"] = sum("posture_before" in a["facts"] for a in actions)
                        row["反应"] = Counter(a["facts"]["response"] for a in actions if "response" in a["facts"])
                        row["地物"] = Counter(a["label"] for a in actions if a["axis"] == 0)
                        row["示人方式"] = Counter(a["action"] for a in actions if a["axis"] == 1)
                        row["示人可藏"] = sum(a["axis"] == 1 and 1 in a["options"] for a in actions)
                        row["示人躲藏"] = sum(a["axis"] == 1 and a["level"] == 1 for a in actions)
                        row["断桥后换区"] = sum(bool(a["facts"].get("connection_lost")) and
                                               a["zone"] != b["zone"] for a, b in zip(actions, actions[1:]))
                        row["断桥"] = sum(bool(a["facts"].get("connection_lost")) for a in actions)
                        assert not any(fixed(actions, base, depth, update).values())
                        for label, fn in variants.items():
                            for axis, count in fixed(actions, base, depth, fn).items():
                                row[f"{label}/固定/{axis}"] = count
                            with patch.object(scene, "update_offset", fn):
                                other = run()[1]
                            row[f"{label}/改道"] = signature(actions) != signature(other)
                        for key, value in (("ZONE_LENGTH", 180), ("OBJECT_LIMIT", 9), ("MAX_STRIDE", 40.)):
                            with patch.object(scene, key, value):
                                other = run()[1]
                            row[f"{key}={value}/改道"] = signature(actions) != signature(other)
                        if not actions:
                            again = scene.explore(state, *args[1:], objects_only=h > MAX_CATEGORY_HEIGHT)
                            row["连续等待"] = not again[1]
                        yield row


def signature(actions):
    return [(a["key"], a["action"]) for a in actions]


def attribution():
    site = "1e6_1e5_3e4@!RW-A-B-C"
    alias = site.replace("1e6", "1000000")
    assert canonical_key(site) == canonical_key(alias)
    tower = Landmark("东塔", 3., "vertical", "unique", address=site)
    index = AddressIndex()
    for case, pos, landmarks, damage in (
        ("唯一", site, [tower], {}), ("别名", alias, [tower], {}),
        ("粗址", "!RW", [tower], {}), ("邻址", site[:-1] + "D", [tower], {}),
        ("近尺寸", site, [tower, replace(tower, name="西塔", size=3.1)], {}),
        ("旧损", site, [tower], {tower.name: 0.}), ("无匹配", site, [], {}),
    ):
        rulings = [SimpleNamespace(cand=dict(landmark=lm), addr=lm.address) for lm in landmarks]
        match = _identify("塔楼", dict(size=3., dimension="vertical"), rulings, pos, index, damage, {})
        yield case, match[0] if match else None


def continuity():
    mind = Mind(3., 12., .9, .5, .5, 1.)
    clues = [dict(BOX, visible=True)]
    zone = scene.build_zone("site", 0, 42, clues)
    zone["agents"][0].update(x=5., speed=0.)
    zone["objects"][0]["x"] = 10.
    saved = dict(zones={"site": zone})
    with patch.object(scene, "reaction_roll", return_value=.3):
        before, actions, _, _ = scene.explore(saved, "site", clues, mind, 0., [2.] * 3, 30., 2, True, "a")
        away = scene.explore(before, "away", [BOX], mind, 0., [2.] * 3, 30., 1, True, "b")[0]
        after, back, _, _ = scene.explore(away, "site", clues, mind, 0., [2.] * 3, 30., 1, True, "c")
    assert back[0]["key"] == actions[-1]["key"] and back[0]["durability_before"] == actions[-1]["durability_after"]
    return dict(visible_events=sum(a["axis"] == 1 for a in actions + back),
                damage=after["damage"], returned_to=back[0]["key"])


def main():
    people = PersonalityRepo().load()
    summary = defaultdict(Counter)
    bands = defaultdict(lambda: dict(地物=Counter(), 示人方式=Counter(), 反应=Counter()))
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "routes.jsonl").open("w", encoding="utf8") as stream:
        for row in routes(people):
            print(json.dumps(row, ensure_ascii=False), file=stream)
            for field, counts in bands[str(row["height"]) + "/" + row["scene"]].items():
                counts.update(row[field])
            summary[row["scene"]].update({k: v for k, v in row.items()
                                          if k not in ("height", "seed", "unlocked") and isinstance(v, int)})
    result = dict(bands=bands, scenes=summary, continuity=continuity(), attribution=dict(attribution()),
                  world_cost={p.name: estimate_cost(p, WORLD_SWITCH_AP) for p in people})
    (OUT / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
