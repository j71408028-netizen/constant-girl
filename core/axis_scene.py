"""一维连续遭遇。场景、内部偏移和逐轴观测分别演进，状态可直接存为 JSON。"""

from math import isfinite
from random import Random

from core.axis_model import axis_level
from core.shallow_layer import exposure_observed


ZONE_LENGTH = 240
OBJECT_LIMIT = 6
MAX_STRIDE = 80.


def category(name):
    """名称只提供环境类别线索，不用地址编码推断当地设施。"""
    for kind, words in (
        ("桥梁", ("桥", "跨江", "跨河")),
        ("水域", ("水库", "河道", "大坝")),
        ("坡地", ("山峰", "山顶", "山脊")),
        ("车站", ("车站", "航站楼")),
        ("街区", ("园区", "广场", "剧院", "街区", "公园", "街道")),
        ("楼房", ("楼", "大厦", "房屋", "住宅")),
        ("塔楼", ("塔", "碑")),
        ("车辆", ("汽车", "卡车", "轿车")),
        ("货箱", ("货箱", "集装箱")),
    ):
        if any(word in name for word in words):
            return kind
    return "物件"


def minimum_object_size(mind):
    """用一成掌长近似指宽，更小的物件只参与环境遮挡。"""
    return mind.palm / 10


def update_offset(offset, depth, feedback):
    return max(-.35, min(.35, .75 * offset + .12 * (depth + .5 * feedback)))


# 每组为同类环境的备选实例，尺寸以米计，横向取局部跨度。
_CITY = {
    0: (("vertical", .5, 1.3, ("路旁货箱", "路边花坛", "消防栓")),
        ("vertical", 8, 26, ("沿街楼房", "街边商铺"))),
    50: (("vertical", 3, 9, ("公交站棚", "花店雨棚", "路灯")),
         ("vertical", 12, 45, ("沿街楼房", "临街办公楼"))),
    150: (("vertical", 12, 35, ("沿街楼房", "立体车库")),
          ("vertical", 50, 125, ("临街办公楼", "彩窗钟楼"))),
    300: (("vertical", 12, 35, ("沿街楼房", "立体车库")),
          ("vertical", 60, 180, ("办公高楼", "彩窗钟楼"))),
}
_DISTRICTS = {
    1000: (("vertical", 80, 320, ("办公高楼", "玻璃尖塔")),
           ("horizontal", 45, 260, ("街区一角", "花园一角")),
           ("horizontal", 70, 800, ("园区一角", "铁路枢纽一侧"))),
    10000: (("horizontal", 250, 3500, ("住宅街区", "商业街区")),
            ("horizontal", 600, 6500, ("工业园区", "供电园区")),
            ("horizontal", 900, 14000, ("城区组团", "湖畔花园城区"))),
}


# 现场可辨认的用途和外观，与资源的稀有度、是否具名无关。
_FEATURES = {
    "日常": ("路旁货箱", "沿街楼房", "路灯", "立体车库", "办公高楼", "商业街区", "岩块",
           "街边商铺", "临街办公楼", "街区一角", "园区一角", "城区组团", "岸边卵石", "岩壁", "浅滩"),
    "景致": ("路边花坛", "花店雨棚", "彩窗钟楼", "玻璃尖塔", "花园一角", "湖畔花园城区", "水中岛屿",
           "石柱", "山崖", "山峰", "山脊", "浅滩礁石", "沙洲一角", "沙洲"),
    "民生": ("消防栓", "公交站棚", "桥梁", "车站", "铁路枢纽一侧", "住宅街区", "供电园区", "工业园区"),
}


def contact_level(tendency, options, response):
    level = choose_level(0, tendency, options)
    if response == "避让":
        return 1
    if response == "惜景":
        return min(level, 2)
    if response == "略过":
        return max(1, level - 1)
    return level


def _approach(obj, facts, tendency, mind):
    feature = obj.get("feature") or next((k for k, names in _FEATURES.items() if obj["kind"] in names), None)
    if feature:
        facts["feature"] = feature
    if obj["occupied"]:
        return
    if feature == "民生" and choose_level(2, tendency[2], [1, 2, 3, 4]) <= 2:
        return "避让"
    if feature == "景致" and mind.care >= .5:
        return "惜景"
    if feature == "日常" and mind.persistence < .5:
        return "略过"


def _band(height):
    return max(h for h in (*_CITY, *_DISTRICTS) if h <= max(0., height))


