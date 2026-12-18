"""三轴标定探针：每角色输出去预热均值、基线处代表事件作用与方向保真双指标。

用法:
    python developer_tools/axis_calibration_dump.py
    python developer_tools/axis_calibration_dump.py --rhc off
    python developer_tools/axis_calibration_dump.py --only 温柔,疏离 --steps 400
    python developer_tools/axis_calibration_dump.py --seeds 20260919,1,2 --warmup 100

每个角色做两件事：
1. 按 ``evolution_dump`` 的同一套模拟跑多随机种子，统计**去预热**后的三轴均值；
2. 在角色基线（未定轴取 2.5）对代表事件池逐条做方向解析，输出 natural /
   exclusive 下的 ``applied_effect``，以及方向保真双指标：
   - 综合偏角 = applied 与 normalized_effect 的夹角（含反馈旋转与螺旋场）；
   - 场偏角 = 同参数关闭螺旋场（blend=0）后 applied 与实际 applied 的夹角
     （只看螺旋场注入的贡献）；
   - 反馈偏角 = 关场 applied 与 normalized_effect 的夹角；
   - 符号保真率 = 非零输入轴上 applied 与 normalized_effect 同号的比例；
   - cos = applied 与 normalized_effect 的余弦均值；
   - ``exclusive`` 单轴事件要求 applied 严格等于输入（符号与幅度），失败计入报告。

产物写入 ``developer_tools/_out/axis_calibration_dump/``（默认）：
``report.md`` 供人读，``metrics.json`` 供后续标定脚本读取。不读写 ``data/``。
"""

import argparse
import json
import math
import os
import statistics as st
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

from core import axis_model as am  # noqa: E402
from developer_tools import evolution_dump as ed  # noqa: E402

_MODES = ("natural", "exclusive")
_AXIS_META_KEYS = ("r_in", "r_out", "sigma", "gamma", "explore_depth")


def _cosine(a, b) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na < 1e-12 or nb < 1e-12:
        return 0.0
    return max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b)) / (na * nb)))


def _angle_deg(a, b) -> float:
    return math.degrees(math.acos(_cosine(a, b)))


def _fmt_vec(values) -> str:
    return "(" + ", ".join(
        "—" if v is None else f"{v:.2f}" for v in values) + ")"


def _fmt_applied(values) -> str:
    return "(" + ", ".join(f"{v:+.2f}" for v in values) + ")"


def _resolve(effect, params, coords, mode):
    allowed = (tuple(abs(a) > 1e-12 for a in effect)
               if mode == am.MODE_EXCLUSIVE else None)
    return am._resolve_direction(
        effect, params, coords, float(am.NEUTRAL_ACTION_POINTS), mode, allowed)


def _event_pool():
    return [(tuple(float(a) for a in eff), label)
            for eff, label in ed.AXIS_EFFECTS
            if any(abs(a) > 1e-12 for a in eff)]


def _role_probe(preset: dict, params: am.AxisParams,
                events, extra_positions=()) -> tuple:
    """在基线处跑代表事件并输出明细；方向指标在基线 + 轨迹抽样点聚合。

    基线处螺旋场按设计淡出为零，只看基线无法反映场注入；因此指标另取
    去预热轨迹上的若干实际坐标点一起统计，明细表仍只列基线。
    """
    center = tuple(
        am.NEUTRAL_COORDINATE if b is None else float(b)
        for b in params.baseline)
    probe_positions = [center] + list(extra_positions)
    no_field_params = (replace(params,
                               rhc=replace(params.rhc, blend=0.0))
                       if params.rhc.enabled else params)

    buckets = {mode: {"ok": 0, "total": 0, "cos": [], "total_angle": [],
                      "field_angle": [], "feedback_angle": []}
               for mode in _MODES}
    detail = []
    single_total = 0
    single_bad = 0
    for effect, label in events:
        item = {"label": label, "effect": list(effect)}
        for mode in _MODES:
            full = _resolve(effect, params, center, mode)
            ref = (_resolve(effect, no_field_params, center, mode)
                   if no_field_params is not params else full)
            item[mode] = [round(v, 6) for v in full.applied_effect]
            item[f"{mode}_field_weight"] = round(full.field_weight, 4)
        detail.append(item)

    for position in probe_positions:
        for effect, _label in events:
            for mode in _MODES:
                full = _resolve(effect, params, position, mode)
                ref = (_resolve(effect, no_field_params, position, mode)
                       if no_field_params is not params else full)
                applied = full.applied_effect
                source = full.normalized_effect
                bucket = buckets[mode]
                for i in range(am.AXIS_COUNT):
                    if abs(source[i]) > 1e-12:
                        bucket["total"] += 1
                        if applied[i] * source[i] >= -1e-12:
                            bucket["ok"] += 1
                bucket["cos"].append(_cosine(applied, source))
                bucket["total_angle"].append(_angle_deg(applied, source))
                bucket["field_angle"].append(
                    _angle_deg(applied, ref.applied_effect))
                bucket["feedback_angle"].append(
                    _angle_deg(ref.applied_effect, source))
                if mode == am.MODE_EXCLUSIVE \
                        and sum(1 for a in effect if abs(a) > 1e-12) == 1:
                    single_total += 1
                    if max(abs(applied[i] - effect[i])
                           for i in range(am.AXIS_COUNT)) > 1e-9:
                        single_bad += 1
    single = {"passed": single_total - single_bad, "total": single_total}
    metrics = {"positions": len(probe_positions)}
    for mode in _MODES:
        bucket = buckets[mode]
        metrics[mode] = {
            "sign_fidelity": (bucket["ok"] / bucket["total"]
                              if bucket["total"] else 1.0),
            "cos_mean": (st.mean(bucket["cos"])
                         if bucket["cos"] else 0.0),
            "total_angle_mean": (st.mean(bucket["total_angle"])
                                 if bucket["total_angle"] else 0.0),
            "field_angle_mean": (st.mean(bucket["field_angle"])
                                 if bucket["field_angle"] else 0.0),
            "field_angle_max": (max(bucket["field_angle"])
                                if bucket["field_angle"] else 0.0),
            "feedback_angle_mean": (st.mean(bucket["feedback_angle"])
                                    if bucket["feedback_angle"] else 0.0),
        }
    single = {"passed": single_total - single_bad, "total": single_total}
    return detail, metrics, single


