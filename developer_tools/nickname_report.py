"""昵称体检统一入口：配比 / 手感 / 碰撞，一个命令看三件事。

原 nickname_buckets.py（配比）、nickname_preview.py（手感）、nickname_report.py（碰撞）
合并到本文件，三个子命令共用一套注释头解析与 NameRepo 口径。全部只读 data/，不写用户数据。

用法（仓库根下运行）::

    python developer_tools/nickname_report.py collision           # 碰撞统计（默认，可省子命令）
    python developer_tools/nickname_report.py collision --json
    python developer_tools/nickname_report.py buckets --by tone
    python developer_tools/nickname_report.py buckets --by effort --targets "疏冷=120,自持=260"
    python developer_tools/nickname_report.py buckets --appellation
    python developer_tools/nickname_report.py preview -n 40
    python developer_tools/nickname_report.py preview -c 200 --seed 7

不带子命令时按旧 nickname_report.py 的行为跑 collision（例如
``python developer_tools/nickname_report.py --json`` 仍然有效）。旧命令名
``nickname_buckets.py`` 保留为薄封装，转发到 ``buckets``，正式文档里的命令不用改。

三个子命令看的事
----------------
- **collision**：反复抽取时的重复 / 近似重复。行级 / 文本级 / 归一化有效池、抽 k 次
  至少一次重复的生日曲线（泊松近似 + 蒙特卡洛）、去符号归一化与序列相似度近似对。
  与 CreationService 的抽取口径一致（加权有放回抽行 + 填槽）。
- **buckets**：按注释头的调性 / 用心度 / 族分组，算权重占比、供水比与目标偏差；
  ``--appellation`` 附称呼池构成与预期掷出比例。配额只看调性，用心度是分类码。
- **preview**：按当前权重连抽，看真实渲染出来的昵称与重复标记；``-c`` 只抽一次出统计。

注释头按 ``｜`` 切四段：``调性｜用心度｜族｜说明``。调性取自 ``tone.md`` §2 的五种；
用心度 1/2/3 是随族名机械映射的内容分类码，不打分、不进配额。迁移期的旧写法
（``桶｜族｜说明``、``族｜说明``）由 :func:`split_note` 兜住，归入「（未标）」。
"""

import argparse
import itertools
import json
import math
import random
import sys
import unicodedata
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from persistence.name_repo import NameRepo, render_nick  # noqa: E402
from persistence.static_table import weighted_choice  # noqa: E402
from services.creation_service import CreationService  # noqa: E402

# ---------------------------------------------------------------- 共享口径

TONES = ("疏冷", "自持", "威压", "无心", "缠溺")
EFFORTS = ("1", "2", "3")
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
    """族（第三段）；只描述内容来源。旧格式按 :func:`split_note` 回退。"""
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


# ---------------------------------------------------------------- buckets：配比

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
        raise ValueError(f"位置写法要给 {len(order)} 个值（{'、'.join(order)}），"
                         f"收到 {len(values)} 个")
    return dict(zip(order, values))


def build_buckets_report(group, by, targets, top):
    """配比统计的机器可读结果；无可用条目时返回 None。"""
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


def format_buckets_table(report):
    """配比报告的文本版。"""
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
    """按 --targets 校验，偏差超过 0.05 时返回 False。"""
    bad = [g for g in report["groups"]
           if g["target"] is not None and abs(g["delta"]) > 0.05]
    for g in report["groups"]:
        if g["target"] is not None:
            mark = "OK  " if abs(g["delta"]) <= 0.05 else "FAIL"
            print(f"  {mark} {g['name']:<8} 权重 {g['weight']:>8.2f}  "
                  f"目标 {g['target']:>6.0f}  偏差 {g['delta']:+.2f}")
    return not bad