def _surroundings(rng, kinds, street, band, minimum, mind):
    def sample(dimension, lo, hi, names):
        if mind and (band >= 1000 or not street):
            hi = min(hi, mind.reach if dimension == "vertical" else mind.palm)
        lo = max(lo, minimum)
        if lo <= hi:
            yield dict(kind=rng.choice(names), size=rng.uniform(lo, hi),
                       dimension=dimension, basis="环境生成")

    if street:
        for spec in (_CITY[band] if band in _CITY else _DISTRICTS[band]):
            yield from sample(*spec)
        if 150 <= band < 1000 and mind:
            # 街区中另留一座够得着的高楼，避免整区只有低层建筑可接触。
            top = min(260., mind.reach)
            yield from sample("vertical", top * .8, top, ("办公高楼", "玻璃尖塔"))
    if "坡地" in kinds:
        if band < 1000:
            yield dict(kind="坡面", size=rng.randint(10, 32), dimension="vertical", basis="地形")
        if band < 300:
            yield from sample("vertical", 1, 18, ("岩块", "石柱"))
        elif band < 10000:
            yield from sample("vertical", 35, 650, ("岩壁", "山崖"))
        else:
            yield from sample("vertical", 700, 4800, ("山峰", "山脊"))
    if "水域" in kinds:
        if band < 300:
            yield from sample("horizontal", .2, 18, ("岸边卵石", "浅滩礁石"))
        elif band < 10000:
            yield from sample("horizontal", 20, 750, ("浅滩", "沙洲一角"))
        else:
            yield from sample("horizontal", 600, 9000, ("沙洲", "水中岛屿"))


def _section(spec, seed):
    """实例尺寸只来自当地配置。稳定分流，不消耗角色的行动随机序列。"""
    if not isinstance(spec, dict) or not isinstance(spec.get("groups"), list):
        return None
    title = spec.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    rng = Random(seed)
    objects = []
    for row in spec["groups"]:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
            continue
        bounds = row.get("meters")
        dimension = row.get("dimension", "vertical")
        if not isinstance(bounds, list) or len(bounds) != 2 or dimension not in ("vertical", "horizontal"):
            continue
        lo, hi = (_num(n, 0.) for n in bounds)
        if not 0 < lo <= hi:
            continue
        feature = row.get("feature")
        objects.append(dict(kind=row["name"], size=rng.uniform(lo, hi), dimension=dimension,
                            feature=feature if isinstance(feature, str) and feature in _FEATURES else None,
                            surface=row.get("surface") is True, basis="环境生成"))
        if len(objects) >= OBJECT_LIMIT:
            break
    if objects:
        return dict(title=title.strip(), objects=objects, activity=_num(spec.get("activity"), .5, 0., 1.))


def _choose_section(environment, seed, height, mind):
    main = _section(environment, seed)
    if not main:
        return None
    alt = environment.get("alternative")
    quiet = _section(alt, seed + 1)
    if not quiet or not mind:
        return main
    width = _num(alt.get("width_m"), 0.)
    # 用两成身高近似通行宽度。开阔带容纳不下时，无法靠转向避开两侧。
    availability = _num(alt.get("availability"), 1., 0., 1.)
    if width < height * .2 or Random(f"opening/{seed}").random() >= availability:
        return main

    def exposure(section):
        built = sum(min(1., obj["size"] / max(height * .2, 1.))
                    for obj in section["objects"] if obj["dimension"] == "vertical")
        # 稀疏地带也可能有更容易被她施力的小建筑。
        reachable = sum(not obj.get("surface") and minimum_object_size(mind) <= obj["size"]
                        <= (mind.reach if obj["dimension"] == "vertical" else mind.palm)
                        for obj in section["objects"])
        targets = sum(not obj.get("surface") for obj in section["objects"])
        return .5 * section["activity"] + .5 * built / OBJECT_LIMIT + .25 * mind.contact * reachable / max(1, targets)

    gain = exposure(main) - exposure(quiet)
    # 绕行有机会成本，顾及周围且能明显减少干扰时才转向。
    if gain > 0 and mind.care * gain > .28:
        quiet["turned_from"] = main["title"]
        return quiet
    return main


