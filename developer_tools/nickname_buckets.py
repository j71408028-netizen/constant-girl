"""昵称抽取配比统计：按注释头的调性 / 用心度给行分组，算权重占比与「供水」是否匹配。

用法::

    python developer_tools/nickname_buckets.py                  # 按调性（默认）
    python developer_tools/nickname_buckets.py --by effort      # 按用心度
    python developer_tools/nickname_buckets.py --by family      # 按族（素材来源，只看内容）
    python developer_tools/nickname_buckets.py --top 30         # 族列表多列几行
    python developer_tools/nickname_buckets.py --targets "疏冷=120,自持=260"
    python developer_tools/nickname_buckets.py --targets 120,260,150,220,250 --check
    python developer_tools/nickname_buckets.py --json

分类口径
--------

``nick_note`` 按 ``｜`` 切四段：``调性｜用心度｜族｜说明``。

- **调性**（首段）：``疏冷`` / ``自持`` / ``威压`` / ``无心`` / ``缠溺``，她与世界的
  关系位，见 ``tone.md`` §2。
- **用心度**（第二段）：``1`` / ``2`` / ``3`` 分类码，按族名机械映射（不再逐行判质量）：
  ``1`` = 网络meme、短小网感与内容池（垃圾/敷衍/乱码/拟声那一类）；``2`` = 意象系列、
  裸人名（人名·非直接引用）与造词与符号；``3`` = 其他。这是内容分类、不是质量打分。
- **族**（第三段）：这一行属于哪个池或哪一类，如 ``事业``、``纯名池·日式汉字：16 人``、
  ``西式可爱×尾巴：6 名 × 32 尾``。只描述内容来源，不决定配额。
- **说明**（第四段起）：散文，只给人看，不参与任何统计。

配额只看调性这一段；族只是内容来源，不参与权重分配，原先的
``精制｜粗制｜垃圾｜人名`` 质量桶已废止。用心度也只在 ``--by effort`` 时拿来分组看分布。

迁移期表里还有两种旧写法：``桶｜族｜说明``（未重标）与 ``族｜说明``（更早的表）。
首段不是调性名时按旧格式读，调性与用心度留空，归入「（未标）」，其余照常统计。
"""

import argparse
import json
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from persistence.name_repo import NameRepo  # noqa: E402

TONES = ("疏冷", "自持", "威压", "无心", "缠溺")
EFFORTS = ("1", "2", "3")
# 废止的质量桶。只在读旧行时用来定位真正的族段，不再参与统计。
LEGACY_BUCKETS = ("精制", "粗制", "垃圾", "人名")
SEP = "｜"


def split_note(note):
    """注释切四段：``(调性, 用心度, 族, 说明)``。

    首段是调性名时按新格式读；首段是已废止的质量桶时，族在第二段；否则首段就是族。
    缺段一律给空串，不抛异常。
    """
    parts = [p.strip() for p in (note or "").split(SEP)]
    if (len(parts) >= 2 and parts[0] in TONES and parts[1] in EFFORTS):
        return (parts[0], parts[1],
                parts[2] if len(parts) > 2 else "",
                SEP.join(parts[3:]).strip())
    if parts and parts[0] in LEGACY_BUCKETS:
        return ("", "",
                parts[1] if len(parts) > 1 else "",
                SEP.join(parts[2:]).strip())
    return ("", "",
            parts[0] if parts else "",
            SEP.join(parts[1:]).strip())


def tone_of(note):
    """调性（首段）；未重标的旧行返回空串。"""
    return split_note(note)[0]


def effort_of(note):
    """用心度（第二段）；未重标的旧行返回空串。"""
    return split_note(note)[1]


def family_of(note):
    """族（第三段）；只描述内容来源。"""
    return split_note(note)[2]


def has_legacy_bucket(note):
    """是否还带着已废止的质量桶（重标时一并去掉）。"""
    head = (note or "").split(SEP)[0].strip()
    return head in LEGACY_BUCKETS


def combos_of(entry):
    """这一行能渲染出多少个文本（各槽候选数的乘积，无槽位算 1）。"""
    total = 1
    for key in sorted(entry.substitutes):
        total *= len(entry.substitutes[key])
    return total


def collect(nicks, by):
    """把行按 ``by`` 分组，返回 [(组名, 行数, 权重, 组合数)]。"""
    if by == "family":
        key_of = lambda n: family_of(n.note) or "（族段为空）"
        order = ()
    elif by == "effort":
        key_of = lambda n: effort_of(n.note) or "（未标）"
        order = EFFORTS
    else:
        key_of = lambda n: tone_of(n.note) or "（未标）"
        order = TONES

    groups = OrderedDict()
    for n in nicks:
        key = key_of(n)
        row = groups.setdefault(key, [0, 0.0, 0])
        row[0] += 1
        row[1] += n.weight
        row[2] += combos_of(n)

    keys = list(groups)
    if order:
        keys.sort(key=lambda k: (order.index(k) if k in order else len(order), k))
    else:
        keys.sort(key=lambda k: (-groups[k][1], k))
    return [(k, groups[k][0], groups[k][1], groups[k][2]) for k in keys]


