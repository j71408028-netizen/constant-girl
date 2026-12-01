# -*- coding: utf-8 -*-
"""称呼池自检：昵称与称呼既可以绑定在行内，也可以解耦成独立抽取。

用法：``python tests/check_appellation_pool.py``
纯逻辑，不建窗口、不联网。

行为锁：
- 称呼列三种取值：文本＝行内绑定，空＝从池抽，``NONE``＝明确不给；
- 昵称列写 ``NONE`` 的行只提供称呼，不参与掷昵称；
- 行内称呼本身也是池的一条；纯称呼行的 ``NONE`` 是一条「留空」权重；
- 解耦的称呼用自己那条的槽位，不跟昵称共槽；绑定才共槽；
- 池为空时解耦行留空；解耦抽到的称呼与昵称相同也留空；
- 行内绑定原样保留：``{1}`` / ``{1}`` 这种自绑定掷出的称呼就等于昵称，
  不按撞名置空（作者写成同一个值就是要她这么被叫）；
- 池按 ``appellation_weight`` 加权，缺列按 1，非正数不入池；
- 昵称权重非正的行整行停用，既不掷也不入池。
"""

import csv
import os
import random
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import services.creation_service as creation_service  # noqa: E402
from persistence.name_repo import (  # noqa: E402
    APPEL_BOUND, APPEL_NONE, APPEL_POOL, AppellationEntry, NameRepo, NickEntry,
    NONE, _parse_row)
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


def parse(**cells):
    """一行昵称表的字典 → (昵称条目, 池条目)。"""
    return _parse_row({key: value for key, value in cells.items()})


# ---------------- 1. 单元格三态 ----------------

nick, pool = parse(nick="迷路的天使", appellation="小爱", nick_weight="1")
check("称呼列有文本：行内绑定",
      nick is not None and nick.appellation_mode == APPEL_BOUND
      and nick.appellation == "小爱", str(nick))
check("行内称呼同时进池", pool is not None and pool.text == "小爱", str(pool))

nick, pool = parse(nick="迷路的天使", appellation="", nick_weight="1")
check("称呼列空：从池独立抽",
      nick is not None and nick.appellation_mode == APPEL_POOL
      and nick.appellation == "" and pool is None, str((nick, pool)))

nick, pool = parse(nick="迷路的天使", appellation=NONE, nick_weight="1")
check("称呼列 NONE：明确不给，且不入池",
      nick is not None and nick.appellation_mode == APPEL_NONE
      and nick.appellation == "" and pool is None, str((nick, pool)))

nick, pool = parse(nick=NONE, appellation="阿枝", nick_weight="1")
check("昵称列 NONE：这行不是昵称，只提供称呼",
      nick is None and pool is not None and pool.text == "阿枝", str((nick, pool)))

nick, pool = parse(nick=NONE, appellation=NONE, nick_weight="1")
check("两列都是 NONE：池里一条「留空」",
      nick is None and pool is not None and pool.text == "", str((nick, pool)))

nick, pool = parse(nick="", appellation="阿枝")
check("昵称为空的行整行跳过（旧行为）", nick is None and pool is None)

nick, pool = parse(nick="{1}月", appellation="{2}酱", nick_weight="1",
                   substitute_1="甲")
check("称呼槽缺候选：这行按不给称呼处理，不回落到池",
      nick is not None and nick.appellation_mode == APPEL_NONE and pool is None,
      str((nick, pool)))

nick, pool = parse(nick="{2}月", appellation="阿枝", nick_weight="1")
check("昵称槽缺候选：整行跳过", nick is None and pool is None)

nick, pool = parse(nick="停用行", appellation="小爱", nick_weight="0")
check("昵称权重 0：整行停用，既不掷也不入池",
      nick is None and pool is None, str((nick, pool)))

nick, pool = parse(nick="迷路的天使", appellation="小爱", nick_weight="1",
                   appellation_weight="2.5")
check("appellation_weight 决定池权重", pool is not None and pool.weight == 2.5,
      str(pool))
nick, pool = parse(nick="迷路的天使", appellation="小爱", nick_weight="1")
check("池权重缺列按 1", pool is not None and pool.weight == 1.0, str(pool))
nick, pool = parse(nick="迷路的天使", appellation="小爱", nick_weight="1",
                   appellation_weight="0")
check("池权重 0 不入池", pool is None, str(pool))


# ---------------- 2. 掷骰决定链 ----------------