def build_zone(place, number, seed, clues, minimum=0., *, objects_only=False, height=0., mind=None, environment=None):
    rng = Random(seed)
    zone_id = f"{seed:x}/{number}"
    kinds = sorted({c["kind"] for c in clues})
    section = None if objects_only else _choose_section(environment, seed, height, mind)
    objects = []
    for clue in clues:
        if section and (section.get("turned_from") or not clue.get("local")):
            continue
        if number or clue["kind"] in ("坡地", "水域", "街区"):
            continue
        objects.append(dict(clue, basis="当地线索"))
    street = any(k in kinds for k in ("楼房", "街区", "车站", "桥梁", "车辆"))
    street = street or any(c["kind"] == "塔楼" and c["size"] >= 100 for c in clues)
    band = _band(height)
    if not section and band >= 1000 and not objects_only:
        objects = [o for o in objects if o.get("local") and o["size"] >= minimum
                   and o["kind"] not in ("货箱", "车辆")
                   and (o["kind"] not in ("楼房", "塔楼") or o["size"] >= 80)]
    if section:
        if section.get("turned_from"):
            zone_id += "/turn"
        # 连续地表只取一处代表性跨度，避免每块地面各占一次行动。
        surfaces = [o for o in section["objects"] if o.get("surface")]
        if surfaces:
            focus = Random(f"surface/{seed}").choice(surfaces)
            for obj in surfaces:
                obj["background"] = obj is not focus
        objects.extend(section["objects"])
        street = Random(f"public/{seed}").random() < section["activity"]
    elif not objects_only:
        objects.extend(_surroundings(rng, kinds, street, band, minimum, mind))
    rng.shuffle(objects)
    if not section and band >= 1000 and mind and not objects_only:
        def priority(obj):
            reach = mind.reach if obj["dimension"] == "vertical" else mind.palm
            return (obj["size"] > reach, obj["basis"] == "当地线索")

        # 留出区段内的环境对象，避免同类线索填满行程。
        objects.sort(key=priority)
        objects = objects[:OBJECT_LIMIT]
        rng.shuffle(objects)
    # 线索按种类及尺度归并。区内只展开一段行程。
    if not section and len(objects) > OBJECT_LIMIT:
        objects.sort(key=lambda obj: obj["size"] < minimum)
    objects = objects[:OBJECT_LIMIT]
    length = ZONE_LENGTH
    if not section and "水域" in kinds and not any(o["kind"] == "桥梁" for o in objects):
        length = 115
    if band >= 1000 and not objects_only:
        length = max(length, height * 2)
    for index, obj in enumerate(objects):
        x = (index + 1) * length / (len(objects) + 1)
        obj.update(key=f"{zone_id}/object/{index}", x=x, durability=1.,
                   angles=rng.randint(2, 4), occupied=False, done=False, turns=0)
    agents = []
    public = not objects_only and (street or (band < 1000 or not number) and any(
        c.get("visible") or c.get("crossing") for c in clues))
    if section:
        public = street
    if public and band < 1000:
        for role in ("路上行人", "附近行人"):
            crossing = role == "路上行人"
            if crossing and band >= 300:
                continue
            if not street and not any(c.get("crossing" if crossing else "visible") for c in clues):
                continue
            agents.append(dict(key=f"{zone_id}/{role}", kind=role, crossing=crossing,
                               x=rng.uniform(16, length * .7), speed=-rng.uniform(.6, 1.6),
                               request=crossing, pressure=0, surrendered=False, gone=False))
    return dict(section=section["title"] if section else "", turned_from=section.get("turned_from", "") if section else "",
                id=zone_id, place=place, seed=seed, number=number, x=0., length=length, kinds=kinds,
                band=band, outlook=bool(public and band >= 1000),
                objects=objects, agents=agents, seen=[], pending=None, retry=None)


def _attention_floor(zone, height, mind):
    """以区内可操作的建筑为参照，小物件仍参与视线和通行。"""
    if zone.get("section"):
        # 只比较行进方向上一个观察窗口内的对象，超出可操作范围的轮廓仍可见。
        distance = max(MAX_STRIDE, height)
        sizes = [o["size"] for o in zone["objects"]
                 if not o["done"] and not o.get("background") and 0 <= o["x"] - zone["x"] <= distance
                 and (o.get("surface") or o["size"] <= (mind.reach if o["dimension"] == "vertical" else mind.palm))]
        return min(height * .2, max(sizes, default=0.) * .65)
    if not 150 <= height < 1000:
        return 0.
    tallest = max((o["size"] for o in zone["objects"]
                   if o["basis"] == "环境生成" and o["dimension"] == "vertical"
                   and o["kind"] in ("办公高楼", "玻璃尖塔", "彩窗钟楼", "临街办公楼")
                   and o["size"] <= mind.reach), default=0.)
    return min(height * .2, tallest * .55)


