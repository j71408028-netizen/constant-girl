# -*- coding: utf-8 -*-
"""昵称占位符与称呼列自检：取材表里的 {sur}/{given} 在掷昵称/称呼时按本轮
姓/名渲染；称呼列（实际称呼）随昵称行载入、掷骰同轮附带。

用法：``python tests/check_nick_placeholder.py``
纯逻辑，不建窗口、不联网；临时 CSV 只写系统临时目录。

行为锁：
- 单次扫描替换，两个占位符可任意顺序、重复出现；
- 未知花括号、普通文本原样保留；空昵称仍返回空；
- 与姓名表一起掷出时用**同一轮**的姓/名替换，缺列回落也照样渲染；
- 称呼列与昵称共用同行 substitute_N 池，称呼槽缺候选只丢称呼不丢行；
- 一次填槽、双文本共用：昵称与称呼里的同一个 {N} 取同一个值（单遍替换）；
- 直接构造的 NickEntry 默认按行内绑定：称呼为空即留空，不回落到池
  （表的读取规则与称呼池见 check_appellation_pool.py）。
"""

import csv
import os
import random
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from persistence.name_repo import NameRepo, NickEntry, render_pair  # noqa: E402
from services.creation_service import CreationService  # noqa: E402

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


resolve = CreationService.resolve_nick_placeholders

# ---------------- 1. 纯渲染 ----------------

check("两个占位符按姓/名替换",
      resolve("{sur}家小{given}", "王", "静") == "王家小静")
check("占位符可重复且顺序不限",
      resolve("{given}·{sur}·{given}", "欧阳", "娜娜") == "娜娜·欧阳·娜娜")
check("未知花括号与普通文本原样保留",
      resolve("{nick}/{sur}/{foo}!{given}", "王", "静")
      == "{nick}/王/{foo}!静")
check("旧占位符 {name} 已不再识别，原样保留",
      resolve("{name}", "王", "静") == "{name}")
check("空昵称仍返回空", resolve("", "王", "静") == "")
check("空姓/名时对应占位符替换为空串",
      resolve("[{sur}][{given}]", "", "") == "[][]")
check("无占位符的昵称不变",
      resolve("404NotStudent", "王", "静") == "404NotStudent")


# ---------------- 2. 掷姓名昵称时同轮渲染 ----------------

class FakeNameRepo:
    """只实现 CreationService 用到的 load 接口，姓名表内容固定。"""

    def __init__(self, surnames=("王",), weights=(1.0,),
                 names=("静",), nicks=()):
        self.surnames = list(surnames)
        self.weights = list(weights)
        self.names = list(names)
        self.nicks = list(nicks)

    def load(self, group=None):
        return self.surnames, self.weights, self.names, self.nicks


def roll(surnames=("王",), weights=(1.0,), names=("静",), nicks=()):
    return CreationService(name_repo=FakeNameRepo(
        surnames, weights, names, nicks)).generate_random_name_nick()


for pattern, expected in (
        ("{sur}{given}酱", "王静酱"),
        ("小{given}", "小静"),
        ("{sur}家的{given}", "王家的静"),
        ("叫我{given}大人", "叫我静大人"),
        ("固定昵称", "固定昵称")):
    name, nick, _appellation = roll(nicks=(pattern,))
    check(f"掷出「{pattern}」→「{expected}」",
          name == "王静" and nick == expected, f"name={name} nick={nick}")

name, nick, _appellation = roll(nicks=())
check("昵称表缺席时仍返回空昵称", name == "王静" and nick == "")

name, nick, _appellation = roll(surnames=("欧阳",), names=("娜娜",),
                  nicks=("{sur}{given}",))
check("复姓/双字名也用同一轮值替换",
      name == "欧阳娜娜" and nick == "欧阳娜娜", f"nick={nick}")

name, nick, _appellation = roll(surnames=(), weights=(), names=(),
                  nicks=("{sur}{given}",))
check("姓/名回落到王、静时占位符照样渲染",
      name == "王静" and nick == "王静", f"name={name} nick={nick}")

# ---------------- 3. 掷骰同轮附实际称呼 ----------------

name, nick, appellation = roll(
    nicks=(NickEntry("{sur}家小{given}", 1, {}, "", "{sur}氏{given}酱"),))
check("称呼列按同轮姓/名渲染",
      name == "王静" and appellation == "王氏静酱",
      f"name={name} appellation={appellation}")

name, nick, appellation = roll(nicks=(NickEntry("小{given}", 1),))
check("称呼列缺席掷骰返回空串",
      name == "王静" and nick == "小静" and appellation == "",
      f"nick={nick} appellation={appellation}")

name, nick, appellation = roll(
    nicks=(NickEntry("{1}儿", 1, {1: ("圣",)}, "", "{1}驾"),))
check("称呼与昵称共用同行槽位池",
      name == "王静" and nick == "圣儿" and appellation == "圣驾",
      f"nick={nick} appellation={appellation}")

name, nick, appellation = roll(nicks=("{sur}{given}",))
check("旧调用方传字符串时称呼为空",
      name == "王静" and appellation == "", f"appellation={appellation}")

# ---------------- 3.5 一次填槽：昵称与称呼同槽同值 ----------------

_shared = NickEntry("{1}的甜度表", 1, {1: ("Rei", "Mio", "Aki")}, "", "{1}的甜度表")
_seen_shared = {_shared.render_pair(random.Random(seed)) for seed in range(40)}
check("单槽：昵称与称呼同值，且覆盖全部候选",
      _seen_shared == {(f"{n}的甜度表", f"{n}的甜度表") for n in ("Rei", "Mio", "Aki")},
      str(sorted(_seen_shared)))