def build_appellations(group):
    """称呼池构成：池里有多少条、留空占多少权重、预期掷出称呼的比例。

    「预期预填率」= 绑定行（按非空计）与解耦行（按池里的非留空权重）加权的比例，
    明确不给的行不计入。绑定行写什么就给什么，自绑定也照给；只有解耦行会因抽到的
    称呼与昵称同名而置空，所以实际掷出比例略低于此值。池为空时解耦行必定掷空。
    """
    repo = NameRepo()
    nicks = repo.load(group)[3]
    pool = repo.load_appellations(group)
    total_w = sum(p.weight for p in pool)
    blank_w = sum(p.weight for p in pool if not p.text)
    rows = {"bound": 0, "pool": 0, "none": 0}
    weights = {"bound": 0.0, "pool": 0.0, "none": 0.0}
    for entry in nicks:
        mode = getattr(entry, "appellation_mode", "bound")
        mode = mode if mode in rows else "bound"
        rows[mode] += 1
        weights[mode] += entry.weight
    nick_w = sum(weights.values())
    pool_fill = (1 - blank_w / total_w) if total_w else 0.0
    expected = ((weights["bound"] + weights["pool"] * pool_fill) / nick_w
                if nick_w else 0.0)
    return {
        "group": group,
        "entries": len(pool),
        "blank_entries": sum(1 for p in pool if not p.text),
        "pool_weight": round(total_w, 4),
        "blank_share": round(blank_w / total_w, 6) if total_w else 0.0,
        "rows": dict(rows),
        "row_weights": {key: round(value, 4) for key, value in weights.items()},
        "expected_fill": round(expected, 4),
    }


def format_appellations(s):
    """称呼池报告的文本版。"""
    lines = [
        f"称呼池: {s['entries']} 条  / 权重 {s['pool_weight']:.2f}"
        f"  / 其中留空 {s['blank_entries']} 条（{s['blank_share']:.1%}）",
        f"  {'行类型':<14}{'行数':>6}{'权重':>10}",
    ]
    for key, label in (("bound", "行内绑定"), ("pool", "解耦抽池"),
                       ("none", "明确不给")):
        lines.append(f"  {label:<14}{s['rows'][key]:>6}"
                     f"{s['row_weights'][key]:>10.2f}")
    lines.append(f"  预期掷出称呼：{s['expected_fill']:.1%}"
                 "（绑定行写什么给什么；解耦行按池里非留空权重，撞名置空略降）")
    if not s["entries"]:
        lines.append("  池为空：解耦行全部掷空，表里只走行内绑定")
    return "\n".join(lines)


def parse_targets(text, order):
    """``疏冷=120,自持=260`` 或按分组顺序的 ``120,260,150,220,250``。"""
    if not text:
        return {}
    if "=" in text:
        targets = {}
        for item in text.replace("，", ",").split(","):
            item = item.strip()
            if not item:
                continue
            name, _, value = item.partition("=")
            targets[name.strip()] = float(value)
        return targets
    values = [float(v) for v in text.replace("，", ",").split(",") if v.strip()]
    if len(values) != len(order):
        raise ValueError(f"位置写法要给 {len(order)} 个值（{ '、'.join(order) }），"
                         f"收到 {len(values)} 个")
    return dict(zip(order, values))


def build(group, by, targets, top):
    nicks = NameRepo().load(group)[3]
    if not nicks:
        return None
    total_w = sum(n.weight for n in nicks)
    rows = [(name, count, weight, combos)
            for name, count, weight, combos in collect(nicks, by)]

    if by == "family" and top and len(rows) > top:
        head, tail = rows[:top], rows[top:]
        rows = head + [("其他 %d 族" % len(tail),
                        sum(r[1] for r in tail), sum(r[2] for r in tail),
                        sum(r[3] for r in tail))]

    labeled = [n for n in nicks if tone_of(n.note) and effort_of(n.note)]
    legacy = [n for n in nicks if has_legacy_bucket(n.note)]

    return {
        "group": group,
        "by": by,
        "rows": len(nicks),
        "total_weight": total_w,
        "total_combos": sum(combos_of(n) for n in nicks),
        "labeled_rows": len(labeled),
        "labeled_weight": round(sum(n.weight for n in labeled), 4),
        "legacy_bucket_rows": len(legacy),
        "groups": [
            {"name": name, "rows": count, "weight": round(weight, 4), "combos": combos,
             "weight_share": round(weight / total_w, 6),
             "combos_share": round(combos / max(1, sum(r[3] for r in rows)), 6),
             "target": targets.get(name),
             "delta": round(weight - targets[name], 4) if name in targets else None}
            for name, count, weight, combos in rows
        ],
    }