def _simulate_means(preset: dict, steps: int, warmup: int,
                    seeds: list, profile: dict) -> tuple:
    per_seed = []
    for seed in seeds:
        history = ed.simulate_axes(preset, steps, seed, profile)
        per_seed.append(history[warmup:])
    rows = [h for history in per_seed for h in history]
    means = {axis: st.mean(h[axis] for h in rows) for axis in am.AXIS_NAMES}
    # 取首个种子的去预热轨迹等距抽样，作为螺旋场作用下的代表坐标
    tail = per_seed[0] if per_seed else []
    samples = []
    if tail:
        count = min(5, len(tail))
        indexes = sorted({round(k * (len(tail) - 1) / (count - 1))
                          for k in range(count)}) if count > 1 else [0]
        samples = [tuple(tail[i][axis] for axis in am.AXIS_NAMES)
                   for i in indexes]
    return means, samples


def build_results(presets: list, args) -> dict:
    events = _event_pool()
    profile = ed.AP_PROFILES[args.profile]
    seeds = [int(s.strip()) for s in args.seeds.split(",") if s.strip()]
    warmup = min(args.warmup, max(0, args.steps // 2))
    roles = {}
    for preset in presets:
        params, warnings = ed.axis_params_for(preset)
        means, samples = _simulate_means(
            preset, args.steps, warmup, seeds, profile)
        detail, metrics, single = _role_probe(
            preset, params, events, samples)
        row = preset.get("axis_row", {})
        roles[preset["name"]] = {
            "key": preset["key"],
            "baseline": list(params.baseline),
            "probe_center": [
                am.NEUTRAL_COORDINATE if b is None else float(b)
                for b in params.baseline],
            "params": {
                "r_in": params.inbound_feedback_gain,
                "r_out": params.outbound_feedback_gain,
                "sigma": params.personality_strength,
                "gamma": params.action_point_strength,
                "explore_depth": row.get("explore_depth", 0.0),
            },
            "warnings": warnings,
            "probe_samples": [list(p) for p in samples],
            "warmup_means": means,
            "metrics": metrics,
            "exclusive_single_axis": single,
            "baseline_events": detail,
        }
    return {
        "meta": {
            "rhc": args.rhc,
            "steps": args.steps,
            "seeds": seeds,
            "warmup_requested": args.warmup,
            "warmup_used": warmup,
            "profile": args.profile,
            "event_count": len(events),
            "axis_names": list(am.AXIS_NAMES),
        },
        "roles": roles,
    }


def render_report(results: dict) -> str:
    meta = results["meta"]
    roles = results["roles"]
    lines = [
        "# 三轴标定探针报告",
        "",
        f"- RHC 臂：`{meta['rhc']}`；模拟 {meta['steps']} 步，"
        f"种子 {meta['seeds']}，预热 {meta['warmup_used']} 步，"
        f"AP 档 `{meta['profile']}`",
        f"- 探针事件池：{meta['event_count']} 条零均值代表事件；"
        "基线处明细取各角色基线（未定轴取 2.5），"
        "方向指标另叠加去预热轨迹抽样点",
        "- 指标口径：`符号保真` = 非零输入轴上 applied 与 normalized_effect "
        "同号比例；`cos` = 两者余弦均值；`场偏角` = 同参数关闭螺旋场后"
        "与实际 applied 的夹角（只看场）；`反馈偏角` = 关场 applied 与 "
        "normalized_effect 的夹角；`综合偏角` = 实际 applied 与 "
        "normalized_effect 的夹角；方向指标在基线 + 去预热轨迹抽样坐标上聚合"
        "（基线处场按设计淡出为零）",
        "- 去预热均值为 `evolution_dump` 同一套三轴模拟的模拟结果，"
        "不是基线处的静态读数；第 2 节明细表列的是基线处结果",
        "",
        "## 1. 角色摘要",
        "",
        "| 角色 | 基线(c,e,r) | 去预热均值(c,e,r) | 符号保真 nat / excl "
        "| cos nat / excl | 场偏角均/最大(°) | 反馈偏角均值(°) | 综合偏角均值(°) "
        "| exclusive 单轴 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    bad_roles = []
    for name, info in roles.items():
        m = info["metrics"]
        nat, exc = m["natural"], m["exclusive"]
        single = info["exclusive_single_axis"]
        single_text = f"{single['passed']}/{single['total']}"
        if single["passed"] != single["total"]:
            single_text += " 失败"
            bad_roles.append(name)
        means = info["warmup_means"]
        lines.append(
            f"| {name} | {_fmt_vec(info['baseline'])} "
            f"| ({means['contact']:.2f}, {means['exposure']:.2f}, "
            f"{means['regard']:.2f}) "
            f"| {nat['sign_fidelity']:.0%} / {exc['sign_fidelity']:.0%} "
            f"| {nat['cos_mean']:.3f} / {exc['cos_mean']:.3f} "
            f"| {nat['field_angle_mean']:.1f} / {nat['field_angle_max']:.1f} "
            f"| {nat['feedback_angle_mean']:.1f} "
            f"| {nat['total_angle_mean']:.1f} "
            f"| {single_text} |")
    lines += [
        "",
        "> exclusive 单轴一列需全部通过；任一角色出现失败即为回归。",
        "",
        "## 2. 基线处代表事件明细",
        "",
    ]
    for name, info in roles.items():
        depth = info["params"].get("explore_depth", 0.0) or 0.0
        lines += [
            f"### {name}（基线 {_fmt_vec(info['baseline'])}，"
            f"探针位置 {_fmt_vec(info['probe_center'])}，"
            f"explore_depth={depth:+.2f}）",
            "",
            "| 事件 | 输入 | natural applied | exclusive applied |",
            "|---|---|---|---|",
        ]
        for item in info["baseline_events"]:
            lines.append(
                f"| {item['label']} | {_fmt_applied(item['effect'])} "
                f"| {_fmt_applied(item['natural'])} "
                f"| {_fmt_applied(item['exclusive'])} |")
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="三轴标定探针：去预热均值 + 基线代表事件 + 方向保真双指标")
    parser.add_argument("--rhc", choices=tuple(ed.RHC_PRESETS), default="on",
                        help="RHC 臂（默认 on，与现有采纳配置一致）")
    parser.add_argument("--group", choices=("table", "corners", "all"),
                        default="table", help="角色来源（默认性格表）")
    parser.add_argument("--only", default="", help="逗号分隔的角色名/键")
    parser.add_argument("--steps", type=int, default=400)
    parser.add_argument("--seeds", default="20260919,1,2",
                        help="逗号分隔的随机种子（默认 20260919,1,2）")
    parser.add_argument("--warmup", type=int, default=100,
                        help="丢弃前 N 步作为预热（默认 100）")
    parser.add_argument("--profile", choices=tuple(ed.AP_PROFILES),
                        default="ap_moderate")
    parser.add_argument("--out", type=Path,
                        default=Path(__file__).resolve().parent
                        / "_out" / "axis_calibration_dump")
    args = parser.parse_args()

    presets = ed.select_axis_presets(args.group, args.only)
    for preset in presets:
        preset["rhc_arm"] = args.rhc
        preset["rhc"] = ed.RHC_PRESETS[args.rhc]

    results = build_results(presets, args)
    args.out.mkdir(parents=True, exist_ok=True)
    report = args.out / "report.md"
    report.write_text(render_report(results), encoding="utf-8")
    metrics = args.out / "metrics.json"
    metrics.write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    bad = [name for name, info in results["roles"].items()
           if info["exclusive_single_axis"]["passed"]
           != info["exclusive_single_axis"]["total"]]
    print(f"RHC={args.rhc}，角色 {len(results['roles'])} 个；"
          f"exclusive 单轴断言："
          + ("全部通过" if not bad else f"失败 {', '.join(bad)}"))
    print(f"报告: {report}")
    print(f"指标: {metrics}")
    if bad:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
