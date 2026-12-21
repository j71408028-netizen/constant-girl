# -*- coding: utf-8 -*-
"""三轴性格表体检：面向取材表性格创作的参数合理性与微观反应报告。

用法:
    python developer_tools/axis_personality_report.py
    python developer_tools/axis_personality_report.py --only 温柔,好奇
    python developer_tools/axis_personality_report.py --strict
    python developer_tools/axis_personality_report.py --json

长时分布固定走内核采纳配置（RHC on），不提供对照臂命令行开关；内核开发期需要
off / abs 对照时，在 Python 里直接引用 ``evolution_dump.RHC_PRESETS``。

三块内容：

- **参数体检**：一行三轴参数的合法域、未定轴与观测下界、基线静态读数
  （历史对照破坏与 AP 中性门控）、重复行，并附取材表角色描述作对照。
- **微观反应**：在角色基线与长时轨迹抽样坐标上，对该角色逐条跑代表事件
  （``evolution_dump.AXIS_EFFECTS`` 的去零事件池），给出基线处 ``natural`` /
  ``exclusive`` 的实际作用向量，以及方向保真、综合偏角、场偏角、反馈偏角与
  ``exclusive`` 单轴一致性（探针口径同 ``axis_calibration_dump.py``）。
- **长时分布结论**：不在本工具另立模拟或指标，直接调用 ``evolution_dump`` 的
  ``axis_long_run_distribution``（默认 400 步、单种子 20260919、AP 档
  ``ap_moderate``，固定 RHC 采纳配置），取去预热三轴均值、有符号偏移、
  占用格/熵、末段贴边率、破坏变化与退化检测。

逐行读写：本工具只读影子表（经 ``axis_personalities.get_row``）；逐行写回接口
``axis_personalities.save_row`` 已预留，本工具不调用、也不暴露写命令行。

参数体检不依赖 matplotlib；模拟部分需要 ``evolution_dump`` 可正常导入，缺依赖
时仍输出参数体检，微观反应与长时分布小节提示未运行。只读不写盘；``--json``
输出机器可读结果；有错误（或 ``--strict`` 下有警告）时退出码为 1。
"""

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):  # pragma: no cover - 老解释器 / 特殊管道
    pass

from core import axis_model as am  # noqa: E402
from developer_tools import axis_personalities as table  # noqa: E402
from persistence.material_tables import DEFAULT_MATERIAL_TABLE  # noqa: E402
from persistence.personality_repo import PersonalityRepo  # noqa: E402

# 合法域与 axis_personalities / axis_model 的夹取域一致。
_GAIN_RANGE = (-3.0, 3.0)
_SIGMA_RANGE = (0.0, 5.0)
_GAMMA_RANGE = (0.0, 1.0)
_DEPTH_RANGE = (-0.5, 0.5)
_DEPTH_RECOMMENDED = (-0.35, 0.35)
_EDGE_WARN_MARGIN = 0.25
_EXTREME_GAIN = 2.5
_GAMMA_WARN = 0.5

# 模拟配置默认值：RHC 固定采纳配置 + evolution_dump 默认步数/种子/AP 档。
# rhc 保留为内部固定值（长时分布经 preset 透传），不再是命令行可调项。
_SIM_DEFAULTS = {
    "rhc": "on",
    "steps": 400,
    "seed": 20260919,
    "profile": "ap_moderate",
}

_AXIS_LABELS = ("接触", "示人", "俯视")
_LEVEL_LABELS = {"error": "错误", "warning": "警告", "info": "提示"}
_LEVEL_ORDER = ("error", "warning", "info")

_SEMANTICS = (
    "基线每轴为 [0, 4.5] 或「未定」(None)：未定轴对内隐藏、不参与闲置回落、对外通配，"
    "出生坐标取 2.5；0.5 是巨大娘视角的观测下界，不是角色活动下界。",
    "sigma 属浅层日常性格「特质锚定」（来自角色卡）：不入三轴 AxisParams，"
    "不参与方向/位移动力学；只决定归性回落速率与既有 AP/适应力读取。",
    "explore_depth 沿三轴对角一起推（正=趋向高坐标、负=趋向低坐标），作为 RHC "
    "螺旋场轴向分量 alpha_a 常驻生效；建议留在 [-0.35, 0.35]，硬域为 [-0.5, 0.5]。",
    "越界参数会被轴模型的参数换算静默夹取；本报告把越界直接列为错误，应在表里写对。",
)

