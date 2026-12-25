"""三轴报告的常规测量和独特地标附加测量。"""

from dataclasses import asdict
from math import log

from core.address_model import canonical_key
from core.logic import format_size, length_unit_label
from core.logic.quips import size_candidate
from core.logic.text import contains_blocked_word
from core.models import Landmark, is_valid_landmark_size


def measurements(item):
    """旧凭据每次行动至多一条对比。"""
    if item.get("comparison"):
        return [item["comparison"]]
    return item.get("measurements", ())


def _size(value):
    return format_size(value) if value >= .1 else f"{value:.3g} {length_unit_label()}"


def measurement_lines(comp):
    lm = comp["landmark"]
    suffix = "高" if lm.dimension == "vertical" else (
        "宽" if lm.horizontal_type == "width" else "长")
    ratio = comp["ratio"]
    if ratio < .1:
        factor = f"1/{1 / ratio:,.0f}"
    else:
        factor = (f"{ratio:,.0f}" if ratio >= 100 else f"{ratio:.3g}") + " 倍"
    return _size(comp["size"]), f"    └─ 约为{lm.name}（{suffix} {_size(lm.size)}）的 {factor}"


def measurement_narration(comp):
    """把一条三轴测量写成自然句，供报告正文直接接续在动作叙述后。"""
    lm = comp["landmark"]
    suffix = "高度" if lm.dimension == "vertical" else (
        "宽度" if lm.horizontal_type == "width" else "长度")
    ratio = comp["ratio"]
    if ratio < .1:
        factor = f"1/{1 / ratio:,.0f}"
    else:
        factor = (f"{ratio:,.0f}" if ratio >= 100 else f"{ratio:.3g}") + " 倍"
    if comp.get("source") == "reference":
        return f"她的{comp['part']}约 {_size(comp['size'])}，相当于{lm.name}{suffix}的 {factor}。"
    return f"她的{comp['part']}约 {_size(comp['size'])}，是{lm.name}{suffix}的 {factor}。"


_CONTACT_PARTS = {
    "hand": {"手掌长度", "食指长度", "食指直径", "指纹宽度", "指缝宽度", "小臂直径", "臂长"},
    "foot": {"脚长", "脚踝高度"},
}


def _select(parts, references, known, used, source):
    best = None
    for item, lm, priority in references:
        side = item.get("facts", {}).get("contact_side") if source == "contact" else None
        for part, size in parts.items():
            candidate = size_candidate(part, size, lm)
            if not candidate or not 0 < candidate["ratio"] < float("inf"):
                continue
            ratio = candidate["ratio"]
            # 现场接触先看实际施力部位，换算参照不要求她摆姿势。
            related = not side or part in _CONTACT_PARTS.get(side, ())
            score = (not related, part in known, part in used, priority, abs(log(ratio)))
            if best is None or score < best[0]:
                best = score, item, candidate
    return best


def _parts(core, settings):
    selected = settings.get("selected_parts")
    return {part: float(size) for part, size in {**core["body_parts"], "身高": core["height"]}.items()
            if (selected is None or part in selected) and is_valid_landmark_size(size)}


def scale_measurements(core, settings, landmarks, limit):
    """超出常规体型时独立换算，参照物不代表现场实体。"""
    parts = _parts(core, settings)
    references = [lm for lm in landmarks if not lm.address and lm.frequency == "common"]
    known = core.get("size_unlocks", {})
    # 每个部位只保留倍率最接近 1 的参照。优先展示不同参照物，再补足其余部位。
    choices = []
    for part, size in parts.items():
        candidates = (size_candidate(part, size, lm) for lm in references)
        best = min((c for c in candidates if c and .1 <= c["ratio"] <= 50),
                   key=lambda c: abs(log(c["ratio"])), default=None)
        if best:
            choices.append(best)
    rows = []
    used = set()
    while choices and len(rows) < limit:
        candidate = min(choices, key=lambda c: (
            c["part"] != "身高", bool(known.get(c["part"])),
            c["landmark"].name in used, abs(log(c["ratio"]))))
        choices.remove(candidate)
        used.add(candidate["landmark"].name)
        rows.append(dict(candidate, landmark=asdict(candidate["landmark"]), source="reference", address=""))
    return rows


def attach_measurements(records, encounters, rulings, position, core, settings, *, include_reference=True):
    if not records:
        return
    parts = _parts(core, settings)
    if not parts:
        return
    known = {"身高", *(p for p, value in core.get("size_unlocks", {}).items() if value)}
    used = set()

    def add(references, source):
        choice = _select(parts, references, known, used, source)
        if not choice:
            return
        _, item, candidate = choice
        part = candidate["part"]
        known.add(part)
        used.add(part)
        item.setdefault("measurements", []).append(dict(
            candidate, landmark=asdict(candidate["landmark"]), source=source,
            address=position if source != "reference" else ""))

    if include_reference:
        add(_references(records, rulings, position, settings), "reference")
    for item, lm, source in encounters:
        add([(item, lm, 0)], source)


def _references(records, rulings, position, settings):
    blocked = settings.get("blocked_words")
    references = []
    for item in records:
        lm = item.get("reference") or item.get("report_landmark")
        if lm and lm["frequency"] == "common" and not contains_blocked_word(lm["name"], blocked):
            references.append((item, Landmark(**lm), 0))
    anchor = next((a for a in records if a["axis"] == 0), records[0])
    for ruling in rulings:
        lm = ruling.cand["landmark"]
        if (lm.frequency == "common" and not contains_blocked_word(lm.name, blocked)
                and not ruling.cand.get("address_uncertain")
                and (not ruling.addr or canonical_key(ruling.addr) == canonical_key(position))):
            references.append((anchor, lm, 1))
    # 只作换算，不把参照物写入现场。两种方向都可用，避免步长或高度永久缺项。
    for name, size, dimension in (("毫米尺的一小格", .001, "horizontal"),
                                  ("米尺", 1., "horizontal"), ("百米赛道", 100., "horizontal"),
                                  ("一扇门", 2., "vertical"), ("一栋高楼", 100., "vertical")):
        if not contains_blocked_word(name, blocked):
            references.append((anchor, Landmark(name, size, dimension, "common"), 2))
    return references
