"""报告编排、纯文本输出与历史文本兼容读取。"""

import datetime
from itertools import groupby

from core.report_document import ReportDocument, ReportGroup, ReportLine
from core.content_rating import resolve_display_text
from core.logic import format_size
from services.exploration.axis_narrative import subject_name


def resolve_report_display(data: dict, settings: dict) -> dict:
    """派生报告条目的展示文本与 trace，不改动原条目、不消费随机数。

    数值与环境因子 / 伤亡在 ``report.ReportEngine`` 里已按**原选中文本**算完，
    这里只替换给人看的文本；旧档缺 ``rating`` 列按 ``general`` 处理。
    """
    adult_enabled = settings.get("adult_content_display", True)
    results = []
    for res in data.get("quip_results", []) or []:
        decision = resolve_display_text(
            res.get("rating", "general"), adult_enabled,
            res.get("quip_text", ""))
        item = dict(res)
        item["display_text"] = decision.text
        if item.get("description_text"):
            item["description_text"] = resolve_display_text(
                item.get("description_rating", "general"), adult_enabled, item["description_text"]).text
        item["display_trace"] = decision.as_trace()
        results.append(item)
    return {**data, "quip_results": results}


BLANK = ReportLine("blank")
_STOP = {
    "no_target": "本次没有可供探索的目标。",
    "unavailable": "当前没有可执行的做法。",
    "low_interest": "她没有继续关注其余目标。",
    "budget": "本次探索已达到行动上限。",
    "exhausted": "已查看本轮可选目标。",
}
_REASON = {
    "scale": "目标超出操作范围，无法尝试",
    "declined": "尺度允许，未选择接触",
    "visibility": "可见情境下的自由选择",
    "locked": "示人受限",
    "occupied": "在场者已确认",
    "contact": "尺度允许，选择尝试接触",
}


def _header(data, world, show_will):
    name = data["name"]
    original = data["original_height"]
    title = f"{name}    身高："
    if world in ("abs_giant", "rel_giant") and original is not None:
        title += f"[STRIKE]{format_size(original)}[/STRIKE] "
    yield ReportLine("title", title + format_size(data["height"]))
    yield ReportLine("separator", "═" * (16 + len(name)))
    intro = data["intro_visible"].strip()
    if intro:
        yield BLANK
        for line in intro.splitlines():
            if line.strip():
                yield ReportLine("intro", line, "\u200b")
    will = {
        "implemented": f"✨ {name}表示内心渴望得到了回应。",
        "failed": f"💔 {name}似乎觉得还不够...",
        "within": f"✅ 身体规模满足了{name}的预期。",
    }.get(data["will_status"])
    if show_will and will:
        yield BLANK
        yield ReportLine("will", will)
    yield BLANK


def measurement(part, size, comparison):
    return (ReportLine("measure", f"📏 {part} {size}"), ReportLine("compare", comparison))


def _legacy_group(res):
    part = res["part"]
    shown = res.get("display_text", res["quip_text"])
    lines = measurement(part, res["size_str"], res["compare_text"])
    lines += (ReportLine("legacy_quip", shown or "", 'QUIP_LINE:"' if shown else "QUIP_LINE:",
                         '"' if shown else ""),)
    if shown:
        lines += (BLANK,)
    return ReportGroup("comparison", part, lines)


def _scene_group(items):
    first = items[0][0]
    lines = []
    part = ""
    measured = set()
    # v3 的日志行、地标对比行与描述行各自独立；旧凭据仍按原对比行呈现。
    for item, row in items:
        if row.get("narrative", False):
            facts = item["facts"]
            if facts.get("turned_from"):
                lines.append(ReportLine("body", f"她绕开{facts['turned_from']}，转向{facts['section']}。"))
            elif facts.get("section"):
                lines.append(ReportLine("body", f"她来到了{facts['section']}。"))
            if row["display_text"]:
                lines.append(ReportLine("body", row["display_text"]))
            if row.get("comparison_text"):
                lines.append(ReportLine("compare", row["comparison_text"]))
            if row.get("description_text"):
                lines.append(ReportLine("quip", row["description_text"]))
            continue
        lines.append(ReportLine("quip", row["display_text"]))
        for result in row["measurement_rows"]:
            identity = (result["part"], result["compare_text"])
            if identity not in measured:
                part = part or result["part"]
                lines.extend(measurement(result["part"], result["size_str"], result["compare_text"]))
                measured.add(identity)
    lines.append(BLANK)
    kind = "sequence" if len(items) > 1 else first["action"]
    return ReportGroup(kind, part, tuple(lines), tuple(a["tick"] for a, _ in items))