_MICRO_LEGEND = (
    "applied 是该事件在角色参数下的实际作用向量（方向解析后、乘事件步长与贴边余量"
    "之前）；natural / exclusive 为两种事件模式。",
    "微观指标在角色基线（未定轴取 2.5）与长时轨迹去预热等距抽样坐标上聚合；"
    "基线处螺旋场按设计淡出为零，抽样坐标用于观察 RHC 场的作用。",
    "符号保真 = 输入非零轴上 applied 与输入同号的比例；综合偏角 = applied 与输入的"
    "夹角；场偏角 = 关场(blend=0) applied 与实际的夹角（只看 RHC 场注入）；"
    "反馈偏角 = 关场 applied 与输入的夹角（只看 r_in / r_out / AP 反馈）；"
    "exclusive 单轴 = exclusive 下纯单轴事件 applied 严格等于输入的事件数。",
)

_LONG_RUN_LEGEND = (
    "长时分布结论直接调用 evolution_dump.py 的 axis_long_run_distribution（同口径，"
    "不在本工具另算）：默认 400 步、单种子 20260919、AP 档 ap_moderate，"
    "固定 RHC 采纳配置；可 --steps / --seed / --profile 调整。",
    "去预热均值 = 去掉前 1/5 步后的三轴均值；有符号偏移 = 去预热轨迹相对基线的"
    "有符号均值（正=趋向高坐标、负=趋向低坐标）。",
    "占用格/熵 = 接触×俯视 8×8 观测格（0.5 起、0.5 一格）的占用格数与 Shannon 熵；"
    "末段贴边率 = 最后 200 步里接触/俯视贴 [0, 4.5] 边界的比例。",
    "退化检测 = evolution_dump 同口径（NaN/Inf、越界、长期贴边、坐标静止、"
    "派生破坏可复算）。",
)


def _finding(level: str, code: str, message: str) -> dict:
    return {"level": level, "code": code, "message": message}


