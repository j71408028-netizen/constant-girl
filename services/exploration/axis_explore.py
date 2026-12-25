"""新轨的世界快照、行动结算与可重放凭据。"""

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass
from math import ceil
from random import Random

from core.address_model import REL_INSIDE, REL_SAME, relate
from core.address_model import canonical_key, depth_of, distance_interval_m, parse_full, world_of
from core.axis_action import Mind
from core.axis_model import AxisState
from core.axis_scene import category, explore, minimum_object_size
from core.logic import get_size_category
from core.logic.sizing import MAX_CATEGORY_HEIGHT
from core.logic.text import contains_blocked_word
from core.models import Landmark, durability_of, is_indestructible, is_valid_landmark_size
from core.shallow_layer import exposure_unlock_prob, traits_from_personality, effective_action_point_cost
from services.axis_track import axis_projection
from services.exposure_lock import ExposureLockState
from services.exploration.quips import comparison_lines
from services.exploration.axis_narrative import describe, snapshot_narrative
from services.exploration.axis_measurements import (
    attach_measurements, measurement_lines, measurement_narration, measurements,
    scale_measurements,
)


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
        if lm.scene_kind == "reference" or r.cand.get("address_uncertain"):
            continue
        local = bool(r.addr and canonical_key(r.addr) == canonical_key(position))
        if position and not r.addr:
            continue
        kind = lm.scene_kind or (category(lm.name) if r.addr else "物件")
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


def _identify(label, facts, rulings, position, addresses, durability, locations):
    """仅接受能由同址线索唯一辨认的在场地标。"""
    if depth_of(position) < 3 or label == "物件":
        return None
    matches = {}
    for r in rulings:
        lm = r.cand["landmark"]
        if (r.cand.get("address_uncertain") or not r.addr or canonical_key(r.addr) != canonical_key(position)
                or (lm.scene_kind or category(lm.name)) != label or lm.dimension != facts["dimension"]
                or abs(lm.size - facts["size"]) > .05 * facts["size"]):
            continue
        matches[addresses.durability_key(lm)] = lm
    if len(matches) != 1:
        return
    key, lm = next(iter(matches.items()))
    if lm.frequency != "unique":
        return
    prior = durability_of(durability, key, lm)
    if prior <= 0 or (locations.get(key) and canonical_key(locations[key]) != canonical_key(position)):
        return
    return key, lm


def _reconcile(records, rulings, position, addresses, durability, locations):
    encounters = {}
    for item in records:
        facts = item["facts"]
        if item["zone_number"]:
            continue
        # 仅目视辨认不增加接触测量，也不改变地标耐久。
        if (item["action"] == "leave" and facts.get("section_name")
                and facts.get("basis") == "当地线索" and facts.get("local")):
            seen = _identify(item["label"], facts, rulings, position, addresses, durability, locations)
            if seen:
                item["report_landmark"] = asdict(seen[1])
        if (item["action"] in ("touch", "blocked", "use", "expand")
                and facts.get("basis") == "当地线索" and facts.get("local")):
            match = _identify(item["label"], facts, rulings, position, addresses, durability, locations)
            if match:
                key, lm = match
                item["report_landmark"] = asdict(lm)
                loss = item["durability_before"] - item["durability_after"]
                if loss > 0 and not is_indestructible(lm):
                    prior = durability_of(durability, key, lm)
                    durability[key] = max(0., prior - loss)
                    locations[key] = position
                    item["landmark_damage"] = dict(key=key, before=prior, after=durability[key])
                if key not in encounters or loss > 0 or encounters[key][2] == "nearby":
                    encounters[key] = item, lm, "contact"
        for obj in facts.get("nearby", ()):
            match = _identify(obj["kind"], obj, rulings, position, addresses, durability, locations)
            if match:
                key, lm = match
                encounters.setdefault(key, (item, lm, "nearby"))
    return encounters.values()


def _birth_position(addresses, landmarks, request_id, giantess_id=""):
    """新角色尚无位置时，随机落在地标密集的地址，而不是每次锚定同一处。"""
    resolve = getattr(addresses, "address_ex", None)
    exact = Counter()
    for lm in landmarks:
        addr = resolve(lm)[0] if resolve is not None else (lm.address or "")
        if addr:
            exact[addr] += 1
    if not exact:
        return ""
    region = Counter()
    for addr in exact:
        parsed = parse_full(addr)
        key = (parsed.world, parsed.regions[:2]) if parsed else ("", ())
        region[key] += exact[addr]
    scored = []
    for addr, count in exact.items():
        parsed = parse_full(addr)
        key = (parsed.world, parsed.regions[:2]) if parsed else ("", ())
        scored.append((2 * count + region[key], addr))
    peak = max(score for score, _ in scored)
    dense = sorted(addr for score, addr in scored if score >= peak * .75)
    return Random(f"birth/{giantess_id}/{request_id}").choice(dense)


def _environment(catalog, position):
    """同址优先，其次继承父级。同级定义有争议时退回上层。"""
    if not position or not parse_full(position):
        return None
    matches = {}
    for bundle in getattr(catalog, "environments", ()):
        templates = bundle.get("templates")
        mapping = bundle.get("environments")
        if not isinstance(mapping, dict) or not isinstance(templates, dict):
            continue
        for address, key in mapping.items():
            if not parse_full(address) or not isinstance(key, str):
                continue
            definition = templates.get(key)
            if not isinstance(definition, dict):
                continue
            link = relate(position, address)
            if link.chunk_ok and link.kind in (REL_SAME, REL_INSIDE):
                matches.setdefault(depth_of(address), []).append(definition)
    for depth in sorted(matches, reverse=True):
        options = matches[depth]
        if all(option == options[0] for option in options):
            return options[0]
    return None