def _noticed(obj, zone, attention):
    if (obj["size"] >= attention or obj["key"] == zone.get("retry")
            or obj.get("occupied") or obj.get("basis") == "地形"):
        return True
    # 同一对象只抽一次，走近、重载或分次探索不重掷。
    return Random("attention/" + obj["key"]).random() < (obj["size"] / attention) ** 2


def relations(zone, height, minimum=0., attention=0.):
    """沿行进区间投影视线、遮挡和通行。"""
    x = zone["x"]
    ahead = [o for o in zone["objects"] if not o["done"] and not o.get("background")
             and o["x"] >= x and o["size"] >= minimum
             and _noticed(o, zone, attention)]
    stride = height if zone.get("band", 0) >= 1000 else max(12., min(MAX_STRIDE, height))
    end = min(zone["length"], x + stride, ahead[0]["x"] if ahead else zone["length"])
    crowd, crossing, blocked = [], [], []
    if zone.get("outlook"):
        crowd.append(zone["id"] + "/outlook")
    for person in zone["agents"]:
        if person["gone"]:
            continue
        px = person["x"]
        if person["crossing"] and x <= px <= end and person["request"]:
            crossing.append(person["key"])
        if abs(px - x) > min(240., height * 3):
            continue
        for obj in zone["objects"]:
            if obj["dimension"] != "vertical" or not min(x, px) < obj["x"] < max(x, px):
                continue
            ray = 1.6 + (.8 * height - 1.6) * (obj["x"] - px) / (x - px)
            if obj["size"] * obj["durability"] > ray:
                blocked.append(obj["key"])
                break
        else:
            crowd.append(person["key"])
    facts = dict(x=x, end=end, visible=crowd, crossing=crossing, blockers=blocked)
    if zone.get("band", 0) >= 1000:
        facts["regional"] = True
    return facts, ahead


def choose_level(axis, tendency, options):
    low, mid, high = (.33, .5, .70) if axis == 1 else (.38, .5, .64)
    wanted = 1 if tendency < low else 2 if tendency < mid else 3 if tendency < high else 4
    return max(options[0], min(options[-1], wanted))


def observe_level(coords, axis, level, options, height):
    """可行集被截断的一侧不给出超出证据的方向。"""
    result = list(coords)
    if len(options) < 2:
        return result
    current = exposure_observed(coords[axis], height) if axis == 1 else coords[axis]
    if (level == options[0] and current <= level) or (level == options[-1] and current >= level):
        return result
    floor = exposure_observed(0., height) if axis == 1 else 0.
    goal = max(0., (level - floor) * 4.5 / (4.5 - floor))
    result[axis] += .2 * (goal - result[axis])
    return result


def contact(obj, level, roll):
    obj["turns"] += 1
    if level <= 2:
        obj["done"] = True
        return ("leave" if level == 1 else "touch"), "", 0.
    if roll < .2 and not obj["occupied"]:
        obj["done"] = obj["turns"] >= 2
        return "blocked", "受阻", -1.
    continuing = obj["occupied"]
    obj["occupied"] = True
    if not obj.get("protected") and roll < (.65 if level == 4 else .42):
        obj["angles"] = max(0, obj["angles"] - (2 if level == 4 else 1))
        obj["durability"] = max(0., obj["durability"] - .5)
        reaction, feedback = "局部坍落", -1.
    else:
        reaction, feedback = "承受住了作用力", .55
    obj["done"] = not obj["angles"] or not obj["durability"] or continuing
    return ("expand" if level == 4 else "use"), reaction, feedback


def negotiate(person, level, roll):
    if person["surrendered"]:
        person.update(request=False, surrendered=False)
        reaction, feedback = "交涉结束", 0.
    elif level == 1:
        person["request"] = False
        reaction, feedback = "达成协商", 0.
    elif level == 2:
        if roll < .45:
            person["pressure"] += 1
            reaction, feedback = "提出异议", -.65
        else:
            person["request"] = False
            reaction, feedback = "接受安排", .35
    else:
        person["pressure"] += 1
        if roll < max(.08, .55 - .12 * person["pressure"]):
            reaction, feedback = "反抗", -1.
        elif roll < .85:
            person["surrendered"] = True
            reaction, feedback = "放弃抵抗", .65
        else:
            person.update(gone=True, request=False)
            reaction, feedback = "撤离", -.5
    if person["pressure"] >= 3 and person["request"] and not person["surrendered"]:
        person.update(gone=True, request=False)
        reaction, feedback = "对方中止交涉并离开", -.5
    return ("consult", "arrange", "pressure", "ignore")[level - 1], reaction, feedback


