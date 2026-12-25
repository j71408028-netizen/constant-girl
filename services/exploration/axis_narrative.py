"""三轴行动结算后的指代与成文。只把选中的结果写入凭据。"""

from dataclasses import asdict
from random import Random

from core.address_model import canonical_key
from core.axis_scene import category
from core.logic.text import contains_blocked_word
from core.models import Landmark, is_indestructible
from services.exploration.arbiter import build_quip_lanes


_DEFAULT = {
    "spare": "她想到这里还有人要用，便小心地绕了过去。",
    "admire": "她停下来细看了一会儿，没舍得碰。",
    "delicate": "她怕弄坏眼前的景致，只用指尖轻轻碰了一下。",
    "familiar": "这样的东西她见得多了，只扫了一眼就走了。",
    "toe": "她用脚尖轻轻碰了一下，随即移开了脚。",
    "scale": "她比量了一下，发现自己没法挪动它，便没有伸手。",
    "terrain": "她顺着坡势走了过去。",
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


def describe(item):
    text = item.get("description") or _DEFAULT[_verb(item)]
    facts = item["facts"]
    if "posture_before" in facts:
        text = ("她俯下身来。" if facts["posture"] == "bent" else "她直起身来。") + text
    text += _RESULT.get(item.get("reaction"), "")
    if item["facts"].get("connection_lost"):
        text += "桥上的路也断了。"
    elif item.get("interrupted"):
        text += "她已经找不到能再下手的地方了。"
    return text


_LOCAL_NAMES = {
    "沿街楼房": "街边的一栋楼", "路旁货箱": "路旁的货箱", "路边矮桩": "路边的矮桩",
    "坡面": "一段山坡", "桥梁": "一座桥", "车站": "附近的车站", "楼房": "一栋楼房",
    "塔楼": "一座塔楼", "车辆": "一辆车", "货箱": "一只货箱", "物件": "路上的一件物品",
}


def _common(item, candidates, damaged):
    facts = item["facts"]
    label = item["label"]
    kind = {"沿街楼房": "楼房", "路旁货箱": "货箱", "路边矮桩": "矮桩",
            "坡面": "坡地"}.get(label, label)
    matches = []
    for lm in candidates:
        if lm.dimension != facts["dimension"] or (damaged and is_indestructible(lm)):
            continue
        delta = abs(lm.size - facts["size"])
        if delta > .05 * facts["size"]:
            continue
        if kind == "物件":
            if delta or facts["basis"] != "当地线索":
                continue
        elif category(lm.name) != kind and kind not in lm.name:
            continue
        matches.append((delta, lm.name, lm))
    if matches:
        return asdict(min(matches, key=lambda m: m[:2])[2])
    # 无合适的资源条目时，仅按现场形制构造常见实例，不登记地址或耐久。
    return asdict(Landmark(_LOCAL_NAMES.get(label, label), facts["size"], facts["dimension"], "common"))


def snapshot_narrative(records, rulings, position, catalog, styles, name, request_id):
    if not records:
        return
    common = [r.cand["landmark"] for r in rulings
              if r.cand["landmark"].frequency == "common" and not r.cand.get("address_uncertain")
              and (not r.addr or canonical_key(r.addr) == canonical_key(position))]
    identified = {a["key"]: a["report_landmark"] for a in records if "report_landmark" in a}
    damaged = {a["key"] for a in records if a["durability_after"] < a["durability_before"]}
    if styles is None:
        styles = getattr(catalog, "selected_quip_styles", ())
    pools = {}
    if styles:
        repo = catalog.quip_repo
        registers = repo.load_style_registers(styles)
        for style, weight in build_quip_lanes(position, registers):
            pool = repo.load_meta(style).get("scene_descriptions")
            if isinstance(pool, dict) and weight > 0:
                pools[style] = pool, weight
    blocked = catalog.settings.get("blocked_words", [])
    used = set()
    for item in records:
        key = item["key"]
        if item["axis"] == 0:
            if key not in identified:
                identified[key] = _common(item, common, key in damaged)
            item["report_landmark"] = identified[key]
        verb = _verb(item)
        choices = []
        for style, (pool, weight) in pools.items():
            lines = pool.get(verb)
            if not isinstance(lines, list):
                continue
            for line in lines:
                if not isinstance(line, str) or not line.strip() or contains_blocked_word(line, blocked):
                    continue
                choices.append((style, line, weight))
        if choices:
            rng = Random(f"narrative/{request_id}/{item['tick']}")
            fresh = [c for c in choices if c[1] not in used] or choices
            style, line, _ = rng.choices(fresh, weights=[c[2] for c in fresh])[0]
            used.add(line)
            item["quip_style"] = style
            target = item.get("report_landmark", {}).get("name", "行人")
            item["description"] = line.replace("{landmark}", target).replace("{name}", name)
        else:
            item["description"] = _DEFAULT[verb]
