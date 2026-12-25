"""三轴行动结算后的指代与成文。只把选中的结果写入凭据。"""

import re
from dataclasses import asdict
from math import exp, log
from random import Random

from core.axis_scene import category
from core.logic import format_size
from core.logic.text import contains_blocked_word
from core.models import Landmark, is_indestructible, is_valid_landmark_size
from services.exploration.arbiter import build_quip_lanes
from services.exploration.axis_selection import AXIS_POOL_RADIUS, axis_pool_distance


_DEFAULT = {
    "spare": "她放慢脚步，绕了过去。",
    "admire": "她停下来细看了一会儿，始终没有伸手。",
    "delicate": "她只用指尖轻轻碰了一下。",
    "familiar": "她只扫了一眼便走了。",
    "toe": "她用脚尖轻轻碰了一下，随即移开了脚。",
    "scale": "她比量了一下，发现自己没法挪动它，便没有伸手。",
    "terrain": "她顺着坡势走了过去。",
    "surface": "她沿着{landmark}走了过去。",
    "observe": "她在{landmark}前略停了停，随后继续往前走。",
    "leave": "她看了一眼，没碰它就走了。",
    "touch": "她轻轻碰了一下，随即收了手。",
    "blocked": "她试着挪动它，却没能让它挪开半分。",
    "use": "她抵住它，慢慢把力道加了上去。",
    "expand": "她又往前靠了靠，占去的地方更大了。",
    "consult": "她停下脚步，和行人商量该怎么走。",
    "arrange": "她指了指前方，替行人安排了路线。",
    "pressure": "她催促行人让路，等着对方答复。",
    "ignore": "行人想要过去，她却没理会。",
    "cloud_cover": "她借着低云掩住身形，绕开了远处的视线。",
    "wait_cloud": "晴空下，远处也能看清她。她等到云层低垂才露面。",
    "reserved": "她换上高领长袖的外套，扣好衣襟才露面。",
    "open_view": "她照常前行，远处也能望见她的身影。",
    "appear": "她走到开阔处，朝远处的观测点挥了挥手。",
    "panorama": "她迎着远处的镜头舒展开双臂，让整片城区都能看清她的全貌。",
    "screen": "她扬起一道厚厚的尘幕，隔断了远处的视线。",
    "disable_outlook": "她把这片区域的观测设施尽数摧毁，最后一处监控画面也熄灭了。",
    "conceal": "她借着遮挡，避开了行人的视线。",
    "ordinary": "她照常走进了行人的视野。",
    "expressive": "她朝行人望去，毫不掩饰脸上的神情。",
    "full": "她大大方方地站到了行人面前，让人看清她的全貌。",
}
_RESULT = {
    "承受住了作用力": "它撑住了。",
    "局部坍落": "受力的地方塌下去了一块。",
    "交涉结束": "双方的交谈到此为止。",
    "达成协商": "双方商量妥了。",
    "提出异议": "对方却有不同的意见。",
    "接受安排": "对方同意了她的安排。",
    "反抗": "对方不肯退让。",
    "放弃抵抗": "对方终于不再坚持。",
    "撤离": "对方转身离开了。",
    "对方中止交涉并离开": "对方没再谈下去，转身走了。",
    "回应友善": "行人友好地回应了她。",
    "人群退避": "行人往后退去。",
}


def _verb(item):
    facts = item["facts"]
    if facts.get("section_name") and item["reason"] == "scale":
        return "observe"
    if facts.get("surface"):
        return "surface"
    response = facts.get("response")
    if facts.get("contact_side") == "foot":
        return "toe"
    if response == "避让":
        return "spare"
    if response == "惜景":
        return "admire" if item["action"] == "leave" else "delicate"
    if response == "略过" and item["action"] == "leave":
        return "familiar"
    return item["reason"] if item["reason"] in ("scale", "terrain") else item["action"]


_GROUND = {
    "spare": "经过{landmark}时，", "leave": "经过{landmark}时，",
    "admire": "经过{landmark}时，", "familiar": "经过{landmark}时，",
    "scale": "经过{landmark}时，", "terrain": "经过{landmark}时，",
    "delicate": "面对{landmark}，", "touch": "面对{landmark}，",
    "blocked": "面对{landmark}，", "use": "面对{landmark}，",
    "expand": "面对{landmark}，", "toe": "面对{landmark}，",
}