def _regional_exposure(zone, facts, group, level, tendency):
    if level >= 3:
        return "appear" if level == 3 else "panorama"
    if tendency[1] >= .5:
        return "open_view"
    if zone["band"] < 10000:
        facts["weather"] = "晴" if zone["seed"] % 2 else "阴"
        if facts["weather"] == "晴":
            return "wait_cloud"
        return "cloud_cover" if level == 1 else "reserved"

    zone["outlook"] = False
    # 只有兼具主动施力和支配倾向时，才直接破坏本区的观测设施。
    if choose_level(0, tendency[0], [1, 2, 3]) >= 3 and choose_level(2, tendency[2], [1, 2, 3, 4]) >= 3:
        facts["durability"] = 1.
        group["durability"] = 0.
        return "disable_outlook"
    return "screen"


def encounter(zone, facts, ahead, tendency, previous, unlocked, height, mind, tick):
    """每次仅结算一项选择。没有遭遇时只推进位置。"""
    people = {p["key"]: p for p in zone["agents"]}
    visible = set(facts["visible"])
    fresh = visible.difference(zone["seen"])
    zone["seen"] = sorted(visible.intersection(zone["seen"]))
    pending = zone["pending"] or next(iter(facts["crossing"]), None)
    retry = zone["retry"]
    if pending and not retry:
        person = people[pending]
        options = [1, 2, 3, 4] if person["request"] else [1, 2, 3]
        level = choose_level(2, tendency[2], options)
        facts.update(request=person["request"], surrendered=person["surrendered"])
        action, reaction, feedback = negotiate(person, level, reaction_roll(zone.get("reaction_seed", zone["seed"]), tick))
        zone["pending"] = pending if person["request"] else None
        if not zone["pending"] and level >= 2:
            zone["x"] = facts["end"]
        return 2, person, options, level, action, reaction, feedback
    if fresh and not retry:
        zone["seen"] = sorted(visible)
        options = [2]
        regional = zone.get("outlook")
        if regional:
            options.insert(0, 1)
        elif axis_level(exposure_observed(0., height)) == 1:
            for x in range(int(zone["x"]) + 1, int(facts["end"]) + 1):
                view, _ = relations(dict(zone, x=x), height)
                if not view["visible"] and view["blockers"]:
                    facts["cover"] = x
                    options.insert(0, 1)
                    break
        if unlocked:
            options.append(3)
            if previous[1] >= 3:
                options.append(4)
        level = choose_level(1, tendency[1], options)
        if regional:
            group = dict(key=facts["visible"][0], kind="远处的观测点")
            action = _regional_exposure(zone, facts, group, level, tendency)
            if action in ("wait_cloud", "cloud_cover"):
                zone["outlook"] = False
            return 1, group, options, level, action, "", 0.
        if level == 1:
            zone["x"] = facts["cover"]
        reaction, feedback = "", 0.
        if level >= 2 and unlocked:
            friendly = reaction_roll(zone.get("reaction_seed", zone["seed"]), tick) < .5
            reaction, feedback = ("回应友善", .5) if friendly else ("人群退避", -.5)
            if feedback < 0:
                for key in visible:
                    people[key]["speed"] = abs(people[key]["speed"])
        group = dict(key=",".join(sorted(visible)), kind="视线中的行人")
        action = ("conceal", "ordinary", "expressive", "full")[level - 1]
        return 1, group, options, level, action, reaction, feedback
    zone["x"] = facts["end"]
    if not ahead or ahead[0]["x"] != zone["x"]:
        return None
    obj = ahead[0]
    facts.update(angles=obj["angles"], occupied=obj["occupied"], size=obj["size"],
                 dimension=obj["dimension"], basis=obj["basis"], local=obj.get("local", False),
                 durability=obj["durability"])
    reach = mind.reach if obj["dimension"] == "vertical" else mind.palm
    if obj.get("surface"):
        facts["surface"] = True
    if obj["size"] > reach or obj["basis"] == "地形" or obj.get("surface"):
        obj["done"] = True
        zone["retry"] = None
        return 0, obj, [], 0, "leave", "", 0.
    options = [1, 2, 3, 4] if obj["occupied"] else [1, 2, 3]
    response = _approach(obj, facts, tendency, mind)
    if response:
        facts["response"] = response
    pose = facts.get("posture", "standing")
    # 垂手高度按肩高减去臂长估计，横向地物按地面处理。
    low = obj["dimension"] == "horizontal" or obj["size"] < .8 * height - mind.reach
    if low and pose == "standing" and facts.get("cooldown"):
        options = [1, 2]
    level = contact_level(tendency[0], options, response)
    if not facts.get("cooldown"):
        if low and (level >= 3 or response == "惜景"):
            pose = "bent"
        elif level == 1 or not low:
            pose = "standing"
    if level > 1:
        facts["contact_side"] = "foot" if low and pose == "standing" else "hand"
    facts["posture"] = pose
    action, reaction, feedback = contact(obj, level, reaction_roll(zone.get("reaction_seed", zone["seed"]), tick))
    if obj["kind"] == "桥梁" and not obj["durability"]:
        zone["length"] = zone["x"]
        facts["connection_lost"] = True
    if action == "blocked" and mind.persistence < .7:
        obj["done"] = True
    zone["retry"] = None if obj["done"] else obj["key"]
    return 0, obj, options, level, action, reaction, feedback