def add_buckets_args(ap):
    ap.add_argument("--group", default="default", help="取材表组名（默认 default）")
    ap.add_argument("--by", choices=("tone", "effort", "family"), default="tone",
                    help="分组口径：tone 调性（首段，默认）/ effort 用心度（第二段）"
                         " / family 族（第三段，只看内容）")
    ap.add_argument("--targets", default="",
                    help='目标权重，如 "疏冷=120,自持=260"'
                         " 或按分组顺序的 120,260,150,220,250")
    ap.add_argument("--check", action="store_true",
                    help="按 --targets 校验，偏差超过 0.05 时退出码 1")
    ap.add_argument("--top", type=int, default=20,
                    help="--by family 时列前多少个族（默认 20，其余合并）")
    ap.add_argument("--json", action="store_true", help="输出机器可读数据")
    ap.add_argument("--appellation", action="store_true",
                    help="附称呼池报告：池构成、留空占比与预期掷出称呼的比例")


def run_buckets(args):
    """配比子命令；args 由 :func:`add_buckets_args` 对应的解析器产出。"""
    order = {"tone": TONES, "effort": EFFORTS}.get(args.by, ())
    try:
        targets = parse_targets(args.targets, order)
    except ValueError as exc:
        raise SystemExit(f"--targets: {exc}")
    if args.check and not targets:
        raise SystemExit("--check 需要同时给 --targets")

    report = build_buckets_report(args.group, args.by, targets, args.top)
    if report is None:
        raise SystemExit(f"取材表组 {args.group!r} 没有可用昵称条目")

    if args.json:
        if args.appellation:
            report["appellation"] = build_appellations(args.group)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    print(format_buckets_table(report))
    if args.appellation:
        print()
        print(format_appellations(build_appellations(args.group)))
    if targets:
        print("\n目标校验")
        if not check_targets(report):
            sys.exit(1)


# ---------------------------------------------------------------- preview：手感

DEFAULT_BATCH = 20


def tag(nick):
    """标签取注释里的族段；新旧格式都走 :func:`family_of` 一份口径。"""
    return family_of(nick.note) or "—"


def roll(data, rng):
    """按创建期的顺序掷一次：先抽姓名三段，再抽行、填槽、换占位符。"""
    if data.surnames or data.names or data.lasts:
        surname = CreationService._pick_name_part(
            data.surnames, data.surname_weights, rng)
        given = CreationService._pick_name_part(data.names, data.name_weights, rng)
        last = CreationService._pick_name_part(data.lasts, data.last_weights, rng)
    else:
        surname, given, last = "王", "静", ""
    entry = weighted_choice(data.nicks, rng=rng)
    text = CreationService.resolve_nick_placeholders(
        render_nick(entry, rng), surname, given, last)
    return text, entry


def show_batch(data, rng, size, seen, start):
    """抽一批并逐行打印；本批内重复标 ※，跨批重复标 ‡。"""
    for i in range(size):
        text, entry = roll(data, rng)
        mark = " "
        if text in seen:
            mark = "‡" if seen[text] == 1 else "※"
        seen[text] += 1
        print(f"  {start + i + 1:>3}. {text:<26} {mark} {tag(entry)}")
    return start + size


def add_preview_args(ap):
    ap.add_argument("-n", "--batch", type=int, default=DEFAULT_BATCH,
                    help=f"每批个数（默认 {DEFAULT_BATCH}）")
    ap.add_argument("-c", "--count", type=int, default=0,
                    help="只抽一次、抽这么多个，并打印统计")
    ap.add_argument("--seed", type=int, default=None, help="固定随机种子")
    ap.add_argument("--group", default="default", help="取材表组名")


def run_preview(args):
    """手感子命令；args 由 :func:`add_preview_args` 对应的解析器产出。"""
    data = NameRepo().load_parts(args.group)
    if not data.nicks:
        raise SystemExit("表里没有昵称")
    total_w = sum(n.weight for n in data.nicks)
    print(f"{args.group}: {len(data.nicks)} 行，总权重 {total_w:.0f}")

    rng = random.Random(args.seed)
    seen = Counter()

    if args.count:
        texts = [roll(data, rng)[0] for _ in range(args.count)]
        counts = Counter(texts)
        dup = sum(c - 1 for c in counts.values() if c > 1)
        pair = sum(c * (c - 1) for c in counts.values()) / max(
            1, args.count * (args.count - 1))
        print(f"\n抽 {args.count} 次：不同 {len(counts)} 个，"
              f"重复 {dup} 次（{dup / args.count:.1%}），"
              f"两抽撞名概率 ≈ {pair:.3%}")
        for text, c in counts.most_common(8):
            if c > 1:
                print(f"   x{c} {text}")
        return

    start = 0
    while True:
        start = show_batch(data, rng, args.batch, seen, start)
        try:
            key = input("\n回车继续，q 退出 > ").strip().lower()
        except EOFError:
            print()
            return
        if key in ("q", "quit", "exit"):
            return