def describe(item):
    text = item.get("description") or _DEFAULT[_verb(item)]
    facts = item["facts"]
    if "posture_before" in facts:
        text = ("她俯下身来。" if facts["posture"] == "bent" else "她直起身来。") + text
    name = subject_name(item)
    if item.get("brief_pass"):
        return item["brief_pass"]
    if item["axis"] == 0 and not item.get("continued") and name not in text:
        lead = _GROUND.get(_verb(item))
        if lead:
            text = lead.replace("{landmark}", name) + text
    text += _RESULT.get(item.get("reaction"), "")
    if facts.get("connection_lost"):
        text += "桥上的路也断了。"
    elif item.get("interrupted"):
        text += "她已经找不到能再下手的地方了。"
    return text


def subject_name(item):
    """报告里用于指代当前对象的称呼，不泄漏沙盒过程名。"""
    if item.get("subject"):
        return item["subject"]
    landmark = item.get("report_landmark")
    if landmark and landmark.get("name"):
        return landmark["name"]
    facts = item["facts"]
    if item["axis"] == 1:
        return "远处的观测点" if facts.get("regional") else "行人"
    if item["axis"] == 2:
        return "行人"
    return "眼前的物体"


# 现场形制与资源地标共用的属性线索。
_KIND_WORDS = (
    ("桥梁", ("桥", "跨江", "跨河", "跨海", "立交")),
    ("水域", ("水库", "河道", "大坝", "太湖", "海湾")),
    ("坡地", ("山峰", "山顶", "山脊", "山崖", "峡谷", "金顶", "岩壁", "石柱", "泰山", "峨眉山", "秦岭")),
    ("车站", ("车站", "航站", "候车", "站台", "铁路", "枢纽", "机场", "跑道")),
    ("街区", ("园区", "广场", "剧院", "街区", "公园", "街道", "小区", "城区", "城市群",
              "集群", "中心", "球场", "足球场", "篮球场")),
    ("塔楼", ("塔", "碑", "太空针", "尖塔")),
    ("楼房", ("楼", "大厦", "房屋", "住宅", "公寓", "宫殿", "布达拉宫", "大佛", "雕像", "广场")),
    ("车辆", ("汽车", "卡车", "轿车", "SUV", "公交", "列车", "747", "辽宁舰")),
    ("货箱", ("货箱", "集装箱")),
)
_KIND_GROUP = {
    "桥梁": "设施", "车辆": "设施", "货箱": "设施",
    "楼房": "建筑", "塔楼": "建筑", "车站": "建筑",
    "街区": "区域", "坡地": "地形", "水域": "地形",
    "消防栓": "设施", "路灯": "设施",
}
_FEATURE_WORDS = {
    "景致": ("花坛", "花店", "喷泉", "钟楼", "尖塔", "花园", "公园", "树", "山峰", "山脊",
             "山崖", "峡谷", "金顶", "岛", "沙洲", "礁石", "石柱", "湖畔", "大佛", "冰雪",
             "穹顶", "歌剧院", "泰姬陵", "斜塔", "金字塔", "斗兽场", "太空针", "自由女神",
             "故宫", "布达拉宫", "黄鹤楼", "大雁塔", "太湖", "滩"),
    "民生": ("消防栓", "公交站", "桥梁", "车站", "航站", "枢纽", "住宅", "供电", "医院",
             "学校", "铁路", "地铁", "机场", "大坝", "高速", "快速路", "公路", "跑道",
             "立交", "自建房", "砖混", "小区", "广场", "会展"),
    "日常": ("货箱", "护栏", "长椅", "篮球", "路灯", "车库", "办公", "商业", "街区", "园区",
             "城区", "岩块", "卵石", "浅滩", "岩壁", "公寓", "物流", "城市群", "列车",
             "SUV", "波音", "辽宁舰"),
}


def _kind_of(name):
    for kind, words in _KIND_WORDS:
        if any(word in name for word in words):
            return kind
    return "物件"


def _features_of(name):
    return {feature for feature, words in _FEATURE_WORDS.items()
            if any(word in name for word in words)}


