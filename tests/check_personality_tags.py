# -*- coding: utf-8 -*-
"""个性标签登记表自检：Phase 3.2 口径回归。

用法：``python tests/check_personality_tags.py``
只覆盖纯逻辑与临时目录读写，不建窗口、不联网、不碰 data/。
"""

import json
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import shallow_layer as sl  # noqa: E402
from core.logic.quips import get_comparisons  # noqa: E402
from core.logic.text import should_skip_by_part_tags  # noqa: E402
from core.models import (  # noqa: E402
    CharacterSnapshot, Landmark, Personality, SpatialPriorsParams,
)
from core.personality_tags import (  # noqa: E402
    CHANNEL_ENV_PRIOR, CHANNEL_QUIP_DRESS, CHANNEL_QUIP_ORDER,
    CHANNEL_QUIP_PART, CHANNEL_QUIP_POSTURE, CHANNEL_SPATIAL_PRIOR,
    TAG_SPECS, channel_effects, effects_for, known_tags, tag_hint,
)
from persistence.character_repo import CharacterRepo  # noqa: E402
from services.character.spatial import (  # noqa: E402
    TAG_ENV_PRIORS, TAG_SPATIAL_PRIORS, env_priors_for_tags, priors_for_tags,
)
from services.exploration.quips import (  # noqa: E402
    PREDEFINED_TAGS, _quip_candidates, get_predefined_tags,
    select_quip_with_budget,
)

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CHANNELS = {
    CHANNEL_QUIP_DRESS, CHANNEL_QUIP_POSTURE, CHANNEL_QUIP_PART,
    CHANNEL_QUIP_ORDER, CHANNEL_SPATIAL_PRIOR, CHANNEL_ENV_PRIOR,
}
_CONSUMER_FILES = (
    "core/logic/quips.py",
    "core/logic/text.py",
    "services/exploration/quips.py",
    "services/character/spatial.py",
    "ui/exploration/intro.py",
    "dungeon/prompts.py",
    "services/exploration/report.py",
    "dungeon/window/triggers.py",
)

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


# ---------------- 1. 登记表完整性 ----------------
check("登记表覆盖全部默认预定义标签",
      set(known_tags()) == set(get_predefined_tags())
      and PREDEFINED_TAGS == known_tags())
check("登记表字段完整且可玩家编辑/未来自挂",
      all(spec.tag_id == tag_id
          and spec.display_name and spec.hint and spec.kind
          and spec.player_editable and spec.self_attachable
          and spec.effects
          and all(channel in _CHANNELS and params
                  for channel, params in spec.effects)
          for tag_id, spec in TAG_SPECS.items()))
check("提示按登记表读取，未知标签无提示",
      all(tag_hint(tag) == spec.hint for tag, spec in TAG_SPECS.items())
      and tag_hint("未登记标签") == "")
check("未知标签 effects 为空元组且各通道无效果",
      effects_for("未登记标签") == ()
      and all(channel_effects(["未登记标签"], channel) == []
              for channel in _CHANNELS))
check("空间/环境先验表由登记表派生",
      set(TAG_SPATIAL_PRIORS) == {
          tag for tag, _ in channel_effects(known_tags(),
                                            CHANNEL_SPATIAL_PRIOR)}
      and set(TAG_ENV_PRIORS) == {
          tag for tag, _ in channel_effects(known_tags(),
                                            CHANNEL_ENV_PRIOR)})

# 行为包覆盖入口仍在，覆盖后的未知标签保留为惰性
from core.behavior_runtime import get_runtime  # noqa: E402
_rt = get_runtime()
_rt.override("logic.PREDEFINED_TAGS", ["自定义展示标签"])
check("PREDEFINED_TAGS 行为包覆盖仍生效",
      get_predefined_tags() == ["自定义展示标签"])
_rt.reset()

# ---------------- 2. 未知标签惰性 / 结果逐位一致 ----------------
check("未知标签不产生空间先验",
      priors_for_tags(["未登记标签"]) == SpatialPriorsParams()
      and env_priors_for_tags(["未登记标签"]) is None)