# ---------------------------------------------------------------- collision：碰撞

K_VALUES = (2, 3, 5, 10, 20, 30, 50, 100, 200)
SIM_K = (2, 3, 5, 10, 20, 50, 100)
NEAR_MASS = 0.98


def normalize(text):
    """去符号 / 标点 / 空白 / 大小写用于近似比对；纯符号串退回原文。"""
    out = []
    for ch in unicodedata.normalize("NFKC", text):
        if unicodedata.category(ch)[0] in ("P", "S") or ch.isspace():
            continue
        out.append(ch.casefold())
    result = "".join(out)
    return result if result else text


def _expand(nicks, p):
    """返回 {渲染文本: 概率} 与每行的展开组合数。"""
    text_prob = defaultdict(float)
    combos_per_row = []
    for i, n in enumerate(nicks):
        ks = sorted(n.substitutes)
        combos = 1
        for k in ks:
            combos *= len(n.substitutes[k])
        if ks:
            pools = [n.substitutes[k] for k in ks]
            each = p[i] / combos
            for combo in itertools.product(*pools):
                text = n.text
                for k, v in zip(ks, combo):
                    text = text.replace("{" + str(k) + "}", v)
                text_prob[text.strip()] += each
        else:
            text_prob[n.text.strip()] += p[i]
        combos_per_row.append(combos)
    return text_prob, combos_per_row


def _birthday(sum2, k):
    """抽 k 次至少一次碰撞的泊松近似。sum2 是该层的 Σp²。"""
    return 1.0 - math.exp(-k * (k - 1) / 2.0 * sum2)


def _birthday_sim(sum2, k, rng, pool, weights, trials):
    """从该层的分布实际抽 k 个，统计是否出现重复。"""
    hit = 0
    for _ in range(trials):
        draws = rng.choices(pool, weights=weights, k=k)
        if len(set(draws)) < k:
            hit += 1
    return hit / trials


def compute_stats(group, min_sim, trials, seed):
    """碰撞统计的机器可读结果；无可用条目时返回 None。"""
    nicks = NameRepo().load(group)[3]
    if not nicks:
        return None
    total_w = sum(n.weight for n in nicks)
    p = [n.weight / total_w for n in nicks]
    text_prob, combos_per_row = _expand(nicks, p)

    sum_p2 = sum(x * x for x in p)
    sum_q2 = sum(v * v for v in text_prob.values())

    norm_prob = defaultdict(float)
    norm_of = {}
    for text, q in text_prob.items():
        key = normalize(text)
        norm_of[text] = key
        norm_prob[key] += q
    sum_norm2 = sum(v * v for v in norm_prob.values())

    rng = random.Random(seed)
    texts = list(text_prob)
    qs = list(text_prob.values())
    curve = []
    for k in K_VALUES:
        row = {
            "k": k,
            "row_theory": _birthday(sum_p2, k),
            "text_theory": _birthday(sum_q2, k),
            "row_sim": None,
            "text_sim": None,
        }
        if k in SIM_K:
            row["row_sim"] = _birthday_sim(
                sum_p2, k, rng, range(len(p)), p, trials)
            row["text_sim"] = _birthday_sim(
                sum_q2, k, rng, texts, qs, trials)
        curve.append(row)

    ranked = sorted(text_prob.items(), key=lambda kv: -kv[1])
    mass, high = 0.0, []
    for text, q in ranked:
        high.append((text, q))
        mass += q
        if mass >= NEAR_MASS:
            break
    near_pairs = []
    for i in range(len(high)):
        t1, q1 = high[i]
        for j in range(i + 1, len(high)):
            t2, q2 = high[j]
            if t1 == t2:
                continue
            if abs(len(t1) - len(t2)) > max(len(t1), len(t2)) * 0.3:
                continue
            ratio = SequenceMatcher(None, t1, t2).ratio()
            if ratio >= min_sim:
                near_pairs.append((ratio, q1, q2, t1, t2))
    near_pairs.sort(key=lambda x: -(x[1] * x[2]))
    sim_only = sum(2 * q1 * q2 for _, q1, q2, t1, t2 in near_pairs
                   if norm_of[t1] != norm_of[t2])

    return {
        "group": group,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "min_sim": min_sim,
        "trials": trials,
        "seed": seed,
        "rows": len(nicks),
        "slot_rows": sum(1 for n in nicks if n.substitutes),
        "total_weight": total_w,
        "weight_min": min(n.weight for n in nicks),
        "weight_max": max(n.weight for n in nicks),
        "variants": sum(combos_per_row),
        "distinct_texts": len(text_prob),
        "sum_p2": sum_p2,
        "sum_q2": sum_q2,
        "sum_norm2": sum_norm2,
        "neff_row": 1.0 / sum_p2,
        "neff_text": 1.0 / sum_q2,
        "neff_norm": 1.0 / sum_norm2,
        "p_exact": sum_q2,
        "p_norm_only": sum_norm2 - sum_q2,
        "p_sim_only": sim_only,
        "p_any": sum_q2 + (sum_norm2 - sum_q2) + sim_only,
        "near_mass": mass,
        "near_pairs": near_pairs,
        "curve": curve,
    }


