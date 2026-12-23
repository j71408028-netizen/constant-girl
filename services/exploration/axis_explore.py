"""新轨的世界快照、行动结算与可重放凭据。"""

from copy import deepcopy
from dataclasses import asdict, dataclass
from math import ceil
from random import Random

from core.address_model import canonical_key, depth_of, distance_interval_m, world_of
from core.axis_action import Mind
from core.axis_model import AxisState
from core.axis_scene import category, explore
from core.logic import get_comparisons, get_size_category
from core.logic.text import contains_blocked_word
from core.models import Landmark, durability_of, is_indestructible, is_valid_landmark_size
from core.shallow_layer import exposure_unlock_prob, traits_from_personality, effective_action_point_cost
from services.axis_track import axis_projection
from services.exposure_lock import ExposureLockState
from services.exploration.quips import comparison_lines


WORLD_SWITCH_AP = 125


def move_cost(distance_meters, height):
    return max(1, ceil(0.05 * distance_meters / max(0.01, height)))


def travel_quote(state, decision):
    """返回单段名义费用，无法按所选方式到达时返回 None。"""
    target = decision.get("address")
    if not target or not world_of(target):
        return None
    kind = decision.get("kind", "address")
    if kind == "world":
        return WORLD_SWITCH_AP if world_of(state.position) != world_of(target) else None
    if kind != "address":
        return None
    if not state.position:
        return 0
    interval = distance_interval_m(state.position, target)
    return move_cost(interval[1], state.height) if interval is not None else None


def estimate_cost(personality, nominal):
    return effective_action_point_cost(traits_from_personality(personality), nominal)


@dataclass(frozen=True)
class ExplorationBudget:
    attempts: int
    nominal_ap: int

    @classmethod
    def quote(cls, settings, paid=True):
        attempts = max(0, int(settings.get("comparison_count", 5)))
        return cls(attempts, 5 * attempts if paid else 0)

    def estimate(self, personality):
        """按内置耐受规则预估，实际扣费仍由状态服务的行为钩子决定。"""
        return estimate_cost(personality, self.nominal_ap)


def _mind(core, runtime):
    parts = core["body_parts"]
    traits = runtime.traits.clamped()
    c, e, r = runtime.params.baseline
    return Mind(
        parts.get("手掌长度", core["height"] * .1),
        parts.get("臂长", core["height"] * .4),
        (traits.tolerance + (c / 4.5 if c is not None else .5)) / 2,
        (traits.public_restraint + (1 - e / 4.5 if e is not None else .5)) / 2,
        (traits.interpersonal_need + (1 - r / 4.5 if r is not None else .5)) / 2,
        max(0., min(1., .5 + core["personality_obj"].explore_depth)))


def _local_clues(rulings, position, addresses, social):
    clues = {}
    for r in rulings:
        lm = r.cand["landmark"]
        if r.cand.get("address_uncertain"):
            continue
        local = bool(r.addr and canonical_key(r.addr) == canonical_key(position))
        if position and not r.addr:
            continue
        kind = category(lm.name) if r.addr else "物件"
        key = (kind, lm.size, lm.dimension, local)
        clue = clues.setdefault(key, dict(kind=kind, size=lm.size, dimension=lm.dimension,
                                           local=local))
        if is_indestructible(lm):
            clue["protected"] = True
        if social:
            facts = social.get(addresses.durability_key(lm), {})
            clue["visible"] = clue.get("visible", False) or facts.get("visible") is True
            clue["crossing"] = clue.get("crossing", False) or facts.get("occupied") is True
    return [clues[k] for k in sorted(clues)]


def _reconcile(item, rulings, position, addresses, core, settings, durability, locations):
    """仅在初始区域的同址线索能唯一解释实际破坏时归账。"""
    facts = item["facts"]
    if (depth_of(position) < 3 or item["zone_number"] or facts.get("basis") != "当地线索"
            or not facts.get("local") or item["label"] == "物件"):
        return
    matches = {}
    for r in rulings:
        lm = r.cand["landmark"]
        if (not r.addr or canonical_key(r.addr) != canonical_key(position)
                or category(lm.name) != item["label"] or lm.dimension != facts["dimension"]
                or abs(lm.size - facts["size"]) > .05 * facts["size"]):
            continue
        matches[addresses.durability_key(lm)] = lm
    if len(matches) != 1:
        return
    key, lm = next(iter(matches.items()))
    if lm.frequency != "unique" or is_indestructible(lm):
        return
    prior = durability_of(durability, key, lm)
    if prior <= 0 or (locations.get(key) and canonical_key(locations[key]) != canonical_key(position)):
        return
    loss = item["durability_before"] - item["durability_after"]
    durability[key] = max(0., prior - loss)
    locations[key] = position
    item["landmark_damage"] = dict(key=key, before=prior, after=durability[key])
    comparisons = get_comparisons([lm], core["body_parts"], limit=1,
                                  selected_parts=settings.get("selected_parts"),
                                  blocked_words=settings.get("blocked_words", []))
    if comparisons:
        item["comparison"] = dict(comparisons[0], landmark=asdict(lm), address=position)