class FakeNameRepo:
    """只实现 CreationService 用到的两个读取接口。"""

    def __init__(self, nicks=(), pool=(), surnames=("王",), names=("静",)):
        self.nicks = list(nicks)
        self.pool = list(pool)
        self.surnames = list(surnames)
        self.names = list(names)

    def load(self, group=None):
        return (self.surnames, [1.0] * len(self.surnames),
                self.names, self.nicks)

    def load_appellations(self, group=None):
        return self.pool


def roll(nicks=(), pool=(), surnames=("王",), names=("静",)):
    CreationService.reset_nick_window()
    return CreationService(name_repo=FakeNameRepo(
        nicks, pool, surnames, names)).generate_random_name_nick()


class LegacyNameRepo:
    """没有 load_appellations 的旧读取器：按空池处理。"""

    def load(self, group=None):
        return ["王"], [1.0], ["静"], [NickEntry("固定昵称", 1, {}, "", "", APPEL_POOL)]


name, nick, appellation = CreationService(
    name_repo=LegacyNameRepo()).generate_random_name_nick()
check("旧读取器没有称呼池：解耦行留空",
      nick == "固定昵称" and appellation == "", str((nick, appellation)))

_pairs = set()
for seed in range(20):
    random.seed(seed)
    name, nick, appellation = roll(
        nicks=(NickEntry("{1}的甜度表", 1, {1: ("Rei", "Mio")}, "", "{1}",
                         APPEL_BOUND),))
    _pairs.add((nick, appellation))
check("绑定：昵称与称呼共用一次填槽",
      _pairs == {("Rei的甜度表", "Rei"), ("Mio的甜度表", "Mio")}, str(_pairs))

random.seed(0)
name, nick, appellation = roll(
    nicks=(NickEntry("{1}观察室", 1, {1: ("甲",)}, "", "", APPEL_POOL),),
    pool=(AppellationEntry("{1}酱", 1, {1: ("乙",)}),))
check("解耦：称呼用自己那条的槽位，不跟昵称共槽",
      nick == "甲观察室" and appellation == "乙酱",
      str((nick, appellation)))

name, nick, appellation = roll(
    nicks=(NickEntry("固定昵称", 1, {}, "", "", APPEL_NONE),),
    pool=(AppellationEntry("阿枝", 1),))
check("明确不给：池里有东西也给空",
      nick == "固定昵称" and appellation == "", str((nick, appellation)))

name, nick, appellation = roll(nicks=(NickEntry("固定昵称", 1, {}, "", "", APPEL_POOL),))
check("池为空：解耦行留空", nick == "固定昵称" and appellation == "")

name, nick, appellation = roll(
    nicks=(NickEntry("{1}", 1, {1: ("同名",)}, "", "", APPEL_POOL),),
    pool=(AppellationEntry("{1}", 1, {1: ("同名",)}),))
check("解耦抽到的称呼与昵称相同：置空", nick == "同名" and appellation == "",
      str((nick, appellation)))

name, nick, appellation = roll(
    nicks=(NickEntry("{1}", 1, {1: ("林欣玉",)}, "", "{1}", APPEL_BOUND),))
check("行内自绑定：称呼与昵称同名也保留，不置空",
      nick == "林欣玉" and appellation == "林欣玉",
      str((nick, appellation)))

name, nick, appellation = roll(
    nicks=(NickEntry("墨羽", 1, {}, "", "墨羽", APPEL_BOUND),))
check("行内绑定写死同名：原样保留", appellation == "墨羽", appellation)

random.seed(0)
name, nick, appellation = roll(
    nicks=(NickEntry("固定昵称", 1, {}, "", "", APPEL_POOL),),
    pool=(AppellationEntry("{given}", 1),), names=("静",))
check("池里的称呼也吃 {given}", appellation == "静", appellation)


# ---------------- 3. 池的近距防重 ----------------

_origin_window = creation_service.appellation_anti_repeat_window
creation_service.appellation_anti_repeat_window = lambda: 2
try:
    CreationService.reset_nick_window()
    _service = CreationService(name_repo=FakeNameRepo(
        [NickEntry("固定昵称", 1, {}, "", "", APPEL_POOL)],
        [AppellationEntry("甲", 1), AppellationEntry("乙", 1),
         AppellationEntry("丙", 1)]))
    _drawn = [_service.generate_random_name_nick()[2] for _ in range(3)]
    check("池按窗口防重：连续三次不重复", len(set(_drawn)) == 3, str(_drawn))