_dual = NickEntry("{1}撞{2}", 1,
                  {1: ("甲", "乙"), 2: ("南墙", "北墙")}, "", "{1}去{2}")
_seen_pair = {_dual.render_pair(random.Random(seed)) for seed in range(40)}
check("双槽：两槽都与昵称同值，且覆盖全部组合",
      _seen_pair == {(f"{a}撞{b}", f"{a}去{b}") for a in ("甲", "乙") for b in ("南墙", "北墙")},
      str(sorted(_seen_pair)))

check("render_pair 对非 NickEntry 兼容旧调用方",
      render_pair("{sur}的昵称", random.Random(1)) == ("{sur}的昵称", ""))


# ---------------- 4. 昵称表称呼列解析（含缺候选降级） ----------------

def _load_from_rows(header, rows, legacy=False):
    """临时目录写表喂给 NameRepo.load，返回四元组。

    ``legacy=True`` 时按拆分前的写法把昵称行写进 ``names.csv``、不建
    ``nicks.csv``，用来锁旧包的回退读法。
    """
    tmp = tempfile.mkdtemp(prefix="cg_names_check_")
    try:
        names_path = os.path.join(tmp, "names.csv")
        nicks_path = os.path.join(tmp, "nicks.csv")
        if legacy:
            with open(names_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(header)
                writer.writerows(rows)
        else:
            with open(names_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["surname", "ppm", "name"])
                writer.writerows([["王", "1", "静"]])
            with open(nicks_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(header)
                writer.writerows(rows)
        repo = NameRepo()
        repo.resolve = lambda group=None: names_path
        repo.resolve_nicks = lambda group=None: nicks_path
        return repo.load()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_NICK_HEADER = ["nick", "appellation", "nick_weight", "substitute_1"]

_, _, _, nicks = _load_from_rows(
    _NICK_HEADER, [["{1}儿", "{1}驾", "1", "圣"]])
check("称呼列随昵称行载入并共用槽位池",
      nicks and nicks[0].appellation == "{1}驾"
      and nicks[0].substitutes.get(1) == ("圣",),
      str(nicks))

_, _, _, nicks = _load_from_rows(
    _NICK_HEADER, [["小静", "{2}上", "1", "圣"]])
check("称呼槽缺候选只丢称呼不丢行",
      nicks and nicks[0].text == "小静" and nicks[0].appellation == "",
      str(nicks))

_, _, _, nicks = _load_from_rows(["nick", "nick_weight"], [["小静", "1"]])
check("昵称表缺称呼列按未附处理",
      nicks and nicks[0].text == "小静" and nicks[0].appellation == "",
      str(nicks))

_, _, _, nicks = _load_from_rows(
    _NICK_HEADER, [["", "娘娘", "1", "圣"]])
check("无昵称的行不产出昵称条目", nicks == [], str(nicks))

# 拆分前的旧包：昵称还在 names.csv 里，没有 nicks.csv
_, _, _, nicks = _load_from_rows(
    ["surname", "ppm", "name", "nick", "nick_weight", "substitute_1"],
    [["王", "1", "静", "{1}儿", "2", "圣"]], legacy=True)
check("旧包把昵称写在姓名表里仍能读到",
      [n.text for n in nicks] == ["{1}儿"] and nicks[0].weight == 2.0,
      str(nicks))

# ---------------- 5. 创建期空称呼留空，消费端回落姓名 ----------------

from core.models import BodyPreset, Personality  # noqa: E402
from persistence.character_repo import CharacterRepo  # noqa: E402
from services.exploration.character import CharacterAssembler  # noqa: E402


class _EmptyRepo:
    def load(self):
        return []


_personality = Personality(
    name="温和", init_intrusion=1.0, depth_intrusion=0.1,
    init_destruction=1.0, depth_destruction=0.1,
    sensitivity=1.0, gravity=0.5)


def _core_params(appellation):
    return {
        "name": "王静", "nick": "账号名", "appellation": appellation,
        "original_height": 1.6, "height_option": "custom",
        "custom_height": "30", "min_slider": 0, "max_slider": 1,
        "will": False, "greed": 0,
        "current_personality_obj": _personality,
        "current_preset_obj": BodyPreset(name="测试身材"),
        "selected_tags": [], "intro_hidden": "", "intro_visible": "",
        "birthday": "", "uploaded_image_path": None,
    }


_empty_repo = _EmptyRepo()
core_empty = CreationService.core_from_params(
    _core_params("   "), {}, _empty_repo, _empty_repo)
check("创建期空称呼落库不塌缩成姓名", core_empty["appellation"] == "",
      repr(core_empty["appellation"]))
core_given = CreationService.core_from_params(
    _core_params("  静酱  "), {}, _empty_repo, _empty_repo)
check("创建期带称呼落库保留原值", core_given["appellation"] == "静酱",
      repr(core_given["appellation"]))

_assembler = CharacterAssembler(
    CharacterRepo(tempfile.mkdtemp(prefix="appellation_test_")), {})
state_empty = _assembler.character_from_core_or_report(core_empty)
check("空称呼的角色叙事指称回落姓名",
      state_empty.appellation == ""
      and state_empty.effective_appellation == "王静",
      str((state_empty.appellation, state_empty.effective_appellation)))
payload = _assembler.dungeon_data_from_any(state_empty)
check("空称呼的角色副本载荷 nick 用真名",
      payload["nick"] == "王静", str(payload))

print()
if failures:
    print(f"[check_nick_placeholder] FAILED {len(failures)}/{total}: "
          + "; ".join(failures))
    sys.exit(1)
print(f"[check_nick_placeholder] PASSED {total}/{total}")
