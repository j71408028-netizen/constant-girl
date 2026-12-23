import hashlib
import random
import re
from collections import deque
from dataclasses import replace
from typing import Deque, Optional, Dict, Tuple

from core.models import BodyPreset, ModelTuning, Personality
from persistence.name_repo import (
    APPEL_BOUND, APPEL_POOL, NameData, NameRepo, render_pair)
from persistence.material_tables import DEFAULT_MATERIAL_TABLE
from core.behavior_runtime import (
    CONTRACT_DATA, LAYER_INFRA, behavior_const, behavior_hook, get_runtime)
from persistence.static_table import weighted_choice

#: 近距防重窗口：最近多少次掷名之间不重复**同一行**。0 = 关闭。
#: 数值细度目标，行为包用 ``CreationService.nick.anti_repeat_window`` 覆盖；
#: 覆盖成 0 即回到纯按权重的旧行为。
NICK_ANTI_REPEAT_WINDOW = behavior_const(
    "CreationService", "nick.anti_repeat_window", 20,
    layer=LAYER_INFRA, contract=CONTRACT_DATA)


#: 称呼池的近距防重窗口。池条目少、权重集中（全名与留空两条就占去大半），
#: 窗口会把它们挡成软上限、让配额失真，所以默认关闭；行为包用
#: ``CreationService.appellation.anti_repeat_window`` 覆盖，按条目记账。
APPEL_ANTI_REPEAT_WINDOW = behavior_const(
    "CreationService", "appellation.anti_repeat_window", 0,
    layer=LAYER_INFRA, contract=CONTRACT_DATA)


def nick_anti_repeat_window() -> int:
    """读取近距防重窗口的有效值；坏值按关闭处理。"""
    return _window_of("nick.anti_repeat_window")


def appellation_anti_repeat_window() -> int:
    """读取称呼池防重窗口的有效值；坏值按关闭处理。"""
    return _window_of("appellation.anti_repeat_window")


def _window_of(key: str) -> int:
    try:
        value = int(get_runtime().resolve_value(f"CreationService.{key}"))
    except (TypeError, ValueError):
        return 0
    return max(0, value)


#: 自定义性格面板不直接编辑、但应随角色卡与基础性格保留的字段。
CUSTOM_PRESERVED_FIELDS = (
    "description", "interpersonal_need", "tolerance", "public_restraint",
    "baseline_c", "baseline_e", "baseline_r", "r_in", "r_out", "gamma",
    "explore_depth",
)


def merge_personality_preserve(match: Optional[Personality],
                               initial: Optional[Personality]) -> Optional[Personality]:
    """把角色卡的日常特质与三轴列合并到同名表项，作为自定义性格的基础。"""
    if match is None or initial is None:
        return match
    return replace(match, **{
        key: getattr(initial, key) for key in CUSTOM_PRESERVED_FIELDS
        if hasattr(initial, key)})


def customize_personality(base_item: Optional[Personality], label: str,
                          manual: bool, values: dict) -> Optional[Personality]:
    """自定义性格提交：手调旧参数时继承基础性格的三轴列与日常特质。

    未手动修改时直接返回基础性格对象；手动修改时只覆盖面板登记的旧参数，
    心智模型三轴列、日常特质前三格与简介原样保留，避免把推荐值洗成缺省。
    """
    if not manual and base_item is not None:
        return base_item
    if base_item is not None:
        return replace(base_item, name=label, **values)
    return Personality(name=label, **values)