def reaction_roll(seed, tick):
    return Random(f"{seed}/{tick}").random()


def _num(value, default, lo=None, hi=None):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not isfinite(number):
        return default
    if lo is not None:
        number = max(lo, number)
    if hi is not None:
        number = min(hi, number)
    return number


def _int(value, default, lo=None, hi=None):
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if lo is not None:
        number = max(lo, number)
    if hi is not None:
        number = min(hi, number)
    return number


def _clean_objects(raw_objects, zone_id, length, damage):
    """逐件补齐对象字段，并按历史损坏记录压低耐久，避免损坏对象复生。"""
    objects, seen_keys = [], set()
    if not isinstance(raw_objects, list):
        return objects
    for index, item in enumerate(raw_objects):
        if not isinstance(item, dict):
            continue
        obj = dict(item)
        key = item.get("key")
        obj["key"] = key if isinstance(key, str) and key and key not in seen_keys \
            else f"{zone_id}/object/{index}"
        seen_keys.add(obj["key"])
        obj["kind"] = item.get("kind") if isinstance(item.get("kind"), str) else "物件"
        obj["size"] = _num(item.get("size"), 1., 0.)
        obj["dimension"] = item.get("dimension") if item.get("dimension") in ("vertical", "horizontal") else "vertical"
        obj["basis"] = item.get("basis") if isinstance(item.get("basis"), str) else "现场"
        obj["x"] = _num(item.get("x"), 0., 0., length)
        durability = _num(item.get("durability"), 1., 0., 1.)
        angles = _int(item.get("angles"), 1, 0)
        if obj["key"] in damage:
            durability = min(durability, damage[obj["key"]])
        if durability < 1.:
            damage[obj["key"]] = min(damage.get(obj["key"], 1.), durability)
        obj["durability"] = durability
        obj["angles"] = angles
        obj["occupied"] = bool(item.get("occupied", False))
        obj["done"] = bool(item.get("done", False)) or durability <= 0. or angles <= 0
        obj["turns"] = _int(item.get("turns"), 0, 0)
        objects.append(obj)
    return objects


def _clean_agents(raw_agents, zone_id):
    agents, seen_keys = [], set()
    if not isinstance(raw_agents, list):
        return agents
    for index, item in enumerate(raw_agents):
        if not isinstance(item, dict):
            continue
        person = dict(item)
        key = item.get("key")
        person["key"] = key if isinstance(key, str) and key and key not in seen_keys \
            else f"{zone_id}/agent/{index}"
        seen_keys.add(person["key"])
        person["kind"] = item.get("kind") if isinstance(item.get("kind"), str) else "行人"
        person["x"] = _num(item.get("x"), 0.)
        person["speed"] = _num(item.get("speed"), 0.)
        person["pressure"] = _int(item.get("pressure"), 0, 0)
        person["crossing"] = bool(item.get("crossing", False))
        person["request"] = bool(item.get("request", False))
        person["surrendered"] = bool(item.get("surrendered", False))
        person["gone"] = bool(item.get("gone", False))
        agents.append(person)
    return agents