random.seed(20261219)
_skip_unknown = should_skip_by_part_tags("身高", ["未登记标签"], 1.0)
_after_skip_unknown = random.random()
random.seed(20261219)
_skip_empty = should_skip_by_part_tags("身高", [], 1.0)
_after_skip_empty = random.random()
check("未知标签不改变部位跳过且不消费随机流",
      _skip_unknown is False and _skip_empty is False
      and _after_skip_unknown == _after_skip_empty)

_landmarks = [
    Landmark("竖标", 10.0, "vertical", "unique"),
    Landmark("横标", 11.0, "horizontal", "unique"),
]
_body_parts = {"身高": 10.0, "食指长度": 1.0}
random.seed(4242)
_comp_unknown = get_comparisons(
    _landmarks, _body_parts, selected_tags=["未登记标签"],
    skip_base_prob=3.0, limit=5)
_after_comp_unknown = random.random()
random.seed(4242)
_comp_empty = get_comparisons(
    _landmarks, _body_parts, selected_tags=[], skip_base_prob=3.0, limit=5)
_after_comp_empty = random.random()
check("未知标签与空集合的对比候选逐位一致",
      _comp_unknown == _comp_empty
      and _after_comp_unknown == _after_comp_empty)


def _quip_matrix():
    return {"large": {(2, 2): [
        {"text": "甲 [a:1:甲]", "style": "S", "step": 0.5},
        {"text": "乙 [a:2:乙]", "style": "S", "step": 0.5},
        {"text": "丙 [a:3:丙]", "style": "S", "step": 0.5},
        {"text": "无标记", "style": "S", "step": 0.6},
    ]}}


random.seed(777)
_sel_unknown = select_quip_with_budget(
    "large", 2, 2, _quip_matrix(), set(), 0.0, 0.0,
    selected_tags=["未登记标签"], skip_base_prob=1.0)
_after_sel_unknown = random.random()
random.seed(777)
_sel_empty = select_quip_with_budget(
    "large", 2, 2, _quip_matrix(), set(), 0.0, 0.0,
    selected_tags=[], skip_base_prob=1.0)
_after_sel_empty = random.random()
check("未知标签与空集合的报告选取逐位一致",
      _sel_unknown == _sel_empty
      and _after_sel_unknown == _after_sel_empty)

# ---------------- 3. 已知标签按通道生效（行为与改造前一致） ----------------
_dress_quips = _quip_candidates(
    "large", 2, 2, _quip_matrix(), set(), ["裙装"], 4.0, None, None, None)
check("裙装通道保留 a:1 与无标记、跳过不匹配标记",
      {q["text"] for _, q, _ in _dress_quips}
      == {"甲 [a:1:甲]", "无标记"})

_uniform_quips = _quip_candidates(
    "large", 2, 2, _quip_matrix(), set(), ["制服"], 4.0, None, None, None)
check("制服通道命中 a:2、跳过不匹配标记",
      {q["text"] for _, q, _ in _uniform_quips}
      == {"乙 [a:2:乙]", "无标记"})

_pose_lms = [
    Landmark("竖标", 10.0, "vertical", "unique"),
    Landmark("横标", 10.0, "horizontal", "unique"),
]
_pose_vertical = get_comparisons(
    _pose_lms, {"身高": 10.0}, selected_tags=["四处走走"],
    skip_base_prob=4.0, limit=5)
_pose_horizontal = get_comparisons(
    _pose_lms, {"身高": 10.0}, selected_tags=["能躺着不站着"],
    skip_base_prob=4.0, limit=5)
check("姿态通道：站立偏好保留 vertical、躺卧偏好保留 horizontal",
      [c["landmark"].name for c in _pose_vertical] == ["竖标"]
      and [c["landmark"].name for c in _pose_horizontal] == ["横标"])