def translate_landmark(item, candidates, damaged, position, is_damaged=False):
    """按尺寸与属性近似，从已选地标资源里挑换算参照。

    独特地标只由同址唯一归属进入（见 ``axis_explore._reconcile``），这里只从
    常见地标里挑，结果不用于现场称呼。
    """
    facts = item["facts"]
    size = facts.get("size", 0.)
    dimension = facts.get("dimension")
    if not is_valid_landmark_size(size) or dimension not in ("vertical", "horizontal"):
        return None
    want_kind = category(item["label"])
    want_group = _KIND_GROUP.get(want_kind, "")
    want_group = _KIND_GROUP.get(_kind_of(item["label"]), want_group)
    want_feature = facts.get("feature")
    matches = []
    for lm in candidates:
        if (lm.dimension != dimension or lm.frequency != "common"
                or not is_valid_landmark_size(lm.size)
                or (is_damaged and is_indestructible(lm))):
            continue
        ratio = max(lm.size / size, size / lm.size)
        if ratio > 3.:
            continue
        got_kind = _kind_of(lm.name)
        got_group = _KIND_GROUP.get(got_kind, "")
        kind_gap = bool(want_group and got_group and want_group != got_group)
        features = _features_of(lm.name)
        feature_gap = bool(want_feature and features and want_feature not in features)
        # 常见地标只是尺寸与属性的假设性参照，不要求她就面对同址对象。
        matches.append(((kind_gap, feature_gap, round(abs(log(ratio)), 4), lm.name), lm))
    if not matches:
        return None
    return asdict(min(matches, key=lambda m: m[0])[1])


_MARK = re.compile(r"\[([a-e]):(\d+):([^\]]*)\]")
_SUMMARY = re.compile(r"\s*\[summary:[^\]]*\]")
_B_MARK = re.compile(r"\[b:(\d+):[^\]]*\]")
# CSV 条目的姿势标记：1 站立、4 俯身蹲跪；与当前沙盒姿势对应。
_POSTURE_MARKS = {"standing": (1,), "bent": (4,)}


def _render_csv_text(text, name, nick):
    """把 CSV 条目渲染成报告正文：展开类型标记、替换占位符。"""
    text = _MARK.sub(
        lambda m: "" if m.group(3).strip().upper() == "MARK" else m.group(3), text)
    text = _SUMMARY.sub("", text)
    return text.replace("{name}", name).replace("{nick}", nick or name).strip()


def _csv_entries(catalog, size_cat, lanes, blocked, rules):
    """展平已选描述风格的 CSV 条目，保留现成的坐标与姿势属性。"""
    if not lanes:
        return []
    entries = []
    for cat, matrix in (getattr(catalog, "quips", None) or {}).items():
        if not isinstance(matrix, dict):
            continue
        size_hit = cat == size_cat
        for quip_list in matrix.values():
            for quip in quip_list or ():
                if not isinstance(quip, dict):
                    continue
                text = str(quip.get("text") or "")
                if not text.strip() or contains_blocked_word(text, blocked):
                    continue
                style = quip.get("style", "")
                if style not in lanes:
                    continue
                verbs = rules.get(style, {}).get(quip.get("summary", ""))
                if not isinstance(verbs, list) or not verbs or not size_hit:
                    continue
                entries.append(dict(
                    text=text, style=style, verbs=verbs, rating=quip.get("rating", "general"),
                    applicable=quip.get("axis_applicable"),
                    marks={int(n) for n in _B_MARK.findall(text)},
                    weight=lanes.get(style, 0.)))
    return entries


_RELEASE_SCALE = 2.0


def _release_probability(credit):
    """累积步进越多，尝试释放一条 CSV 描述的概率越高。"""
    return 1.0 - exp(-credit / _RELEASE_SCALE)


def _csv_choice(entries, item, rng):
    """按坐标邻域与姿势标记选 CSV 条目；资源属性不齐时按能匹配的匹配。"""
    coords = tuple(item.get("coordinates") or ())
    coords += (0.,) * max(0, 3 - len(coords))
    want = set(_POSTURE_MARKS.get(item["facts"].get("posture"), ()))
    scored = []
    verb = _verb(item)
    for entry in entries:
        dist = axis_pool_distance(coords, entry["applicable"])
        marks = entry["marks"]
        pose_hit = bool(want & marks)
        pose_conflict = bool(marks) and bool(want) and not pose_hit
        if pose_conflict or dist > AXIS_POOL_RADIUS or verb not in entry["verbs"]:
            continue
        tier = pose_hit
        score = dist - 0.25 * entry["weight"]
        scored.append(((tier, round(score, 4)), entry))
    if not scored:
        return None
    best_tier = max(key[0] for key, _ in scored)
    top = sorted((s for s in scored if s[0][0] == best_tier),
                 key=lambda s: s[0][1])[:8]
    base = top[0][0][1]
    weights = [max(0.01, base - entry[0][1] + 0.4) for entry in top]
    return rng.choices(top, weights=weights, k=1)[0][1]