def sanitize_scene(saved):
    """把存档里的现场数据清洗成可继续结算的结构，不修改入参。"""
    if not isinstance(saved, dict) or not saved:
        return dict(tick=0, posture="standing", cooldown=0, offsets=[0.] * 3, previous=[0] * 3, zones={}, damage={})
    raw_damage = saved.get("damage")
    damage = {}
    if isinstance(raw_damage, dict):
        for key, value in raw_damage.items():
            if isinstance(key, str) and key:
                durability = _num(value, None, 0., 1.)
                if durability is not None:
                    damage[key] = durability
    raw_zones = saved.get("zones")
    zones = {}
    if isinstance(raw_zones, dict):
        for raw_place, item in raw_zones.items():
            if not isinstance(raw_place, str) or not isinstance(item, dict):
                continue
            number = _int(item.get("number"), 0, 0)
            seed = _int(item.get("seed"), 0, 0)
            zone_id = item.get("id")
            if not isinstance(zone_id, str) or not zone_id:
                zone_id = f"{seed:x}/{number}"
            length = _num(item.get("length"), 240., 1.)
            objects = _clean_objects(item.get("objects"), zone_id, length, damage)
            agents = _clean_agents(item.get("agents"), zone_id)
            people = {p["key"]: p for p in agents}
            active_keys = {o["key"] for o in objects if not o["done"]}
            pending = item.get("pending")
            retry = item.get("retry")
            raw_kinds = item.get("kinds")
            raw_seen = item.get("seen")
            zones[raw_place] = dict(
                item, id=zone_id, place=raw_place, seed=seed, number=number,
                x=_num(item.get("x"), 0., 0., length), length=length,
                kinds=[k for k in raw_kinds if isinstance(k, str)] if isinstance(raw_kinds, list) else [],
                objects=objects, agents=agents,
                seen=[k for k in raw_seen if isinstance(k, str)] if isinstance(raw_seen, list) else [],
                pending=pending if isinstance(pending, str) and pending in people and not people[pending]["gone"] else None,
                retry=retry if isinstance(retry, str) and retry in active_keys else None)
    raw_offsets, raw_previous = saved.get("offsets"), saved.get("previous")
    return dict(
        tick=_int(saved.get("tick"), 0, 0),
        posture="bent" if saved.get("posture") == "bent" else "standing",
        cooldown=_int(saved.get("cooldown"), 0, 0, 2),
        offsets=[_num(raw_offsets[i], 0., -.35, .35) if isinstance(raw_offsets, (list, tuple)) and i < len(raw_offsets) else 0.
                 for i in range(3)],
        previous=[_int(raw_previous[i], 0, 0, 4) if isinstance(raw_previous, (list, tuple)) and i < len(raw_previous) else 0
                  for i in range(3)],
        zones=zones, damage=damage)


def _nearby(zone, height, tick, minimum=0.):
    """按行动结束时的位置累计连续停留，跨址或离开范围会中断。"""
    nearby = []
    if zone["number"]:
        return nearby
    for obj in zone["objects"]:
        if (not obj.get("local") or obj["basis"] != "当地线索" or not obj["durability"]
                or obj["size"] < minimum or abs(obj["x"] - zone["x"]) > min(80., height)):
            continue
        previous = obj.get("near_tick")
        count = _int(obj.get("near_count"), 0, 0) if previous == tick - 1 else 0
        obj.update(near_tick=tick, near_count=count + 1)
        if count >= 2:
            nearby.append({k: obj[k] for k in ("key", "kind", "dimension", "size", "near_count")})
    return nearby