def _fmt_prob(value):
    return f"{value * 100:.4f}%" if value < 0.01 else f"{value * 100:.2f}%"


def format_collision_report(stats, show_near):
    """碰撞报告的文本版。"""
    s = stats
    lines = [
        f"取材表组: {s['group']}    有效条目: {s['rows']} 行"
        f"（带槽位 {s['slot_rows']}）    总权重: {s['total_weight']:.0f}",
        f"权重范围: {s['weight_min']:.4f} ~ {s['weight_max']:.4f}"
        f"    可渲染文本组合: {s['variants']}    不同文本: {s['distinct_texts']}",
        "",
        "有效池（等概率折算条目数）",
        f"  行级   N_eff = {s['neff_row']:>8.1f}    两抽命中同一行 {_fmt_prob(s['sum_p2'])}",
        f"  文本级 N_eff = {s['neff_text']:>8.1f}    两抽得到相同昵称 {_fmt_prob(s['sum_q2'])}",
        f"  归一   N_eff = {s['neff_norm']:>8.1f}    去符号 / 大小写后相同 {_fmt_prob(s['sum_norm2'])}",
        f"  约 50% 概率出现重复所需抽取次数：行级 ≈ {1.177 * math.sqrt(s['neff_row']):.0f} 次，"
        f"文本级 ≈ {1.177 * math.sqrt(s['neff_text']):.0f} 次",
        "",
        "抽 k 次「至少一次重复」的概率（理论近似 / 蒙特卡洛）",
        f"  {'k':>4} {'行级理论':>11} {'行级模拟':>11} {'文本级理论':>12} {'文本级模拟':>12}",
    ]
    for row in s["curve"]:
        rs = f"{row['row_sim'] * 100:>10.2f}%" if row["row_sim"] is not None else "         —"
        ts = f"{row['text_sim'] * 100:>11.2f}%" if row["text_sim"] is not None else "          —"
        lines.append(
            f"  {row['k']:>4} {row['row_theory'] * 100:>10.2f}% {rs} "
            f"{row['text_theory'] * 100:>11.2f}% {ts}"
        )
    lines += [
        "",
        f"近似重复（相似度阈值 {s['min_sim']:.2f}，仅统计覆盖 {s['near_mass'] * 100:.0f}% "
        "概率质量的高权重文本，近似层为下界）",
        f"  归一化后相同但文本不同: {_fmt_prob(s['p_norm_only'])}",
        f"  高相似但归一化不同:     {_fmt_prob(s['p_sim_only'])}"
        f"（{len(s['near_pairs'])} 对）",
        f"  任一层碰撞合计:         {_fmt_prob(s['p_any'])}"
        f"（精确 {_fmt_prob(s['p_exact'])}）",
    ]
    if s["near_pairs"]:
        lines.append("  最典型的近似对（按两抽概率质量排序）:")
        for ratio, q1, q2, t1, t2 in s["near_pairs"][:show_near]:
            lines.append(
                f"    sim={ratio:.2f} ({_fmt_prob(q1)}, {_fmt_prob(q2)})  {t1!r} ≈ {t2!r}"
            )
    lines += [
        "",
        f"参数: seed={s['seed']}  trials={s['trials']}  生成于 {s['generated_at']}",
    ]
    return "\n".join(lines)