check("部位通道：宏观/细节偏好分别命中对应集合",
      should_skip_by_part_tags("身高", ["摄影师请就位"], 1.0) is False
      and should_skip_by_part_tags("食指长度", ["摄影师请就位"], 1.0) is True
      and should_skip_by_part_tags("食指长度", ["细节控"], 1.0) is False
      and should_skip_by_part_tags("身高", ["细节控"], 1.0) is True
      and should_skip_by_part_tags("脚长", ["细节控", "摄影师请就位"], 1.0))

# ---------------- 4. 单一读取：消费方不写字面量 ----------------
_literals = tuple(TAG_SPECS)
_leaked = []
for rel_path in _CONSUMER_FILES:
    with open(os.path.join(_ROOT, rel_path), encoding="utf-8") as fh:
        source = fh.read()
    for literal in _literals:
        if literal in source:
            _leaked.append(f"{rel_path}:{literal}")
check("消费方文件不直接出现标签名字面量", not _leaked, ", ".join(_leaked))

# ---------------- 5. 与浅层数值隔离 ----------------
_shallow_path = os.path.join(_ROOT, "core", "shallow_layer.py")
with open(_shallow_path, encoding="utf-8") as fh:
    _shallow_src = fh.read()
check("浅层模块不读取个性标签",
      "personality_tags" not in _shallow_src
      and "selected_tags" not in _shallow_src)

_personality = Personality("测试", 2.0, 0.0, 2.0, 0.0, 1.0)
_traits = sl.traits_from_personality(_personality)
_event = sl.resolve_event(sl.EventInput(type="contact.advance"))
_response_tags_a = sl.apply_shallow_damping(_traits, _event.base_effect)
_response_tags_b = sl.apply_shallow_damping(_traits, _event.base_effect)
check("同一事件浅层三轴结果不受标签影响",
      _response_tags_a == _response_tags_b)

# ---------------- 6. 未知/行为包标签原样保留并显示 ----------------
_marker = "\u200b"
_payload = {
    "giantess_id": "legacy",
    "name": "旧档角色",
    "selected_tags": ["行为包标签", "旅行", "未登记标签", "行为包标签"],
    "intro_visible": f"前文{_marker}行为包标签{_marker}后文"
                     f"{_marker}未登记标签{_marker}",
    "intro_hidden": f"隐藏{_marker}停用包标签{_marker}",
}
_expected_visible = _payload["intro_visible"]
_expected_hidden = _payload["intro_hidden"]
_snap = CharacterSnapshot.from_dict(_payload)
check("旧档加载不删除任何标签（含重复的未知标签）",
      _snap.selected_tags == _payload["selected_tags"])
check("旧档介绍文本与未知标签标记原样保留",
      _snap.intro_visible == _expected_visible
      and _snap.intro_hidden == _expected_hidden)
check("直接构造同样保留未知标签",
      CharacterSnapshot(giantess_id="g", name="n",
                        selected_tags=["行为包标签", "保留"]).selected_tags
      == ["行为包标签", "保留"])

_tmp_dir = tempfile.mkdtemp(prefix="personality_tags_")
_char_dir = os.path.join(_tmp_dir, "archives", "legacy")
os.makedirs(_char_dir, exist_ok=True)
with open(os.path.join(_char_dir, "info.json"), "w", encoding="utf-8") as fh:
    json.dump(_payload, fh, ensure_ascii=False)
_repo = CharacterRepo(_tmp_dir)
_loaded = _repo.load("legacy")
_repo.save(_loaded)
_reloaded = _repo.load("legacy")
check("CharacterRepo 读写往返保留未知标签与介绍文本",
      _reloaded is not None
      and _reloaded.selected_tags == _payload["selected_tags"]
      and _reloaded.intro_visible == _expected_visible
      and _reloaded.intro_hidden == _expected_hidden)

print(f"\n个性标签自检：{total - len(failures)}/{total} 通过")
if failures:
    print("失败项：" + "；".join(failures))
    sys.exit(1)