def _scene_evidence(item, axis):
    i = item["axis"]
    facts = item["facts"]
    options = "、".join(map(str, item["options"])) or "无"
    change = {"forced": "受限", "start": "首次选择", "hold": "维持",
              "up": "提高", "down": "回落"}[item["transition"]]
    if facts.get("regional"):
        view = "远处可见" if facts["visible"] else "无远处视线"
    else:
        view = f"视线内 {len(facts['visible'])} 人，通行者 {len(facts['crossing'])} 人"
    return (f"{item['tick'] + 1}. {subject_name(item)} · 区域 {item['zone_number'] + 1}，"
            f"时刻 {item['time']}，{view}。{axis}可选档 {options}，"
            f"{change}（{item['level'] or '无'}），"
            f"{item['before'][i]:.2f} → {item['coordinates'][i]:.2f}")


def _action_group(items, data_height):
    if "label" in items[0][0]:
        return _scene_group(items)
    first, res = items[0]
    last = items[-1][0]
    lm = first["comparison"]["landmark"]
    name = lm["name"]
    kind = first["action"]
    if len(items) > 1:
        kind = "sequence"
        actions = [a["action"] for a, _ in items]
        if actions == ["blocked", "take"]:
            detail = "第一次没能移动它。第二次，她把它抬了起来。"
        elif actions == ["blocked", "blocked"]:
            detail = "她试了两次，都没能挪动它。"
        else:
            detail = "".join(row["display_text"] for _, row in items)
    elif first.get("reason") == "scale":
        kind, detail = "limited", "尺寸超出了她能操作的范围。她没有触碰它就离开了。"
    elif first.get("reason") == "locked":
        kind, detail = "limited", res["display_text"]
    else:
        detail = res["display_text"]
    dimension = "高" if lm["dimension"] == "vertical" else (
        "宽" if lm.get("horizontal_type") == "width" else "长")
    lines = [ReportLine("measure", name), ReportLine("quip", detail),
             ReportLine("compare", f"{dimension} {format_size(lm['size'], base_size=data_height)} · "
                        f"{res['part']} {res['size_str']}（{first['comparison']['ratio']:.2f} 倍）")]
    start, end = first["durability_before"], last["durability_after"]
    if end < start:
        lines.append(ReportLine("body", f"耐久  {start:.1%} → {end:.1%}"))
    lines.append(BLANK)
    return ReportGroup(kind, res["part"], tuple(lines), tuple(a["tick"] for a, _ in items))


def _axis_document(header, data, batch):
    actions = batch["actions"]
    if "scale_measurements" in batch:
        rows = list(data["scale_rows"])
        for result in data["quip_results"]:
            rows.extend(result["measurement_rows"])
        groups = tuple(ReportGroup("comparison", row["part"],
                                   (ReportLine("compare", row.get("narration", "")), BLANK))
                       for row in rows if row.get("narration"))
    else:
        paired = zip(actions, data["quip_results"], strict=True)
        groups = tuple(_action_group(list(items), batch["height"]) for _, items in
                       groupby(paired, key=lambda pair: pair[0]["key"]))
    stop = _STOP.get(batch.get("stop"))
    if not groups:
        message = stop or "本次没有记录到行动。"
        groups = (ReportGroup("wait", "", (ReportLine("body", message), BLANK)),)
    footer = []
    if actions and stop and batch.get("version") != 3:
        footer.append(ReportLine("body", stop))
    if batch.get("position"):
        footer.append(ReportLine("body", batch["position"]))
    if "exploration_cost" in batch:
        cost = f"探索消耗 {batch['exploration_cost']:g} AP"
        if batch["travel_cost"]:
            cost += f" · 移动消耗 {batch['travel_cost']:g} AP"
        if batch["refund"]:
            cost += f" · 测量返还 {batch['refund']:g} AP"
        footer.append(ReportLine("body", cost))
    if batch.get("occurred_at"):
        footer.append(ReportLine("body", batch["occurred_at"][:16].replace("T", " ")))
    evidence = []
    if batch.get("version") == 3:
        evidence.append(f"本次行动 {len(actions)} 次，上限 {batch['budget']['attempts']} 次。")
        if stop:
            evidence.append(stop)
    elif "budget" in batch:
        evidence.append(f"可选目标 {batch['targets']} 个，行动 {len(actions)} 次，"
                        f"上限 {batch['budget']['attempts']} 次，剩余目标 {batch['remaining']} 个。")
    for a in actions:
        if "reason" not in a:
            continue
        i = a["axis"]
        axis = ("接触", "示人", "俯视")[i]
        if "facts" in a:
            evidence.append(_scene_evidence(a, axis))
            for row in a.get("measurements", ()):
                reason = {"reference": "常规参照", "contact": "接触地标",
                          "nearby": "持续接近地标"}[row["source"]]
                evidence.append(f"{row['part']} · {reason} · {row['landmark']['name']}")
            start, end = a["durability_before"], a["durability_after"]
            if end < start:
                evidence.append(f"当地耐久  {start:.1%} → {end:.1%}")
            continue
        evidence.append(f"{a['tick'] + 1}. {a['comparison']['landmark']['name']} · "
                        f"{'再次尝试，' if a['retry'] else ''}{_REASON[a['reason']]}。"
                        f"候选 {a['candidates']} 个，关注得分 {a['score']:.2f}。"
                        f"{axis} {a['before'][i]:.2f} → {a['coordinates'][i]:.2f}")
    return ReportDocument(header, groups, tuple(footer), tuple(evidence), chronological=True)