class CreationService:
    #: 最近掷出的行在当次载入列表里的下标，跨实例共享——掷名面板反复开关
    #: 不会把窗口清零。按行而不是按渲染文本记：同一行换了槽位内容仍算重复；
    #: 也不按模板文本记：表里有 55 行模板都是 ``{1}{2}``，按文本会把它们
    #: 当成同一行互相挡掉。换取材表即清空。
    _recent_nicks: Deque[int] = deque()
    _recent_nicks_group: str = ""
    #: 称呼池的近距防重，与昵称分开记账：同一条称呼不在相邻几次里反复出现。
    _recent_appellations: Deque[int] = deque()
    _recent_appellations_group: str = ""

    def __init__(self, name_repo: Optional[NameRepo] = None,
                 material_table: str = DEFAULT_MATERIAL_TABLE):
        self._name_repo = name_repo or NameRepo()
        self.material_table = material_table or DEFAULT_MATERIAL_TABLE
        self._name_data_cache = {}
        self._appellation_cache = {}

    def set_material_table(self, group: str):
        """切换取材表组；姓名、昵称与称呼池一起在这里留缓存。"""
        self.material_table = group or DEFAULT_MATERIAL_TABLE
        # 表切换后丢弃缓存
        self._name_data_cache.pop(self.material_table, None)
        self._name_data_cache.pop(DEFAULT_MATERIAL_TABLE, None)
        self._appellation_cache.pop(self.material_table, None)
        self._appellation_cache.pop(DEFAULT_MATERIAL_TABLE, None)

    def _load_name_data(self) -> NameData:
        """按当前取材表加载三段姓名数据，空组回落到内置组。"""
        if self.material_table not in self._name_data_cache:
            data = self._read_name_data(self.material_table)
            if (not data.surnames and not data.names and not data.lasts
                    and not data.nicks
                    and self.material_table != DEFAULT_MATERIAL_TABLE):
                data = self._read_name_data(DEFAULT_MATERIAL_TABLE)
            self._name_data_cache[self.material_table] = data
        return self._name_data_cache[self.material_table]

    def _read_name_data(self, group: str) -> NameData:
        """优先读三段接口；测试里的旧假 repo 只有四元组 load 时按旧形状补齐。"""
        loader = getattr(self._name_repo, "load_parts", None)
        if callable(loader):
            return loader(group)
        surnames, weights, names, nicks = self._name_repo.load(group)
        return NameData(
            surnames=list(surnames),
            surname_weights=list(weights),
            names=list(names),
            name_weights=[1.0] * len(names),
            nicks=list(nicks),
        )

    def _load_appellation_pool(self) -> list:
        """称呼池；旧读取器（测试里的假 repo）没有这个方法时按空池处理。"""
        if self.material_table not in self._appellation_cache:
            loader = getattr(self._name_repo, "load_appellations", None)
            pool = list(loader(self.material_table)) if callable(loader) else []
            self._appellation_cache[self.material_table] = pool
        return self._appellation_cache[self.material_table]

    #: 昵称表里可在掷出时替换的占位符：{sur} → 姓，{given} → 名，{last} → 末段。
    _NICK_PLACEHOLDER_RE = re.compile(r"\{sur\}|\{given\}|\{last\}")

    @classmethod
    def resolve_nick_placeholders(cls, nick: str, surname: str, given: str,
                                  last: str = "") -> str:
        """把昵称表里的 ``{sur}`` / ``{given}`` / ``{last}`` 换成当前掷出的三段。

        单次扫描替换，未知花括号原样保留；某段为空时对应占位符替换成空串。
        创建参数面板掷昵称时走这里，保证填入的已经是渲染后的文本。
        """
        if not nick:
            return nick
        values = {"{sur}": surname, "{given}": given, "{last}": last}
        return cls._NICK_PLACEHOLDER_RE.sub(lambda m: values[m.group(0)], nick)

    @classmethod
    def reset_nick_window(cls) -> None:
        """清空近距防重窗口（切表、测试或「重新开始」时用）。"""
        cls._recent_nicks.clear()
        cls._recent_nicks_group = ""
        cls._recent_appellations.clear()
        cls._recent_appellations_group = ""

    @staticmethod
    def _pick_recent(items, recent: Deque[int], window: int):
        """按权重抽一条，跳过最近抽过的下标。

        「抽到窗口内的就重抽」等价于先把这些从池子里剔掉再重新归一：条件
        分布一致，但不用重试循环，也绝不会抽空。窗口大于池子时池子会空，
        此时退回整池——退化的只是防重本身，不是抽取。
        """
        if window <= 0:
            recent.clear()
            return weighted_choice(items)
        while len(recent) > window:
            recent.popleft()
        blocked = set(recent)
        pool = [item for i, item in enumerate(items) if i not in blocked]
        pick = weighted_choice(pool or items)
        index_of = {id(item): i for i, item in enumerate(items)}
        recent.append(index_of.get(id(pick), -1))
        while len(recent) > window:
            recent.popleft()
        return pick

    def _pick_nick(self, nicks):
        """按权重抽一行昵称，跳过最近掷过的行。"""
        if not nicks:
            return weighted_choice(nicks)
        cls = type(self)
        if cls._recent_nicks_group != self.material_table:
            cls.reset_nick_window()
            cls._recent_nicks_group = self.material_table
        return cls._pick_recent(nicks, cls._recent_nicks,
                                nick_anti_repeat_window())

    def _pick_appellation(self, pool):
        """按权重抽一条称呼，跳过最近抽过的条目；空池返回 None。"""
        if not pool:
            return None
        cls = type(self)
        if cls._recent_appellations_group != self.material_table:
            cls._recent_appellations.clear()
            cls._recent_appellations_group = self.material_table
        return cls._pick_recent(pool, cls._recent_appellations,
                                appellation_anti_repeat_window())

    @staticmethod
    def _pick_name_part(values, weights, rng=random) -> str:
        """从一段候选里按权重抽一个；池为空返回空，``NONE`` 可抽成空串。"""
        if not values:
            return ""
        if weights and len(weights) == len(values):
            try:
                return rng.choices(values, weights=weights, k=1)[0]
            except (ValueError, IndexError):
                pass
        return rng.choice(values)

    @staticmethod
    def _join_name(parts, sep: str) -> str:
        """非空段按整表分隔符连接；空段不留下多余分隔符。"""
        return (sep or "").join(part for part in parts if part)

    def generate_random_name_nick(self) -> Tuple[str, str, str]:
        """掷姓名与昵称，同轮定出实际称呼。

        姓名按取材表的三段池独立抽，再用该表的 ``sep`` 拼接；空段自动跳过。
        称呼按这一行的声明取：行内写了就用它（与昵称共用一次填槽），写
        ``NONE`` 给空串，行内空则从称呼池独立抽一条。

        行内称呼原样保留，包括 ``{1}`` / ``{1}`` 这种自绑定——作者把它写成
        同一个值就是要「她就被这么叫」，不是漏填。只有从池里解耦抽到的称呼
        才做撞名检查：那条本不是为她写的，渲染后与昵称相同则按空处理，
        她被用账号名称呼没有意义。
        """
        data = self._load_name_data()
        if data.surnames or data.names or data.lasts:
            surname = self._pick_name_part(data.surnames, data.surname_weights)
            given = self._pick_name_part(data.names, data.name_weights)
            last = self._pick_name_part(data.lasts, data.last_weights)
        else:
            # 整表没有任何姓名候选时才用旧兜底；缺某一段不等于要补王/静。
            surname, given, last = "王", "静", ""
        name = self._join_name((surname, given, last), data.sep)
        pick = self._pick_nick(data.nicks)
        # 昵称与称呼同轮填槽：{1} 在两处取同一个值（旧调用方传字符串时
        # render_pair 的称呼为空，与原来的 render_appellation 一致）。
        nick, appellation = render_pair(pick)
        decoupled = getattr(pick, "appellation_mode", APPEL_BOUND) == APPEL_POOL
        if decoupled:
            entry = self._pick_appellation(self._load_appellation_pool())
            appellation = entry.render() if entry is not None else ""
        nick = self.resolve_nick_placeholders(nick, surname, given, last)
        appellation = self.resolve_nick_placeholders(appellation, surname, given, last)
        if decoupled and appellation and appellation == nick:
            appellation = ""
        return name, nick, appellation

    @staticmethod
    @behavior_hook("CreationService", "generate_random_height")
    def generate_random_height() -> float:
        alpha = 256
        theta = 0.00625
        height = random.gammavariate(alpha, theta)
        formated_height = round(max(min(height, 2.2), 1.2), 2)
        return formated_height

    @staticmethod
    @behavior_hook("CreationService", "calculate_height")
    def calculate_height(option: str, custom_val: str,
                         min_slide: float, max_slide: float,
                         use_will: bool, greed: int,
                         rng: random.Random,
                         personality: Optional[Personality] = None
                         ) -> Tuple[float, Optional[str]]:
        if option == "custom":
            try:
                return max(0.1, float(custom_val)), None
            except ValueError:
                return 100.0, None

        if not use_will:
            return 10 ** random.uniform(min_slide, max_slide), None

        # 使用意愿时，在超额范围内采样 will
        will_lower, will_upper = -1.5, 1.5
        if personality is not None:
            diff = personality.init_destruction - 2.5 if personality.init_destruction != 0 else 0
            strength = personality.skip_base_prob
            if diff > 0:
                will_lower += diff * strength * 0.1
            else:
                will_upper += diff * strength * 0.1

        will = rng.uniform(will_lower, will_upper)

        center = (max_slide + min_slide) / 2
        half_range = (max_slide - min_slide) / 2

        attempt_prob = greed / 100 * abs(will)

        if -1.0 <= will <= 1.0:
            # -- A: will 不超范围，within --
            scale = will
            status = "within"

        else:
            attempt_succeeded = False

            # 第一次贪婪判定
            if greed > 0 and rng.random() < attempt_prob:
                attempt_succeeded = True
            else:
                # 线性映射 will: [-1.5, 1.5] → [remap_min, remap_max]
                # 生成时角色尚不存在（无行动点数），策略值按缺省因子 0.5 计算
                if personality is not None:
                    strategy = personality.strategy_value()
                    remap_min = max(-1.5, -1 - greed / 200 + strategy / 20)
                    remap_max = min(1.5, 1 + greed / 200 - strategy / 20)
                    remapped_will = (will + 1.5) / 3.0 * (remap_max - remap_min) + remap_min
                    remap_attempt_prob = greed / 100 * abs(remapped_will)
                    # 第二次贪婪判定
                    if greed > 0 and rng.random() < remap_attempt_prob:
                        will = remapped_will
                        attempt_succeeded = True

            if attempt_succeeded:
                if will > 1.0:
                    # -- B: 向上突破成功，implemented  --
                    # 通过超1/4圆函数转换 will 为 scale
                    t = (will - 1) / 0.5
                    scale = 4 - 3 * (1 - t ** 1.7) ** 0.4
                    status = "implemented"
                elif will < -1.0:
                    # -- C: 向下突破成功，implemented  --
                    # 线性映射 will: [-1.5, -1] → [floor_scale, -1]
                    # floor_scale 为使 log_h 为 -0.5 时的 scale 值
                    floor_scale = (-0.5 - center) / half_range
                    t = (will + 1.5) / 0.5
                    scale = floor_scale + (-1 - floor_scale) * t
                    status = "implemented"
                else:
                    # -- D: 失败一次后妥协，failed  --
                    scale = will
                    status = "failed"
            else:
                # -- E: 两次突破失败，failed --
                if rng.random() < 0.5:
                    scale = 1.0 if will > 1.0 else -1.0
                else:
                    scale = (will + 1.5) / 3.0 * 2.0 - 1.0
                status = "failed"

        log_h = center + half_range * scale
        return 10 ** log_h, status

    @staticmethod
    @behavior_hook("CreationService", "derive_model_tuning",
                   layer="module", contract="strategy", since="2.0")
    def derive_model_tuning(personality, selected_tags, height,
                            core=None) -> ModelTuning:
        """按默认表派生角色出身调制烙印。

        创建期调用一次（``CharacterAssembler.character_from_core_or_report``），
        结果经 sanitize 后烙进角色档案、终身携带；覆盖本钩子只调制**之后
        创建**的角色，不触及已有角色。默认实现：离线 8 项取 ``ModelTuning``
        默认值（消费端 ``OfflineModel`` 同源），空间 / 环境先验按 spatial
        模块的 TAG 默认表合并；``origin_world`` 由烙印点按激活世界包写入，
        不在此处。``personality`` / ``height`` / ``core`` 供覆盖实现取用，
        默认表不依赖它们。
        """
        from services.character.spatial import (
            env_priors_for_tags, priors_for_tags)

        return ModelTuning(
            spatial_priors=priors_for_tags(selected_tags or []),
            env_prior_shares=env_priors_for_tags(selected_tags or []),
        )

    _PART_RATIO_ATTRS = (
        ("腿长", "leg_ratio"),
        ("脚长", "foot_length_ratio"),
        ("臂长", "arm_span_ratio"),
        ("食指长度", "index_finger_ratio"),
        ("手掌长度", "palm_length_ratio"),
        ("胸宽", "chest_width_ratio"),
        ("大腿直径", "thigh_diameter_ratio"),
        ("小臂直径", "forearm_diameter_ratio"),
        ("膝盖高度", "knee_height_ratio"),
        ("脚踝高度", "ankle_height_ratio"),
        ("指缝宽度", "finger_gap_ratio"),
        ("步长", "stride_ratio"),
        ("食指直径", "index_finger_diameter_ratio"),
        ("指纹宽度", "fingerprint_width_ratio"),
    )

    @staticmethod
    def get_body_parts(height: float, preset: BodyPreset) -> Dict[str, float]:
        parts = {"身高": height}
        for part, attr in CreationService._PART_RATIO_ATTRS:
            parts[part] = height * getattr(preset, attr)
        return parts

    @staticmethod
    def preset_from_body_parts(body_parts: dict, height: float,
                               name: str = "还原身材") -> Optional[BodyPreset]:
        """由当前部位尺寸反推 BodyPreset（get_body_parts 的逆运算）。"""
        try:
            base = float(height)
        except (TypeError, ValueError):
            base = 0.0
        if not body_parts or base <= 0:
            return None
        kwargs = {"name": name or "还原身材", "height_ratio": 1.0}
        for part, attr in CreationService._PART_RATIO_ATTRS:
            val = body_parts.get(part)
            if val:
                try:
                    kwargs[attr] = float(val) / base
                except (TypeError, ValueError):
                    pass
        return BodyPreset(**kwargs)

    @staticmethod
    def core_from_params(params: dict, settings: dict,
                         preset_repo, personality_repo) -> dict:
        rng = CreationService.get_deterministic_rng(
            params["name"], extra_seed=settings.get("seed", 0)
        ) if params["will"] else random

        personality_obj = params["current_personality_obj"]
        preset_obj = params["current_preset_obj"]

        if personality_obj is None:
            personalities = personality_repo.load()
            personality_obj = weighted_choice(personalities, rng)
            if personality_obj is not None:
                personality_obj = personality_obj.randomized(rng)
        if preset_obj is None:
            presets = preset_repo.load()
            preset_obj = weighted_choice(presets, rng)
            if preset_obj is not None:
                preset_obj = preset_obj.randomized(rng)

        height_option = params["height_option"]
        custom_height = params["custom_height"]
        min_val = params["min_slider"]
        max_val = params["max_slider"]
        will = params["will"]
        greed = params["greed"]
        world_setting = settings.get("world_setting", "appear")

        multiplier, will_status = CreationService.calculate_height(
            height_option, custom_height,
            min_val, max_val, will, greed, rng,
            personality=personality_obj
        )

        original_height = float(params["original_height"])
        if world_setting in ("abs_giant", "rel_giant"):
            height = original_height * multiplier if world_setting == "rel_giant" else multiplier
        else:
            height = multiplier

        body_parts = CreationService.get_body_parts(height, preset_obj)

        uploaded_image = params["uploaded_image_path"]
        if not uploaded_image and settings.get("use_preview_image_as_avatar", False):
            uploaded_image = CreationService._render_body_preview_to_temp(body_parts, height)

        return {
            "name": params["name"],
            "nick": params["nick"],
            # 实际称呼：掷中取材表称呼列用之，否则留空（"她没给称呼"本身是
            # 关系信号）；叙事指称由 CharacterSnapshot.effective_appellation
            # 在消费端回落姓名
            "appellation": (params.get("appellation") or "").strip(),
            "personality_obj": personality_obj,
            "preset_obj": preset_obj,
            "height": height,
            "original_height": original_height,
            "body_parts": body_parts,
            "base_intrusion": personality_obj.init_intrusion,
            "base_destruction": personality_obj.init_destruction,
            "greed": greed,
            "will": will,
            "will_status": will_status,
            "selected_tags": params["selected_tags"],
            "intro_hidden": params["intro_hidden"],
            "intro_visible": params["intro_visible"],
            "birthday": params.get("birthday", ""),
            "uploaded_image": uploaded_image,
            "multiplier": multiplier,
        }

    @staticmethod
    def _render_body_preview_to_temp(body_parts: dict, height: float) -> str:
        """未上传形象时把身材参数渲染为 PNG 临时文件，返回路径；失败返回 ''。"""
        import os
        import tempfile
        try:
            # 走服务层那份实现（与 ui.exploration.creation_params_dlg 的同款画法逐字节
            # 一致，阶段 3.2 已实测）。此处曾改为延迟 import 界面层，构成一条
            # services -> ui 反向边；改用本层实现后该例外已删除。
            from services.preview import render_body_preview_to_file
            fd, tmp_path = tempfile.mkstemp(suffix=".png")
            os.close(fd)
            if render_body_preview_to_file(body_parts, height, tmp_path):
                return tmp_path
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        except Exception:
            pass
        return ""

    @staticmethod
    def get_deterministic_rng(name: str, extra_seed: int = 0) -> random.Random:
        """根据名字和额外种子创建确定性随机数生成器"""
        normalized = name.strip().lower()
        name_seed = int(hashlib.md5(normalized.encode('utf-8')).hexdigest(), 16) % (2 ** 32)
        combined = (name_seed + extra_seed) & 0xFFFFFFFF
        return random.Random(combined)