def explore(saved, place, clues, mind, depth, coords, height, limit, unlocked, seed, *, objects_only=False, environment=None):
    """以行动次数为预算推进当前地址。未用完的现场与其它地址的现场一同返回。"""
    state = sanitize_scene(saved)
    zones = state["zones"]
    damage = state["damage"]
    records, changes = [], []
    base = (mind.contact, 1 - mind.restraint, 1 - mind.care)
    offsets, previous = state["offsets"], state["previous"]
    stop = "no_target"
    if not (clues or environment) or limit <= 0:
        return state, records, changes, stop
    minimum = minimum_object_size(mind)
    if place in zones and zones[place].get("band", 0) != _band(height):
        old = zones[place]
        if not (old.get("section") and (old["pending"] or old["retry"]) and not objects_only):
            old.update(x=old["length"], pending=None, retry=None)
    if objects_only and place in zones:
        zone = zones[place]
        zone.update(agents=[], seen=[], pending=None, outlook=False)
        zone["objects"] = [o for o in zone["objects"] if o.get("local") and o["basis"] == "当地线索"]
    # 240 米区间最小步幅 12 米，另留一次跨区和两次相遇的余量。
    for _ in range(limit * 24):
        zone = zones.get(place)
        if not zone or (zone["x"] >= zone["length"] and not zone["pending"] and not zone["retry"]):
            number = zone["number"] + 1 if zone else 0
            layout = "layout" if environment else seed
            zone_seed = Random(f"{layout}/{place}/{number}").getrandbits(63)
            zone = zones[place] = build_zone(
                place, number, zone_seed, clues, minimum, objects_only=objects_only, height=height, mind=mind,
                environment=environment)
            if zone.get("section"):
                zone["reaction_seed"] = Random(f"{seed}/{place}/{number}").getrandbits(63)
                zone["announce"] = not records or records[-1]["facts"].get("section_name") != zone["section"]
            for obj in zone["objects"]:
                if obj["key"] in damage:
                    obj["durability"] = min(obj["durability"], damage[obj["key"]])
                    obj["done"] = obj["done"] or obj["durability"] <= 0.
            changes.append(dict(zone=zone["id"], tick=state["tick"], seed=zone_seed,
                                kinds=zone["kinds"], length=zone["length"]))
            if zone.get("section"):
                changes[-1].update(section=zone["section"], turned_from=zone["turned_from"])
        if not (zone["objects"] or zone["agents"] or zone.get("outlook") or zone["seen"]):
            break
        state["tick"] += 1
        for p in zone["agents"]:
            if p["key"] != zone["pending"] and not p["gone"]:
                p["x"] += p["speed"]
        facts, ahead = relations(zone, height, minimum, _attention_floor(zone, height, mind))
        if zone["retry"] and (not ahead or ahead[0]["key"] != zone["retry"]):
            zone["retry"] = None
        facts.update(posture=state["posture"], cooldown=state["cooldown"])
        facts["people"] = [[p["key"], p["x"], p["speed"]] for p in zone["agents"] if not p["gone"]]
        retry = zone["retry"]
        tendency = [max(0., min(1., b + d)) for b, d in zip(base, offsets)]
        result = encounter(zone, facts, ahead, tendency, previous, unlocked, height, mind, state["tick"])
        nearby = _nearby(zone, height, state["tick"], minimum)
        if result is None:
            if not zone["objects"] and not zone["agents"]:
                zone["x"] = zone["length"]
            continue
        # 只按已结算的行动计步，空走、换区和重载都不消耗冷却。
        if facts["posture"] != state["posture"]:
            facts["posture_before"] = state["posture"]
            state.update(posture=facts["posture"], cooldown=2)
        else:
            state["cooldown"] = max(0, state["cooldown"] - 1)
        if zone.get("section"):
            facts["section_name"] = zone["section"]
        if zone.pop("announce", False):
            facts.update(section=zone["section"], turned_from=zone["turned_from"])
        if nearby:
            facts["nearby"] = nearby
        axis, obj, options, level, action, reaction, feedback = result
        before = list(coords)
        coords = observe_level(coords, axis, level, options, height)
        prior = previous[axis]
        transition = "forced"
        offset = offsets[axis]
        if len(options) > 1:
            transition = ("start" if not prior else "up" if level > prior else
                          "down" if level < prior else "hold")
            offsets[axis] = update_offset(offset, depth, feedback)
        if options:
            previous[axis] = level
        after = obj.get("durability", 1.)
        if after < facts.get("durability", 1.):
            state["damage"][obj["key"]] = after
        reason = "choice" if options else "terrain" if facts.get("basis") == "地形" or facts.get("surface") else "scale"
        records.append(dict(tick=len(records), time=state["tick"], zone=zone["id"],
                            zone_number=zone["number"], seed=zone.get("reaction_seed", zone["seed"]), key=obj["key"],
                            basis=zone["kinds"],
                            label=obj["kind"], facts=facts, x_after=zone["x"], action=action,
                            reason=reason, retry=bool(retry and not facts.get("occupied")),
                            axis=axis, level=level, options=options, transition=transition,
                            tendency=tendency[axis], offset_before=offset, offset_after=offsets[axis],
                            reaction=reaction, feedback=feedback, before=before, coordinates=coords,
                            durability_before=facts.get("durability", 1.), durability_after=after,
                            interrupted=axis == 0 and (not after or not obj["angles"])))
        if len(records) == limit:
            stop = "budget"
            break
        stop = "exhausted"
    return state, records, changes, stop