def _is_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _json_safe(value):
    if isinstance(value, (tuple, list)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _select(only: str) -> list:
    names = list(table.table_names())
    if only:
        wanted = [item.strip() for item in only.split(",") if item.strip()]
        missing = [key for key in wanted if key not in names]
        if missing:
            raise SystemExit(
                f"--only 无法匹配：{', '.join(missing)}\n"
                f"    可选：{', '.join(names)}")
        picked = []
        for key in wanted:
            if key not in picked:
                picked.append(key)
        names = picked
    if not names:
        raise SystemExit("没有可检查的性格行（--only 组合过窄或影子表为空）")
    return names


def _load_descriptions(table_group: str):
    """读取取材表角色描述；表组不可用时返回 None（不影响参数体检）。"""
    if not table_group:
        return None
    try:
        items = PersonalityRepo(group=table_group).load()
    except Exception:
        return None
    return {item.name: item.description or "" for item in items}


def _check_baseline(raw, findings: list):
    """校验基线，返回 (可做静态读数的基线, 是否合法)。"""
    if not isinstance(raw, (tuple, list)) or len(raw) != am.AXIS_COUNT:
        findings.append(_finding(
            "error", "baseline_shape",
            f"baseline 须为 {am.AXIS_COUNT} 元，得到 {raw!r}"))
        return None, False
    baseline = []
    valid = True
    undetermined = []
    for index, value in enumerate(raw):
        label = _AXIS_LABELS[index]
        if value is None:
            baseline.append(None)
            undetermined.append(label)
            continue
        if not _is_number(value):
            findings.append(_finding(
                "error", "baseline_type",
                f"baseline.{label} 须为数值或 None，得到 {value!r}"))
            baseline.append(None)
            valid = False
            continue
        number = float(value)
        baseline.append(number)
        if not (am.MIN_COORDINATE <= number <= am.MAX_COORDINATE):
            findings.append(_finding(
                "error", "baseline_range",
                f"baseline.{label}={number:g} 超出 "
                f"[{am.MIN_COORDINATE:g}, {am.MAX_COORDINATE:g}]，会被夹取"))
            valid = False
            continue
        if 0.0 < number < am.OBSERVATION_MIN_COORDINATE:
            findings.append(_finding(
                "warning", "baseline_below_observation",
                f"baseline.{label}={number:g} 低于观测下界 "
                f"{am.OBSERVATION_MIN_COORDINATE:g}（活动下界 0 合法，但巨大娘视角的"
                "分档与破坏显示从 0.5 起算）"))
        if (number < am.MIN_COORDINATE + _EDGE_WARN_MARGIN
                or number > am.MAX_COORDINATE - _EDGE_WARN_MARGIN):
            findings.append(_finding(
                "warning", "baseline_near_edge",
                f"baseline.{label}={number:g} 贴近边界（距 0 / 4.5 不足 "
                f"{_EDGE_WARN_MARGIN:g}），位移余量与回落空间小"))
    if undetermined:
        findings.append(_finding(
            "info", "baseline_undetermined",
            f"未定轴：{'/'.join(undetermined)}（对内隐藏、不参与闲置回落、对外通配，"
            "出生取 2.5）"))
    return baseline, valid


def _check_row(name: str, row: dict, descriptions) -> dict:
    findings = []
    if not isinstance(row, dict):
        findings.append(_finding("error", "row_type", "性格行须为 dict"))
        row = {}

    baseline, baseline_ok = _check_baseline(row.get("baseline"), findings)

    numbers = {}
    for field, (lo, hi), label in (
            ("r_in", _GAIN_RANGE, "入射反馈增益"),
            ("r_out", _GAIN_RANGE, "出射反馈增益"),
            ("sigma", _SIGMA_RANGE, "个性强度"),
            ("gamma", _GAMMA_RANGE, "行动点第三驱动强度")):
        value = row.get(field)
        if value is None:
            findings.append(_finding("error", "missing_field", f"缺少字段 {field}"))
            continue
        if not _is_number(value):
            findings.append(_finding(
                "error", "field_type", f"{field} 须为数值，得到 {value!r}"))
            continue
        number = float(value)
        numbers[field] = number
        if not (lo <= number <= hi):
            findings.append(_finding(
                "error", "field_range",
                f"{field}={number:g} 超出 {label}合法域 [{lo:g}, {hi:g}]，会被夹取"))
        elif field in ("r_in", "r_out") and abs(number) >= _EXTREME_GAIN:
            findings.append(_finding(
                "warning", "extreme_gain",
                f"{field}={number:g} 接近合法域边界（|r|≥{_EXTREME_GAIN:g}），"
                "事件方向会被强反馈改写，确认是否为有意设定"))
        elif field == "gamma" and number > _GAMMA_WARN:
            findings.append(_finding(
                "warning", "strong_action_point_drive",
                f"gamma={number:g} 偏强（>{_GAMMA_WARN:g}），行动点偏离 50 会明显改变方向"))

    depth = 0.0
    depth_ok = False
    raw_depth = row.get("explore_depth", 0.0)
    if not _is_number(raw_depth):
        findings.append(_finding(
            "error", "depth_type", f"explore_depth 须为数值，得到 {raw_depth!r}"))
    else:
        depth = float(raw_depth)
        depth_ok = True
        if not (_DEPTH_RANGE[0] <= depth <= _DEPTH_RANGE[1]):
            findings.append(_finding(
                "error", "depth_range",
                f"explore_depth={depth:g} 超出硬域 "
                f"[{_DEPTH_RANGE[0]:g}, {_DEPTH_RANGE[1]:g}]，会被夹取"))
        elif abs(depth) > _DEPTH_RECOMMENDED[1]:
            findings.append(_finding(
                "warning", "depth_recommended",
                f"explore_depth={depth:g} 超出建议区间 "
                f"[{_DEPTH_RECOMMENDED[0]:g}, {_DEPTH_RECOMMENDED[1]:g}]，"
                "对角整团位移会明显放大"))

    description = None
    if descriptions is not None:
        description = descriptions.get(name)
        if description is None:
            findings.append(_finding(
                "warning", "missing_description",
                "取材表中未找到同名角色，无法提供角色介绍对照"))

    static = None
    r_out = numbers.get("r_out")
    if baseline_ok and r_out is not None and _GAIN_RANGE[0] <= r_out <= _GAIN_RANGE[1]:
        center = tuple(
            am.NEUTRAL_COORDINATE if value is None else float(value)
            for value in baseline)
        # 门控已由 AP 接管：报告基线处显示 AP=50 中性权重；历史派生破坏 d
        # 仅作复标对照，按旧公式本地复算（内核已不再提供该函数）。
        base_d = (1.0 + (center[0] - 1.0) * (0.55 + 0.20 * (center[2] - 1.0))
                  + 0.20 * (center[2] - 1.0))
        amp_d = max(0.55, 1.0 + 0.15 * r_out)
        destruction = max(0.5, min(4.5, 1.0 + (base_d - 1.0) * amp_d))
        inbound_weight, outbound_weight = am.gate_weights(
            am.NEUTRAL_ACTION_POINTS)
        static = {
            "probe_center": list(center),
            "destruction": round(destruction, 6),
            "inbound_weight": round(inbound_weight, 6),
            "outbound_weight": round(outbound_weight, 6),
        }
        if destruction <= am.OBSERVATION_MIN_COORDINATE + 1e-9:
            findings.append(_finding(
                "warning", "baseline_destruction_floor",
                f"基线处历史对照破坏已触观测下界 {am.OBSERVATION_MIN_COORDINATE:g}"))
        elif destruction >= am.MAX_COORDINATE - 1e-9:
            findings.append(_finding(
                "warning", "baseline_destruction_cap",
                f"基线处历史对照破坏已达上界 {am.MAX_COORDINATE:g}"))

    dynamics_key = None
    if (baseline_ok and depth_ok
            and all(field in numbers for field in ("r_in", "r_out", "gamma"))):
        dynamics_key = (
            tuple(baseline),
            round(numbers["r_in"], 9),
            round(numbers["r_out"], 9),
            round(numbers["gamma"], 9),
            round(depth, 9),
        )

    note = row.get("note")
    return {
        "name": name,
        "description": description,
        "note": note if isinstance(note, str) else str(note) if note is not None else "",
        "params": {
            "baseline": _json_safe(row.get("baseline")),
            "r_in": _json_safe(row.get("r_in")),
            "r_out": _json_safe(row.get("r_out")),
            "sigma": _json_safe(row.get("sigma")),
            "gamma": _json_safe(row.get("gamma")),
            "explore_depth": _json_safe(raw_depth),
        },
        "baseline": baseline,
        "baseline_ok": baseline_ok,
        "numbers": numbers,
        "depth": depth,
        "static": static,
        "findings": findings,
        "dynamics_key": dynamics_key,
    }


def _mark_duplicates(profiles: list) -> None:
    groups = {}
    for profile in profiles:
        key = profile["dynamics_key"]
        if key is not None:
            groups.setdefault(key, []).append(profile)
    for group in groups.values():
        if len(group) < 2:
            continue
        for profile in group:
            others = "、".join(
                other["name"] for other in group if other is not profile)
            profile["findings"].append(_finding(
                "warning", "duplicate_dynamics",
                f"事件动力学参数与 {others} 完全相同"
                "（sigma 差异属浅层特质锚定，不改变事件动力学）"))


def _load_engine():
    """加载 evolution_dump 与微观探针；缺 matplotlib 等依赖时返回错误文本。"""
    try:
        from developer_tools import evolution_dump as ed
        from developer_tools.axis_calibration_dump import probe_role_reactions
    except (ImportError, SystemExit) as exc:
        return None, None, str(exc) or type(exc).__name__
    return ed, probe_role_reactions, None


def _event_pool(ed) -> list:
    """代表事件池：evolution_dump 的去零占位事件（12 条）。"""
    return [(tuple(float(a) for a in effect), label)
            for effect, label in ed.AXIS_EFFECTS
            if any(abs(a) > 1e-12 for a in effect)]


def _run_role_sim(name: str, row: dict, config: dict, ed, probe_fn) -> tuple:
    """跑一次长时分布取结论，并用其抽样坐标做微观反应探针。"""
    preset = {
        "key": name, "name": name, "note": row.get("note", ""),
        "axis_row": row,
        "rhc": ed.RHC_PRESETS[config["rhc"]],
        "rhc_arm": config["rhc"],
    }
    long_run = ed.axis_long_run_distribution(
        preset, steps=config["steps"], seed=config["seed"],
        profile_key=config["profile"])
    samples = long_run.pop("samples", [])
    params, _warnings = ed.axis_params_for(preset)
    detail, metrics, single = probe_fn(params, _event_pool(ed), samples)
    micro = {
        "metrics": metrics,
        "exclusive_single_axis": single,
        "baseline_events": detail,
        "positions": 1 + len(samples),
        "samples": [list(point) for point in samples],
    }
    return micro, long_run


def build_report(only: str, table_group: str, sim_config=None) -> dict:
    names = _select(only)
    descriptions = _load_descriptions(table_group)
    global_findings = []

    if descriptions is not None:
        shadow_names = set(table.table_names())
        missing_rows = [
            name for name in descriptions if name not in shadow_names]
        if missing_rows:
            global_findings.append(_finding(
                "warning", "missing_axis_row",
                "取材表角色缺少三轴表行：" + "、".join(missing_rows)))

    profiles = []
    rows = {}
    for name in names:
        row = table.get_row(name)
        if row is None:
            profiles.append({
                "name": name, "description": None, "note": "",
                "params": {"baseline": None, "r_in": None, "r_out": None,
                           "sigma": None, "gamma": None, "explore_depth": None},
                "baseline": None, "baseline_ok": False, "numbers": {},
                "depth": 0.0, "static": None, "dynamics_key": None,
                "findings": [_finding(
                    "error", "missing_row", "影子表中没有这一行")],
                "micro": None, "long_run": None,
            })
            continue
        rows[name] = row
        profiles.append(_check_row(name, row, descriptions))

    _mark_duplicates(profiles)

    config = dict(_SIM_DEFAULTS)
    if sim_config:
        config.update({key: value for key, value in sim_config.items()
                       if value is not None})

    ed = probe_fn = None
    sim_error = None
    if config.pop("enabled", True):
        ed, probe_fn, sim_error = _load_engine()
        if ed is not None:
            if config["profile"] not in ed.AP_PROFILES:
                raise SystemExit(
                    f"未知 --profile：{config['profile']}"
                    f"（可选：{', '.join(ed.AP_PROFILES)}）")
            if config["rhc"] not in ed.RHC_PRESETS:
                raise SystemExit(
                    f"内部 RHC 配置无效：{config['rhc']}"
                    f"（可选：{', '.join(ed.RHC_PRESETS)}）")
            if int(config["steps"]) <= 0:
                raise SystemExit("--steps 须为正整数")
    else:
        sim_error = "已关闭模拟"
        config = None

    for profile in profiles:
        name = profile["name"]
        if config is None or config.get("rhc") is None:
            profile["micro"] = profile["long_run"] = None
            continue
        if ed is None:
            profile["micro"] = {"error": sim_error}
            profile["long_run"] = {"error": sim_error}
            continue
        if name not in rows:
            continue
        try:
            micro, long_run = _run_role_sim(
                name, rows[name], config, ed, probe_fn)
        except Exception as exc:  # 单行模拟失败不拖垮整份体检
            message = f"{type(exc).__name__}: {exc}"
            profile["micro"] = {"error": message}
            profile["long_run"] = {"error": message}
            continue
        profile["micro"] = micro
        profile["long_run"] = long_run

    roles = {}
    for profile in profiles:
        roles[profile["name"]] = {
            "description": profile["description"],
            "note": profile["note"],
            "params": profile["params"],
            "baseline_static": profile["static"],
            "findings": profile["findings"],
            "micro": profile.get("micro"),
            "long_run": profile.get("long_run"),
        }

    all_findings = list(global_findings)
    for profile in profiles:
        all_findings.extend(profile["findings"])
    summary = {
        "roles": len(profiles),
        "errors": sum(1 for item in all_findings if item["level"] == "error"),
        "warnings": sum(1 for item in all_findings if item["level"] == "warning"),
        "infos": sum(1 for item in all_findings if item["level"] == "info"),
    }
    return {
        "meta": {
            "only": [item.strip() for item in only.split(",") if item.strip()],
            "table": table_group,
            "descriptions_loaded": descriptions is not None,
            "sim": config if ed is not None else None,
            "sim_error": sim_error if ed is None else None,
        },
        "semantics": list(_SEMANTICS),
        "micro_legend": list(_MICRO_LEGEND),
        "long_run_legend": list(_LONG_RUN_LEGEND),
        "summary": summary,
        "global_findings": global_findings,
        "roles": roles,
        "profiles": profiles,
    }


def _fmt_baseline(profile: dict) -> str:
    baseline = profile["baseline"]
    if baseline is None:
        return "（不合法）"
    return "(" + ", ".join(
        "未定" if value is None else f"{value:.2f}" for value in baseline) + ")"


def _fmt_number(value, suffix: str = "") -> str:
    return "—" if not _is_number(value) else f"{float(value):g}{suffix}"


def _fmt_vec(values) -> str:
    return "(" + ", ".join(
        "—" if value is None else f"{value:.2f}" for value in values) + ")"


def _fmt_applied(values) -> str:
    return "(" + ", ".join(f"{value:+.2f}" for value in values) + ")"


def _reaction_note(effect, natural, exclusive) -> str:
    notes = []
    for mode, applied in (("natural", natural), ("exclusive", exclusive)):
        flipped = [
            _AXIS_LABELS[i] for i in range(am.AXIS_COUNT)
            if abs(effect[i]) > 1e-12 and applied[i] * effect[i] < -1e-9]
        if flipped:
            notes.append(f"{mode} 翻号：{'/'.join(flipped)}")
    if sum(1 for value in effect if abs(value) > 1e-12) == 1:
        if max(abs(exclusive[i] - effect[i])
               for i in range(am.AXIS_COUNT)) > 1e-9:
            notes.append("exclusive 偏离单轴")
    return "；".join(notes) or "—"


def _render_role(profile: dict, meta: dict) -> list:
    lines = [f"### {profile['name']}", ""]
    if profile["description"]:
        lines.append(f"- 介绍：{profile['description']}")
    if profile["note"]:
        lines.append(f"- 备注：{profile['note']}")
    params = profile["params"]
    lines.append(
        "- 参数：baseline=" + _fmt_baseline(profile)
        + f"  r_in={_fmt_number(params['r_in'])}"
        + f"  r_out={_fmt_number(params['r_out'])}"
        + f"  sigma={_fmt_number(params['sigma'])}"
        + f"  gamma={_fmt_number(params['gamma'])}"
        + f"  explore_depth={_fmt_number(params['explore_depth'])}")
    static = profile["static"]
    if static is not None:
        center = static["probe_center"]
        lines.append(
            f"- 基线静态读数（未定轴取 2.5，中心 "
            f"({center[0]:.2f}, {center[1]:.2f}, {center[2]:.2f})）："
            f"派生破坏 d={static['destruction']:.2f}，"
            f"门控 in/out={static['inbound_weight']:.2f}/"
            f"{static['outbound_weight']:.2f}")
    else:
        lines.append("- 基线静态读数：参数不合法，跳过")
    findings = profile["findings"]
    if not findings:
        lines.append("- 发现：无")
    else:
        lines.append("- 发现：")
        ordered = sorted(
            findings, key=lambda item: _LEVEL_ORDER.index(item["level"]))
        for item in ordered:
            lines.append(
                f"  - [{_LEVEL_LABELS[item['level']]}] {item['message']}")

    micro = profile.get("micro")
    lines.append("")
    if micro is None or micro.get("error"):
        reason = "未运行" if micro is None else micro.get("error")
        lines.append(f"- 微观反应：{reason}")
    else:
        metrics = micro["metrics"]
        nat, exc = metrics["natural"], metrics["exclusive"]
        single = micro["exclusive_single_axis"]
        single_text = f"{single['passed']}/{single['total']}"
        if single["passed"] != single["total"]:
            single_text += " ⚠"
        lines.append(
            f"- 微观反应摘要（基线 + 轨迹抽样 {micro['positions'] - 1} 个坐标）："
            f"符号保真 nat/excl={nat['sign_fidelity']:.0%}/{exc['sign_fidelity']:.0%}；"
            f"综合偏角均值={nat['total_angle_mean']:.1f}°；"
            f"场偏角 均/最大={nat['field_angle_mean']:.1f}°/{nat['field_angle_max']:.1f}°；"
            f"反馈偏角均值={nat['feedback_angle_mean']:.1f}°；"
            f"exclusive 单轴 {single_text}")
        lines.extend([
            "",
            "| 事件 | 输入 | natural applied | exclusive applied | 备注 |",
            "|---|---|---|---|---|",
        ])
        for item in micro["baseline_events"]:
            lines.append(
                f"| {item['label']} | {_fmt_applied(item['effect'])} "
                f"| {_fmt_applied(item['natural'])} "
                f"| {_fmt_applied(item['exclusive'])} "
                f"| {_reaction_note(item['effect'], item['natural'], item['exclusive'])} |")

    long_run = profile.get("long_run")
    lines.append("")
    if long_run is None or long_run.get("error"):
        reason = "未运行" if long_run is None else long_run.get("error")
        lines.append(f"- 长时分布（evolution_dump.py 口径）：{reason}")
    else:
        sim = meta.get("sim") or {}
        means = long_run["means"]
        per_axis = long_run["per_axis_offset"]
        dest = long_run["destruction"]
        issues = long_run["issues"]
        lines.append(
            f"- 长时分布（evolution_dump.py 口径，{long_run['steps']} 步、"
            f"种子 {sim.get('seed', '—')}、RHC 采纳配置（{sim.get('rhc', '—')}）、"
            f"AP 档 {sim.get('profile', '—')}）：")
        lines.append(
            f"  - 去预热均值（接触, 示人, 俯视）= "
            f"({means['contact']:.2f}, {means['exposure']:.2f}, {means['regard']:.2f})；"
            f"有符号偏移 = {long_run['signed_offset']:+.3f}"
            f"（接触 {per_axis[0]:+.3f}、示人 {per_axis[1]:+.3f}、"
            f"俯视 {per_axis[2]:+.3f}）")
        lines.append(
            f"  - 探索深度字段 = {long_run['explore_depth']:+.2f}"
            f"（实际 alpha_a = {long_run['alpha_a']:+.2f}）")
        lines.append(
            f"  - 图样：占用格 {long_run['occupancy_cells']}/64，"
            f"熵 {long_run['entropy_bits']:.3f} bit，"
            f"末段贴边率 {long_run['edge_ratio']:.1%}")
        lines.append(
            f"  - 破坏：起 {dest['start']:.2f} → 末 {dest['end']:.2f}"
            f"（Δd 净 {dest['net_delta']:+.2f}，接触 {dest['contact_contrib']:+.2f}，"
            f"俯视 {dest['regard_contrib']:+.2f}，末出射门控 "
            f"{long_run['last']['gate_out']:.2f}）")
        lines.append(
            "  - 退化检测：未检出" if not issues
            else "  - 退化检测：⚠ " + "；".join(issues))
    lines.append("")
    return lines


def render_text(report: dict) -> str:
    meta = report["meta"]
    summary = report["summary"]
    profiles = report["profiles"]
    lines = [
        "# 三轴性格表体检（性格创作口径）",
        "",
        "> 只查参数合理性与角色的微观反应；长时分布结论取自 "
        "developer_tools/evolution_dump.py（同口径）",
        f"> 取材表描述={meta['table'] or '（未读）'}"
        + (f"，仅 {'、'.join(meta['only'])}" if meta["only"] else ""),
    ]
    if meta.get("sim"):
        sim = meta["sim"]
        lines.append(
            f"> 检查配置：RHC 采纳配置（{sim['rhc']}）；长时 {sim['steps']} 步 × "
            f"种子 {sim['seed']}，AP 档 {sim['profile']}")
    elif meta.get("sim_error"):
        lines.append(f"> 模拟部分未运行：{meta['sim_error']}")
    lines += ["", "## 读表口径", ""]
    lines.extend(f"- {item}" for item in report["semantics"])
    lines.append("")

    if report["global_findings"]:
        lines.append("## 表级发现")
        lines.append("")
        for item in report["global_findings"]:
            lines.append(f"- [{_LEVEL_LABELS[item['level']]}] {item['message']}")
        lines.append("")

    lines += [
        "## 角色总览",
        "",
        "| 角色 | 基线(c,e,r) | r_in | r_out | sigma | gamma | explore_depth | "
        "派生破坏 d | 门控 in/out | 发现（错误/警告） |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for profile in profiles:
        params = profile["params"]
        static = profile["static"]
        if static is None:
            destruction = gate = "—"
        else:
            destruction = f"{static['destruction']:.2f}"
            gate = (f"{static['inbound_weight']:.2f}/"
                    f"{static['outbound_weight']:.2f}")
        errors = sum(1 for item in profile["findings"] if item["level"] == "error")
        warnings = sum(1 for item in profile["findings"] if item["level"] == "warning")
        lines.append(
            f"| {profile['name']} | {_fmt_baseline(profile)} "
            f"| {_fmt_number(params['r_in'])} | {_fmt_number(params['r_out'])} "
            f"| {_fmt_number(params['sigma'])} | {_fmt_number(params['gamma'])} "
            f"| {_fmt_number(params['explore_depth'])} | {destruction} | {gate} "
            f"| {errors}/{warnings} |")
    lines.append("")

    lines += ["## 微观反应摘要", ""]
    lines.extend(f"- {item}" for item in report["micro_legend"])
    lines += [
        "",
        "| 角色 | 符号保真 nat/excl | 综合偏角均值(°) | 场偏角 均/最大(°) | "
        "反馈偏角均值(°) | exclusive 单轴 | 位置数 |",
        "|---|---|---:|---|---|---:|---:|",
    ]
    for profile in profiles:
        micro = profile.get("micro")
        if not micro or micro.get("error") or not micro.get("metrics"):
            lines.append(f"| {profile['name']} | — | — | — | — | — | — |")
            continue
        metrics = micro["metrics"]
        nat, exc = metrics["natural"], metrics["exclusive"]
        single = micro["exclusive_single_axis"]
        single_text = f"{single['passed']}/{single['total']}"
        if single["passed"] != single["total"]:
            single_text += " ⚠"
        lines.append(
            f"| {profile['name']} "
            f"| {nat['sign_fidelity']:.0%} / {exc['sign_fidelity']:.0%} "
            f"| {nat['total_angle_mean']:.1f} "
            f"| {nat['field_angle_mean']:.1f} / {nat['field_angle_max']:.1f} "
            f"| {nat['feedback_angle_mean']:.1f} | {single_text} "
            f"| {micro['positions']} |")
    lines.append("")

    lines += ["## 长时分布摘要（evolution_dump.py 口径）", ""]
    lines.extend(f"- {item}" for item in report["long_run_legend"])
    lines += [
        "",
        "| 角色 | 去预热均值(c,e,r) | 有符号偏移 | 接触/示人/俯视偏移 | "
        "占用格 | 熵(bit) | 末段贴边率 | 破坏 末值/Δd净 | 退化 |",
        "|---|---|---:|---|---:|---:|---:|---|---|",
    ]
    for profile in profiles:
        long_run = profile.get("long_run")
        if not long_run or long_run.get("error"):
            lines.append(f"| {profile['name']} | — | — | — | — | — | — | — | — |")
            continue
        means = long_run["means"]
        per_axis = long_run["per_axis_offset"]
        dest = long_run["destruction"]
        issues = long_run["issues"]
        lines.append(
            f"| {profile['name']} "
            f"| ({means['contact']:.2f}, {means['exposure']:.2f}, "
            f"{means['regard']:.2f}) "
            f"| {long_run['signed_offset']:+.3f} "
            f"| {per_axis[0]:+.2f}/{per_axis[1]:+.2f}/{per_axis[2]:+.2f} "
            f"| {long_run['occupancy_cells']} "
            f"| {long_run['entropy_bits']:.2f} "
            f"| {long_run['edge_ratio']:.1%} "
            f"| {dest['end']:.2f}/{dest['net_delta']:+.2f} "
            f"| {'未检出' if not issues else '⚠ ' + str(len(issues)) + ' 项'} |")
    lines.append("")

    lines += ["## 角色明细", ""]
    for profile in profiles:
        lines.extend(_render_role(profile, meta))

    lines.extend([
        "## 汇总",
        "",
        f"- 角色 {summary['roles']} 个：错误 {summary['errors']}，"
        f"警告 {summary['warnings']}，提示 {summary['infos']}",
        "- 有错误（或 --strict 下有警告）时退出码为 1；本工具不判断性格手感，"
        "也不替代长时验证。",
    ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="三轴性格表体检（参数合理性 + 微观反应 + evolution_dump 长时分布结论）")
    parser.add_argument("--only", default="", help="逗号分隔的角色名")
    parser.add_argument("--table", default=DEFAULT_MATERIAL_TABLE,
                        help="读取角色描述的取材表组；传空串跳过描述对照")
    parser.add_argument("--strict", action="store_true",
                        help="有警告也返回退出码 1")
    parser.add_argument("--json", action="store_true",
                        help="输出机器可读 JSON（不打印文本报告）")
    parser.add_argument("--steps", type=int, default=_SIM_DEFAULTS["steps"],
                        help="长时分布模拟步数（默认 %(default)s，口径同 evolution_dump）")
    parser.add_argument("--seed", type=int, default=_SIM_DEFAULTS["seed"],
                        help="长时分布模拟随机种子（默认 %(default)s）")
    parser.add_argument("--profile", default=_SIM_DEFAULTS["profile"],
                        help="行动点消耗习惯档（默认 %(default)s）")
    args = parser.parse_args()

    sim_config = {
        "enabled": True,
        "rhc": _SIM_DEFAULTS["rhc"],
        "steps": args.steps,
        "seed": args.seed,
        "profile": args.profile,
    }
    report = build_report(args.only, args.table, sim_config)
    if args.json:
        payload = {key: value for key, value in report.items()
                   if key != "profiles"}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render_text(report))

    summary = report["summary"]
    if summary["errors"] or (args.strict and summary["warnings"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