def build_report_document(data, settings, show_will=True):
    return compose_document(resolve_report_display(data, settings), settings, show_will)


def compose_document(data, settings, show_will):
    """只编排已通过展示门的内容。"""
    batch = data.get("axis_batch")
    world = (batch or {}).get("world_setting", settings.get("world_setting", "appear"))
    header = tuple(_header(data, world, show_will))
    if batch is not None:
        return _axis_document(header, data, batch)
    total = int(data.get("total_casualties", 0.0))
    summary = ("     本报告总计伤亡：999,999,999+" if total > 999999999
               else f"    本报告总计伤亡：{total:,}")
    footer = (ReportLine("casualty_sep", "    " + "─" * 20),
              ReportLine("body", datetime.date.today().strftime("    %y/%m/%d")),
              ReportLine("casualty", summary))
    return ReportDocument(header, tuple(map(_legacy_group, data["quip_results"])), footer)


def build_report_text(data, settings=None, show_will=True):
    doc = data if isinstance(data, ReportDocument) else build_report_document(
        data, settings or {}, show_will)
    return "\n".join(line.plain() for line in doc.lines())


def legacy_lines(text):
    """仅历史纯文本需要识别排版标记。"""
    for line in text.split("\n"):
        if not line.strip():
            yield BLANK
        elif line.startswith("QUIP_LINE:"):
            content = line.removeprefix("QUIP_LINE:").strip()
            yield ReportLine("legacy_quip", content.removeprefix('"').removesuffix('"'))
        elif line.startswith("\u200b"):
            yield ReportLine("intro", line[1:])
        elif "身高：" in line:
            yield ReportLine("title", line)
        elif line.startswith("═"):
            yield ReportLine("separator", line)
        elif any(m in line for m in ("✨", "💔", "✅")):
            yield ReportLine("will", line)
        elif "📏" in line:
            yield ReportLine("measure", line)
        elif "└─" in line:
            yield ReportLine("compare", line)
        elif line.strip().startswith("─" * 10):
            yield ReportLine("casualty_sep", line)
        elif "本报告总计" in line:
            yield ReportLine("casualty", line)
        else:
            yield ReportLine("body", line)


def display_lines(source, show_casualties=True):
    if isinstance(source, ReportDocument):
        source = source.lines()
    elif isinstance(source, str):
        source = legacy_lines(source)
    for line in source:
        if line.kind == "casualty" and not show_casualties:
            continue
        if line.kind == "legacy_quip":
            yield (ReportLine("quip", line.text) if line.text
                   else ReportLine("compare", "（暂无事件记录）"))
        else:
            yield line


def build_detail_text(body_parts: dict, height: float) -> str:
    lines = []
    for k, v in body_parts.items():
        lines.append(f"{k:<12} {format_size(v, base_size=height)}")
    return "\n".join(lines)