def settle(catalog, addresses, arbiter, core, runtime, request_id, social=None, *, budget=None,
           selected_quip_styles=None):
    """地址仲裁只提供环境线索，测量和具名归属在行动后处理。"""
    height = core["height"]
    settings = catalog.settings
    budget = budget or ExplorationBudget.quote(settings)
    blocked = settings.get("blocked_words") or []
    landmarks = [lm for lm in catalog.merged_landmarks if is_valid_landmark_size(lm.size)
                 and not contains_blocked_word(lm.name, blocked)]
    landmarks.sort(key=lambda lm: (lm.address or "", category(lm.name), lm.size, lm.dimension))
    extreme = height > MAX_CATEGORY_HEIGHT
    mind = _mind(core, runtime)
    references = []
    scene_landmarks = [lm for lm in landmarks if lm.scene_kind != "reference"]
    only_references = bool(landmarks) and not scene_landmarks
    if extreme or only_references:
        references = scale_measurements(core, settings, landmarks, budget.attempts)
        # 无地址的天体、距离等仅用于换算，不参与落点选择。
        scene_landmarks = [lm for lm in scene_landmarks if lm.address and lm.size >= minimum_object_size(mind)]
    landmarks = scene_landmarks
    durability = dict(core["landmark_durability"])
    locations = dict(core["landmark_addresses"])
    # 已耗损的具名地标仍可提供当地背景，不能由它决定整段行程是否可走。
    birth = (_birth_position(addresses, landmarks, request_id, core.get("giantess_id", ""))
             if not core["position"] else "")
    plan = arbiter.arbitrate(
        [{"landmark": lm} for lm in landmarks], birth or core["position"], height, {},
        profile=core.get("spatial_profile"), world_only=True, limit=max(1, len(landmarks)))
    if plan["stuck"]:
        return {"stuck": plan["stuck"]}
    position = plan["position"] or core["position"]
    clues = _local_clues(plan["chosen"], position, addresses, social)
    lock = ExposureLockState.from_event_log(runtime.event_log)
    if extreme:
        clues = [c for c in clues if c["local"]]
    place = str(canonical_key(position) or "local")
    scene, records, changes, stop = explore(
        core.get("axis_scene"), place, clues, mind, runtime.params.rhc.alpha_a,
        runtime.state.coordinates, height, budget.attempts, lock.unlocked, request_id,
        objects_only=extreme, environment=None if extreme or only_references else _environment(catalog, position))
    encounters = _reconcile(records, plan["chosen"], position, addresses, durability, locations)
    if not extreme:
        snapshot_narrative(records, plan["chosen"], position, catalog, selected_quip_styles,
                           core["name"], request_id, size_cat=get_size_category(height), nick=core.get("nick", ""))
    attach_measurements(records, encounters, plan["chosen"], position, core, settings,
                        include_reference=not extreme)
    coords = tuple(records[-1]["coordinates"]) if records else runtime.state.coordinates
    batch = dict(source="exploration", version=3, request_id=request_id,
                 budget=asdict(budget), stop=stop, zones=changes, time=scene["tick"],
                 header={k: deepcopy(core[k]) for k in ("name", "original_height", "body_parts",
                                              "intro_visible", "will_status") if k in core},
                 world_setting=settings.get("world_setting", "appear"),
                 position=position if records else core["position"],
                 actions=records, coordinates=list(coords),
                 height=height, action_points=runtime.action_points)
    if extreme or (only_references and not records):
        batch["scale_measurements"] = references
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


def present(core, batch):
    """从已结算的凭据派生报告，不读取描述池。"""
    slots, comparisons = [], []

    def render_rows(raw_rows):
        rows, notes = [], []
        for raw in raw_rows:
            comp = {**raw, "landmark": Landmark(**raw["landmark"])}
            comparisons.append(comp)
            if "source" in raw:
                size, comparison = measurement_lines(comp)
                notes.append(measurement_narration(comp))
            else:
                size, comparison = comparison_lines(comp, batch["height"])
            rows.append(dict(part=comp["part"], size_str=size, compare_text=comparison))
        return rows, notes

    scale_rows, scale_notes = render_rows(batch.get("scale_measurements", ()))
    for row, note in zip(scale_rows, scale_notes):
        row["narration"] = note
    for item in batch["actions"]:
        rows, notes = render_rows(measurements(item))
        first = rows[0] if rows else dict(part="", size_str="", compare_text="")
        text = ""
        if "scale_measurements" not in batch:
            text = describe(item) if "facts" in item else _SUMMARY[item["action"]]
        coords = tuple(item["coordinates"])
        c, r = axis_projection(coords)
        slots.append(dict(**first, measurement_rows=rows, narrative=("facts" in item and batch.get("version") == 3) or bool(notes),
                          quip_text=text, comparison_text="".join(notes),
                          description_text=item.get("csv_description", ""),
                          quip_style=item.get("quip_style", ""),
                          description_rating=item.get("description_rating", "general"),
                          rating="general", intrusion=c, destruction=r, coord=(c, r),
                          step=0., environment_factor=None, casualty_increase=0.,
                          axis_coordinates=coords, event_type=item["action"],
                          axis_coordinates_before=tuple(item["before"])))
    c, r = axis_projection(batch["coordinates"])
    return dict(core, axis_batch=batch, scale_rows=scale_rows, comparisons=comparisons,
                quip_results=slots, total_casualties=0.,
                curr_intrusion=c, curr_destruction=r, position=batch["position"],
                size_cat=get_size_category(core["height"]), stuck=None)