def format_table(report):
    s = report
    label = {
        "tone": "调性（注释首段）",
        "effort": "用心度（注释第二段）",
        "family": "族（注释第三段，只看内容来源）",
    }[s["by"]]
    lines = [
        f"取材表组: {s['group']}    有效条目: {s['rows']} 行"
        f"    总权重: {s['total_weight']:.2f}    组合总数: {s['total_combos']}",
        f"分组口径: {label}",
        f"标注覆盖: {s['labeled_rows']} 行 / 权重 {s['labeled_weight']:.2f}"
        f"（{s['labeled_weight'] / s['total_weight']:.1%}）"
        f"    未标行: {s['rows'] - s['labeled_rows']}",
        "",
        f"  {'分组':<16}{'行数':>6}{'行占比':>8}{'权重':>10}{'权重占比':>9}"
        f"{'目标':>8}{'偏差':>9}{'组合数':>8}{'组合占比':>9}{'供水比':>7}",
    ]
    for g in s["groups"]:
        target = f"{g['target']:.0f}" if g["target"] is not None else "—"
        delta = f"{g['delta']:+.2f}" if g["delta"] is not None else "—"
        ratio = g["combos_share"] / g["weight_share"] if g["weight_share"] else 0.0
        lines.append(
            f"  {g['name'][:14]:<16}{g['rows']:>6}{g['rows'] / s['rows']:>7.1%}"
            f"{g['weight']:>10.2f}{g['weight_share']:>8.1%}"
            f"{target:>8}{delta:>9}{g['combos']:>8}{g['combos_share']:>8.1%}{ratio:>7.2f}")
    lines.append("")
    lines.append(f"  密度 c = 组合总数 / 总权重 = "
                 f"{s['total_combos'] / s['total_weight']:.2f}"
                 "（供水比 1.00 表示某组的组合供给与权重同步；< 1 是权重给多了，"
                 "> 1 是槽位给多了）")
    if s["legacy_bucket_rows"]:
        lines.append(f"  提示：{s['legacy_bucket_rows']} 行仍带旧质量桶，"
                     "重标时按「调性｜用心度｜族｜说明」写回即可一并去掉")
    return "\n".join(lines)


def check_targets(report):
    bad = [g for g in report["groups"]
           if g["target"] is not None and abs(g["delta"]) > 0.05]
    for g in report["groups"]:
        if g["target"] is not None:
            mark = "OK  " if abs(g["delta"]) <= 0.05 else "FAIL"
            print(f"  {mark} {g['name']:<8} 权重 {g['weight']:>8.2f}  "
                  f"目标 {g['target']:>6.0f}  偏差 {g['delta']:+.2f}")
    return not bad


def main():
    parser = argparse.ArgumentParser(
        description="昵称抽取配比统计：按调性 / 用心度分组，算权重与组合供给")
    parser.add_argument("--group", default="default", help="取材表组名（默认 default）")
    parser.add_argument("--by", choices=("tone", "effort", "family"), default="tone",
                        help="分组口径：tone 调性（首段，默认）/ effort 用心度（第二段）"
                             " / family 族（第三段，只看内容）")
    parser.add_argument("--targets", default="",
                        help='目标权重，如 "疏冷=120,自持=260"'
                             " 或按分组顺序的 120,260,150,220,250")
    parser.add_argument("--check", action="store_true",
                        help="按 --targets 校验，偏差超过 0.05 时退出码 1")
    parser.add_argument("--top", type=int, default=20,
                        help="--by family 时列前多少个族（默认 20，其余合并）")
    parser.add_argument("--json", action="store_true", help="输出机器可读数据")
    parser.add_argument("--appellation", action="store_true",
                        help="附称呼池报告：池构成、留空占比与预期掷出称呼的比例")
    args = parser.parse_args()

    order = {"tone": TONES, "effort": EFFORTS}.get(args.by, ())
    try:
        targets = parse_targets(args.targets, order)
    except ValueError as exc:
        parser.error(str(exc))
    if args.check and not targets:
        parser.error("--check 需要同时给 --targets")

    report = build(args.group, args.by, targets, args.top)
    if report is None:
        parser.error(f"取材表组 {args.group!r} 没有可用昵称条目")

    if args.json:
        if args.appellation:
            report["appellation"] = build_appellations(args.group)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print(format_table(report))
    if args.appellation:
        print()
        print(format_appellations(build_appellations(args.group)))
    if targets:
        print("\n目标校验")
        if not check_targets(report):
            sys.exit(1)


if __name__ == "__main__":
    main()