def settle(catalog, addresses, arbiter, core, runtime, request_id, social=None, *, budget=None):
    """地址仲裁只提供环境线索，测量和具名归属在行动后处理。"""
    height = core["height"]
    settings = catalog.settings
    budget = budget or ExplorationBudget.quote(settings)
    blocked = settings.get("blocked_words") or []
    landmarks = [lm for lm in catalog.merged_landmarks if is_valid_landmark_size(lm.size)
                 and not contains_blocked_word(lm.name, blocked)]
    landmarks.sort(key=lambda lm: (lm.address or "", category(lm.name), lm.size, lm.dimension))
    durability = dict(core["landmark_durability"])
    locations = dict(core["landmark_addresses"])
    # 已耗损的具名地标仍可提供当地背景，不能由它决定整段行程是否可走。
    plan = arbiter.arbitrate(
        [{"landmark": lm} for lm in landmarks], core["position"], height, {},
        profile=core.get("spatial_profile"), world_only=True, limit=max(1, len(landmarks)))
    if plan["stuck"]:
        return {"stuck": plan["stuck"]}
    position = plan["position"] or core["position"]
    clues = _local_clues(plan["chosen"], position, addresses, social)
    lock = ExposureLockState.from_event_log(runtime.event_log)
    mind = _mind(core, runtime)
    place = str(canonical_key(position) or "local")
    scene, records, changes, stop = explore(
        core.get("axis_scene"), place, clues, mind, runtime.params.rhc.alpha_a,
        runtime.state.coordinates, height, budget.attempts, lock.unlocked, request_id)
    for item in records:
        if item["durability_after"] < item["durability_before"]:
            _reconcile(item, plan["chosen"], position, addresses, core, settings, durability, locations)
    coords = tuple(records[-1]["coordinates"]) if records else runtime.state.coordinates
    batch = dict(source="exploration", version=3, request_id=request_id,
                 budget=asdict(budget), stop=stop, zones=changes, time=scene["tick"],
                 header={k: deepcopy(core[k]) for k in ("name", "original_height", "body_parts",
                                              "intro_visible", "will_status") if k in core},
                 world_setting=settings.get("world_setting", "appear"),
                 position=position if records else core["position"],
                 actions=records, coordinates=list(coords),
                 height=height, action_points=runtime.action_points)
    if not lock.unlocked and any(a["axis"] == 1 for a in records):
        probability = exposure_unlock_prob(mind.restraint, lock.attempts)
        roll = Random(f"lock/{request_id}").random()
        batch["exposure_lock"] = dict(attempts=lock.attempts, probability=probability,
                                      roll=roll, unlocked=roll < probability)
    return dict(batch=batch, landmark_durability=durability, landmark_addresses=locations,
                axis_scene=scene, axis_runtime=runtime.with_event(AxisState(coords), batch))


_SUMMARY = {"take": "抬起了目标。", "blocked": "尝试抬起目标，目标未移动。",
            "leave": "未触碰目标，随后离开。", "show": "主动现身。",
            "conceal": "避开视线。", "yield": "主动让行。", "pass": "继续前行。"}


_SUMMARY.update(touch="她与它短暂接触。", use="她试着借它施力。", expand="她继续扩大了占用范围。",
                consult="她停下来和对方商量。", arrange="她替对方作了安排。",
                pressure="她施加压力，等候对方答复。", ignore="她无视对方的通行诉求。",
                ordinary="她照常现身。", expressive="她主动向人群表达情绪。",
                full="她继续主动展露自己。")


def present(core, batch):
    """从已结算的凭据派生报告，不读取描述池。"""
    slots, comparisons = [], []
    for item in batch["actions"]:
        raw = item.get("comparison")
        part = size = comparison = ""
        if raw:
            comp = {**raw, "landmark": Landmark(**raw["landmark"])}
            comparisons.append(comp)
            part = comp["part"]
            size, comparison = comparison_lines(comp, batch["height"])
        text = _SUMMARY[item["action"]]
        if item.get("reaction"):
            text += item["reaction"] + "。"
        if item.get("facts", {}).get("connection_lost"):
            text += "桥上的通路中断了。"
        if item.get("interrupted"):
            text += "可接触的位置已被封住。"
        coords = tuple(item["coordinates"])
        c, r = axis_projection(coords)
        slots.append(dict(part=part, size_str=size, compare_text=comparison,
                          quip_text=text, quip_style="",
                          rating="general", intrusion=c, destruction=r, coord=(c, r),
                          step=0., environment_factor=None, casualty_increase=0.,
                          axis_coordinates=coords, event_type=item["action"],
                          axis_coordinates_before=tuple(item["before"])))
    c, r = axis_projection(batch["coordinates"])
    return dict(core, axis_batch=batch, comparisons=comparisons, quip_results=slots, total_casualties=0.,
                curr_intrusion=c, curr_destruction=r, position=batch["position"],
                size_cat=get_size_category(core["height"]), stuck=None)