def snapshot_narrative(records, rulings, position, catalog, styles, name, request_id,
                       size_cat=None, nick=""):
    if not records:
        return
    blocked = catalog.settings.get("blocked_words", [])
    common = [lm for lm in catalog.merged_landmarks
              if lm.frequency == "common" and is_valid_landmark_size(lm.size)
              and not contains_blocked_word(lm.name, blocked)]
    identified = {a["key"]: a["report_landmark"] for a in records if "report_landmark" in a}
    damaged = {a["key"] for a in records if a["durability_after"] < a["durability_before"]}
    if styles is None:
        styles = getattr(catalog, "selected_quip_styles", ())
    lanes = {}
    pools = {}
    rules = {}
    notes = []
    if styles:
        repo = catalog.quip_repo
        registers = repo.load_style_registers(styles)
        lanes = {style: weight for style, weight in build_quip_lanes(position, registers)
                 if weight > 0}
        for style in lanes:
            meta = repo.load_meta(style)
            pool = meta.get("scene_descriptions")
            if isinstance(meta.get("scene_csv"), dict):
                rules[style] = meta["scene_csv"]
            note_pool = meta.get("scene_notes")
            if not isinstance(note_pool, dict):
                note_pool = {}
            for verb, lines in note_pool.items():
                if not isinstance(lines, list):
                    continue
                for line in lines:
                    if isinstance(line, str) and line.strip() and not contains_blocked_word(line, blocked):
                        notes.append(dict(text=line, style=style, verbs=[verb], marks=set(),
                                          applicable=None, weight=lanes[style], rating="general"))
            if isinstance(pool, dict):
                pools[style] = pool, lanes[style]
    csv_entries = _csv_entries(catalog, size_cat, lanes, blocked, rules) + notes
    used = set()
    released = False
    previous_pass = ""
    previous_key = None
    reserved = False
    for index, item in enumerate(records):
        key = item["key"]
        if item["axis"] == 0:
            if key == previous_key:
                item["continued"] = True
            lm = identified.get(key)
            if lm:
                item["report_landmark"] = lm
                item["subject"] = lm["name"]
            else:
                label = item["label"]
                item["subject"] = "眼前的物体" if label == "物件" else label
                facts = item["facts"]
                if facts.get("size") and (facts.get("dimension") == "vertical" or facts.get("section_name")):
                    extent = "高约 " if facts["dimension"] == "vertical" else "横跨约 "
                    item["subject"] = extent + format_size(facts["size"]) + "的" + item["subject"]
                item["reference"] = translate_landmark(item, common, damaged, position, key in damaged)
        previous_key = key
        verb = _verb(item)
        rng = Random(f"narrative/{request_id}/{item['tick']}")
        choices = []
        for style, (pool, weight) in pools.items():
            lines = pool.get(verb)
            if not isinstance(lines, list):
                continue
            for line in lines:
                if not isinstance(line, str) or not line.strip():
                    continue
                if contains_blocked_word(line, blocked):
                    continue
                choices.append((style, line, weight))
        if choices:
            fresh = [c for c in choices if c[1] not in used] or choices
            style, line, _ = rng.choices(fresh, weights=[c[2] for c in fresh])[0]
            used.add(line)
            item["quip_style"] = style
            target = "它" if item.get("continued") else subject_name(item)
            item["description"] = line.replace("{landmark}", target).replace("{name}", name)
        else:
            item["description"] = _DEFAULT[verb].replace("{landmark}", subject_name(item))
        if verb == "reserved":
            if reserved and not choices:
                item["description"] = "到了下一处观测点，她仍把衣襟扣得严严实实。"
            reserved = True
        if verb == "surface" and not choices:
            target = subject_name(item)
            item["description"] = rng.choice([
                f"她沿着{target}走了过去。", f"她从{target}旁经过。"])
        if verb == "familiar" and not choices and "posture_before" not in item["facts"]:
            target = subject_name(item)
            if previous_pass:
                item["brief_pass"] = ("下一处" + target if previous_pass == target else target) + "，她也只看了一眼。"
            previous_pass = target
        else:
            previous_pass = ""
        # 每份报告只展开一次旁注。
        if csv_entries and not released and rng.random() < _release_probability(index + 1):
            entry = _csv_choice(csv_entries, item, rng)
            if entry:
                item["csv_description"] = _render_csv_text(
                    entry["text"], name, nick).replace("{landmark}", subject_name(item))
                item["description_style"] = entry["style"]
                item["description_rating"] = entry["rating"]
                released = True