def collision_to_json(stats):
    """碰撞数据的 JSON 序列化（四舍五入、近似对转成对象）。"""
    s = dict(stats)
    s["near_pairs"] = [
        {"sim": round(r, 3), "p1": q1, "p2": q2, "a": t1, "b": t2}
        for r, q1, q2, t1, t2 in stats["near_pairs"]
    ]
    for row in s["curve"]:
        for key in ("row_theory", "text_theory", "row_sim", "text_sim"):
            if row[key] is not None:
                row[key] = round(row[key], 6)
    for key in ("sum_p2", "sum_q2", "sum_norm2", "p_exact", "p_norm_only",
                "p_sim_only", "p_any", "near_mass"):
        s[key] = round(s[key], 8)
    return json.dumps(s, ensure_ascii=False, indent=2)


def add_collision_args(ap):
    ap.add_argument("--group", default="default",
                    help="取材表组名（默认 default）")
    ap.add_argument("--json", action="store_true",
                    help="输出机器可读的全量数据")
    ap.add_argument("--min-sim", type=float, default=0.85,
                    help="近似重复的序列相似度阈值（默认 0.85）")
    ap.add_argument("--trials", type=int, default=20000,
                    help="生日曲线的蒙特卡洛次数（默认 20000）")
    ap.add_argument("--seed", type=int, default=42,
                    help="随机种子（默认 42，保证可复现）")
    ap.add_argument("--show-near", type=int, default=10,
                    help="文本报告列出的近似对数量（默认 10）")


def run_collision(args):
    """碰撞子命令；args 由 :func:`add_collision_args` 对应的解析器产出。"""
    if not 0 < args.min_sim <= 1:
        raise SystemExit("--min-sim 需在 (0, 1] 之间")
    if args.trials < 1:
        raise SystemExit("--trials 需为正整数")

    stats = compute_stats(args.group, args.min_sim, args.trials, args.seed)
    if stats is None:
        raise SystemExit(f"取材表组 {args.group!r} 没有可用昵称条目")
    print(collision_to_json(stats) if args.json
          else format_collision_report(stats, args.show_near))


# ---------------------------------------------------------------- 入口

COMMANDS = ("collision", "buckets", "preview")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="昵称体检：配比 / 手感 / 碰撞（不带子命令时默认 collision）")
    sub = parser.add_subparsers(dest="command")
    p_col = sub.add_parser("collision", help="反复抽取的重复 / 近似重复统计（默认）")
    add_collision_args(p_col)
    p_buk = sub.add_parser("buckets", help="按调性 / 用心度 / 族统计权重配比")
    add_buckets_args(p_buk)
    p_pre = sub.add_parser("preview", help="按权重连抽，看真实昵称与重复标记")
    add_preview_args(p_pre)

    argv = list(sys.argv[1:] if argv is None else argv)
    # 兼容旧 nickname_report.py 的直接用法（无子命令 + 参数）：默认按 collision 跑。
    if argv and argv[0] not in COMMANDS and argv[0] not in ("-h", "--help"):
        argv.insert(0, "collision")
    args = parser.parse_args(argv)
    if args.command == "buckets":
        run_buckets(args)
    elif args.command == "preview":
        run_preview(args)
    else:
        run_collision(args)


if __name__ == "__main__":
    main()
