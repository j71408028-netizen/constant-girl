"""新轨的世界快照、行动结算与可重放凭据。"""

from copy import deepcopy
from dataclasses import asdict, dataclass
from random import Random
from math import ceil

from core.address_model import distance_interval_m, world_of

from core.axis_action import Mind, Target, run_exploration, observe
from core.axis_model import AxisState
from core.logic import get_comparisons, get_size_category
from core.models import Landmark, durability_of, is_indestructible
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


def settle(catalog, addresses, arbiter, core, runtime, request_id, social=None, *, budget=None):
    """只在世界快照上结算。社会事实由宿主按地标键显式提供。"""
    height = core["height"]
    settings = catalog.settings
    budget = budget or ExplorationBudget.quote(settings)
    limit = budget.attempts
    candidates = get_comparisons(
        catalog.merged_landmarks, core["body_parts"], limit=max(100, limit * 8),
        selected_parts=settings.get("selected_parts"),
        blocked_words=settings.get("blocked_words", []))
    # 同一地标可匹配多个部位，保留最合身的一次，避免挤掉其它目标。
    unique_candidates = {}
    for candidate in candidates:
        unique_candidates.setdefault(addresses.durability_key(candidate["landmark"]), candidate)
    durability = dict(core["landmark_durability"])
    locations = dict(core["landmark_addresses"])
    plan = arbiter.arbitrate(
        list(unique_candidates.values()), core["position"], height, durability,
        profile=core.get("spatial_profile"), world_only=True, limit=max(4, limit),
        skip_base_prob=core["personality_obj"].skip_base_prob)
    if plan["stuck"]:
        return {"stuck": plan["stuck"]}

    targets = {}
    comparisons = {}
    for ruling in plan["chosen"]:
        comp = ruling.cand
        lm = comp["landmark"]
        key = addresses.durability_key(lm)
        if key in targets:
            continue
        facts = (social or {}).get(key, {})
        unique = lm.frequency == "unique"
        targets[key] = Target(
            key, lm.size, lm.dimension == "vertical",
            durability_of(durability, key, lm) if unique else 1.,
            unique and not is_indestructible(lm),
            facts.get("visible") is True, facts.get("occupied") is True)
        comparisons[key] = {**comp, "landmark": asdict(lm), "address": ruling.addr}

    lock = ExposureLockState.from_event_log(runtime.event_log)
    mind = _mind(core, runtime)
    run = run_exploration(targets.values(), mind, limit, request_id, lock.unlocked)
    actions = run.actions
    records = []
    coords = runtime.state.coordinates
    for tick, action in enumerate(actions):
        t = action.target
        comp = comparisons[t.key]
        if comp["landmark"]["frequency"] == "unique":
            if comp["address"]:
                locations[t.key] = comp["address"]
            if t.destructible or t.key in durability:
                durability[t.key] = action.after
        before = coords
        coords = observe(coords, action)
        records.append(dict(tick=tick, key=t.key, comparison=comp,
                            action=action.kind, reason=action.reason, retry=action.retry,
                            candidates=action.candidates, score=action.score,
                            axis=action.axis, sign=action.sign,
                            before=list(before), coordinates=list(coords),
                            durability_before=t.durability, durability_after=action.after))
    batch = dict(source="exploration", version=2, request_id=request_id,
                 budget=asdict(budget),
                 stop=run.stop, remaining=run.remaining, targets=len(targets),
                 header={k: deepcopy(core[k]) for k in ("name", "original_height", "body_parts",
                                              "intro_visible", "will_status") if k in core},
                 world_setting=settings.get("world_setting", "appear"),
                 position=plan["position"] if records else core["position"],
                 actions=records, coordinates=list(coords),
                 height=height, action_points=runtime.action_points)
    # 本轮权限在唤醒时冻结。公开行动结束后只按公开事实尝试一次解锁。
    if not lock.unlocked and any(a.axis == 1 for a in actions):
        probability = exposure_unlock_prob(mind.restraint, lock.attempts)
        roll = Random(f"lock/{request_id}").random()
        batch["exposure_lock"] = dict(attempts=lock.attempts, probability=probability,
                                      roll=roll, unlocked=roll < probability)
    return dict(batch=batch, landmark_durability=durability, landmark_addresses=locations,
                axis_runtime=runtime.with_event(AxisState(coords), batch))


_SUMMARY = {"take": "抬起了目标。", "blocked": "尝试抬起目标，目标未移动。",
            "leave": "未触碰目标，随后离开。", "show": "主动现身。",
            "conceal": "避开视线。", "yield": "主动让行。", "pass": "继续前行。"}


def present(core, batch):
    """从已结算的凭据派生报告，不读取描述池。"""
    slots, comparisons = [], []
    for item in batch["actions"]:
        raw = item["comparison"]
        comp = {**raw, "landmark": Landmark(**raw["landmark"])}
        comparisons.append(comp)
        size, comparison = comparison_lines(comp, batch["height"])
        coords = tuple(item["coordinates"])
        c, r = axis_projection(coords)
        slots.append(dict(part=comp["part"], size_str=size, compare_text=comparison,
                          quip_text=_SUMMARY[item["action"]], quip_style="",
                          rating="general", intrusion=c, destruction=r, coord=(c, r),
                          step=0., environment_factor=None, casualty_increase=0.,
                          axis_coordinates=coords, event_type=item["action"],
                          axis_coordinates_before=tuple(item["before"])))
    c, r = axis_projection(batch["coordinates"])
    return dict(core, axis_batch=batch, comparisons=comparisons, quip_results=slots, total_casualties=0.,
                curr_intrusion=c, curr_destruction=r, position=batch["position"],
                size_cat=get_size_category(core["height"]), stuck=None)
