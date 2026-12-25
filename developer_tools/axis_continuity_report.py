"""v3 生产采样。python developer_tools/axis_continuity_report.py --steps 6"""
import argparse
import json
import random
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "developer_tools/_out/axis_continuity_report"


def main(folder):
    import paths
    data = Path(folder) / "data"
    for pack in ("materials", "landmarks", "quips"):
        shutil.copytree(ROOT / "data/packs" / pack, data / "packs" / pack,
                        ignore=shutil.ignore_patterns("*.bak"))
    paths.data_dir = lambda: str(data)
    from persistence import LandmarkRepo, QuipRepo, PresetRepo, PersonalityRepo, CharacterRepo, SettingsRepo
    from services.exploration.context import ExplorationContext
    from services.creation_service import CreationService
    from core.models import CharacterSnapshot
    from services.axis_runtime import initial_axis_fields

    def context(directory):
        settings = SettingsRepo(str(data))
        return ExplorationContext(dict(settings._defaults, axis_track="axis"),
                                  LandmarkRepo(str(data)), QuipRepo(str(data)), PresetRepo(),
                                  PersonalityRepo(), CharacterRepo(str(directory)), settings)

    base = context(data)
    people = {p.name: p for p in base.personality_repo.load()}
    preset = base.preset_repo.load()[0]

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true", help="单独检查空池、无地址、换描述风格和长期返还")
    parser.add_argument("--steps", type=int, default=6)
    parser.add_argument("--people", type=int, default=len(people))
    parser.add_argument("--tag", choices=("baseline", "current"), default="current")
    args = parser.parse_args()
    experiment = (patch("core.axis_scene.minimum_object_size", return_value=0.)
                  if args.tag == "baseline" else nullcontext())
    out = OUT / args.tag
    out.mkdir(parents=True, exist_ok=True)
    counts = defaultdict(Counter)

    def sample(scene, height, p, mode, resume, seed, steps=None):
        directory = Path(tempfile.mkdtemp(dir=folder))
        ctx = context(directory)
        state = CharacterSnapshot("sample", "样本", height=height, personality=p,
                                  body_parts=CreationService.get_body_parts(height, preset),
                                  action_points=50, **initial_axis_fields(p))
        landmarks = ctx.catalog.merged_landmarks
        if scene == "北京":
            state.position = next(lm.address for lm in landmarks if lm.name == "国家大剧院")
        ctx.character_repo.save(state)
        state = ctx.load_character_state("sample")
        rows = []
        for i in range(steps or args.steps):
            if resume and i:
                ctx = context(directory)
                state = ctx.load_character_state("sample")
            if scene in ("空池", "无地址"):
                cat = ctx.catalog
                cat.merged_refs = cat.merged_refs[:int(scene == "无地址")]
                cat.merged_landmarks = [replace(lm, address="") for lm in cat.merged_landmarks[:len(cat.merged_refs)]]
                cat.address_index.rebuild(zip(cat.merged_refs, cat.merged_landmarks))
            if scene == "换风格" and i:
                ctx.selected_quip_styles = []
            random.seed(4100 + seed * 100 + i)
            if mode == "补足":
                state.action_points = 100
                ctx.character_repo.save(state)
            start = state.action_points
            outcome = {}
            req = f"sample-{seed}-{i}"
            batch = ctx.explore_axis(state, req, consume_points=state.report_generated,
                                     outcome=outcome, resolve_stuck=lambda *_: None)
            row = dict(scene=scene, height=height, person=p.name, mode=mode, seed=seed,
                       request=req, outcome=outcome, start=start, end=state.action_points,
                       position=state.position, palm=state.body_parts.get("手掌长度", height * .1))
            if batch:
                assert batch["version"] == 3
                assert start - batch["exploration_cost"] - batch["travel_cost"] + batch["refund"] == state.action_points
                batch.pop("occurred_at", None)
                row["batch"] = batch
            elif outcome["reason"] == "insufficient_ap":
                required = outcome["detail"]["required"]
                minutes = 0
                while state.action_points < min(required, 100):
                    ctx.state_service.recover_action_points(state)
                    minutes += 1
                row["recovery_minutes"] = minutes if state.action_points >= required else None
            rows.append(row)
            if not batch:
                break
        return json.loads(json.dumps(rows, ensure_ascii=False))

    if args.probe:
        with experiment:
            p = next(iter(people.values()))
            probes = {name: sample(name, 300, p, "补足", True, 0, n)
                      for name, n in (("默认", 30), ("换风格", 4), ("空池", 3), ("无地址", 3))}
            def route(rows):
                return [(a["key"], a["action"], a["coordinates"])
                        for row in rows for a in row.get("batch", {}).get("actions", [])]
            assert route(probes["默认"][:4]) == route(probes["换风格"])
            (out / "probe.json").write_text(json.dumps(probes, ensure_ascii=False), encoding="utf8")
        return

    with experiment, (out / "requests.jsonl").open("w", encoding="utf8") as stream:
        for scene in ("默认", "北京"):
            for h in (3, 30, 50, 300, 1000, 3000, 10000, 150000, 3000000):
                for seed in (0, 1):
                    for mode in ("自然", "补足"):
                        c = counts[f"{scene}/{h}/{seed}/{mode}"]
                        for p in list(people.values())[:args.people]:
                            run = sample(scene, h, p, mode, False, seed)
                            assert run == sample(scene, h, p, mode, True, seed), (scene, h, p.name, mode, seed)
                            for row in run:
                                print(json.dumps(row, ensure_ascii=False), file=stream)
                                b = row.get("batch", {})
                                c[b.get("stop", "失败")] += 1
                                for k in ("exploration_cost", "travel_cost", "refund"):
                                    c[k] += b.get(k, 0)
                                c["恢复分钟"] += row.get("recovery_minutes") or 0
                                c["付费等待"] += bool(b.get("paid") and not b["actions"])
                                for a in b.get("actions", []):
                                    axis = a["axis"]
                                    c[f"{axis}/{a['transition']}"] += 1
                                    c[f"{axis}/饱和"] += abs(a["offset_after"]) >= .35
                                    if axis == 0:
                                        c["物件"] += 1
                                        c["小于掌长一成"] += a["facts"]["size"] < row["palm"] / 10
                                    if axis == 1:
                                        c["可遮挡"] += 1 in a["options"]
                                        c["遮挡"] += a["level"] == 1
                print(scene, h, flush=True)
    (out / "summary.json").write_text(json.dumps(counts, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        main(folder)