finally:
    creation_service.appellation_anti_repeat_window = _origin_window
    CreationService.reset_nick_window()


# ---------------- 4. 整表读一遍 ----------------

_temp = tempfile.mkdtemp(prefix="appellation_pool_")
_names_path = os.path.join(_temp, "names.csv")
_nicks_path = os.path.join(_temp, "nicks.csv")
with open(_names_path, "w", encoding="utf-8-sig", newline="") as handle:
    csv.writer(handle).writerows([["surname", "ppm", "name"], ["王", "1", "静"]])
with open(_nicks_path, "w", encoding="utf-8-sig", newline="") as handle:
    csv.writer(handle).writerows([
        ["nick", "appellation", "nick_note", "nick_weight",
         "substitute_1", "substitute_2", "substitute_3"],
        ["固定昵称", "", "疏冷｜1｜自造｜解耦行", "1", "", "", ""],
        [NONE, "阿枝", "只作称呼的旧称", "1", "", "", ""],
        [NONE, NONE, "留空：她没给称呼", "3", "", "", ""],
    ])

_original_resolve, _original_nicks = NameRepo.resolve, NameRepo.resolve_nicks
NameRepo.resolve = lambda self, group=None: _names_path
NameRepo.resolve_nicks = lambda self, group=None: _nicks_path
try:
    _repo = NameRepo()
    _nicks = _repo.load("temp")[3]
    _pool = _repo.load_appellations("temp")
    check("整表：NONE 昵称行不进抽取，称呼进池",
          [n.text for n in _nicks] == ["固定昵称"]
          and sorted(p.text for p in _pool) == ["", "阿枝"],
          str(([n.text for n in _nicks], [p.text for p in _pool])))

    CreationService.reset_nick_window()
    _service = CreationService(name_repo=NameRepo(), material_table="temp")
    _origin_pool_window = creation_service.appellation_anti_repeat_window
    creation_service.appellation_anti_repeat_window = lambda: 0
    try:
        _drawn = [_service.generate_random_name_nick()[2] for _ in range(400)]
    finally:
        creation_service.appellation_anti_repeat_window = _origin_pool_window
    check("整表：解耦行只从池里取，留空条目按权重出现",
          set(_drawn) == {"", "阿枝"}, str(set(_drawn)))
    check("整表：留空条目 3:1 的权重确实更高",
          2.4 < _drawn.count("") / max(1, _drawn.count("阿枝")) < 3.6,
          str((_drawn.count(""), _drawn.count("阿枝"))))
finally:
    NameRepo.resolve, NameRepo.resolve_nicks = _original_resolve, _original_nicks
    CreationService.reset_nick_window()
    shutil.rmtree(_temp, ignore_errors=True)


# ---------------- 5. 内置表 ----------------

_repo = NameRepo()
_surnames, _weights, _names, _nicks = _repo.load("default")
_pool = _repo.load_appellations("default")
check("内置表的昵称行与称呼池都读得出来",
      len(_nicks) > 100 and len(_pool) >= 10,
      str((len(_nicks), len(_pool))))
check("内置表里带称呼的行按绑定读",
      all(n.appellation_mode in (APPEL_BOUND, APPEL_POOL, APPEL_NONE)
          for n in _nicks))
check("内置表没有昵称为 NONE 的行漏进抽取",
      all(n.text.strip() and n.text != NONE for n in _nicks))

CreationService.reset_nick_window()
_service = CreationService(material_table="default")
_rolled = [_service.generate_random_name_nick() for _ in range(20)]
check("内置表连掷 20 次都有昵称",
      all(nick for _name, nick, _app in _rolled))
_same_bind = [n for n in _nicks
              if n.appellation_mode == APPEL_BOUND and n.text == n.appellation]
check("内置表里存在自绑定行（昵称即称呼）", len(_same_bind) > 0, str(len(_same_bind)))
if _same_bind:
    CreationService.reset_nick_window()
    _svc_same = CreationService(name_repo=FakeNameRepo([_same_bind[0]]))
    _same_rolled = [_svc_same.generate_random_name_nick() for _ in range(3)]
    check("内置表自绑定行掷出的称呼等于昵称且非空",
          all(app and app == nick for _name, nick, app in _same_rolled),
          str(_same_rolled))

print()
if failures:
    print(f"[check_appellation_pool] FAILED {len(failures)}/{total}: "
          + "; ".join(failures))
    sys.exit(1)
print(f"[check_appellation_pool] PASSED {total}/{total}")
