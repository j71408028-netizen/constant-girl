# -*- coding: utf-8 -*-
"""姓名三段自检：姓 / 名 / 末段各自收集、各自加权，NONE 贡献空候选，
整表 sep 决定拼接；旧三列表与旧四元组接口保持兼容。

用法：``python tests/check_name_parts.py``
纯逻辑，不建窗口、不联网；临时 CSV 只写系统临时目录。
"""

import csv
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from persistence.name_repo import NameData, NameRepo, NickEntry  # noqa: E402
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


def load_parts(header, rows):
    """写一张临时姓名表，走 NameRepo.load_parts 读出来。"""
    folder = tempfile.mkdtemp(prefix="cg_name_parts_")
    try:
        names_path = os.path.join(folder, "names.csv")
        with open(names_path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(rows)
        repo = NameRepo()
        repo.resolve = lambda group=None: names_path
        repo.resolve_nicks = lambda group=None: os.path.join(folder, "nicks.csv")
        return repo.load_parts()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class FakePartsRepo:
    """只实现新三段接口，用来锁服务层的抽取与拼接。"""

    def __init__(self, data):
        self.data = data

    def load_parts(self, group=None):
        return self.data


# ---------------- 1. 旧三列表 ----------------

_old = load_parts(
    ["surname", "ppm", "name"],
    [["王", "2", "静"], ["", "", "安"]],
)
check("旧表仍读出姓池与名池",
      _old.surnames == ["王"] and _old.surname_weights == [2.0]
      and _old.names == ["静", "安"], str(_old))
check("旧表名等权、无末段、无分隔",
      _old.name_weights == [1.0, 1.0] and _old.lasts == []
      and _old.last_weights == [] and _old.sep == "", str(_old))

# ---------------- 2. 新三段表 ----------------

_new = load_parts(
    ["surname", "ppm", "name", "name_ppm", "last", "last_ppm", "sep"],
    [
        ["Sylvia", "2", "NONE", "1", "Evergreen", "3", "SPACE"],
        ["", "", "June", "2", "", "", ""],
    ],
)
check("三段候选分别收集",
      _new.surnames == ["Sylvia"] and _new.names == ["", "June"]
      and _new.lasts == ["Evergreen"], str(_new))
check("三段权重分别收集",
      _new.surname_weights == [2.0] and _new.name_weights == [1.0, 2.0]
      and _new.last_weights == [3.0], str(_new))
check("SPACE 映射成空格",
      _new.sep == " ", repr(_new.sep))

_dot = load_parts(
    ["surname", "ppm", "name", "name_ppm", "last", "last_ppm", "sep"],
    [["Sylvia", "1", "", "1", "Evergreen", "1", "·"]],
)
check("其他分隔符按字面值", _dot.sep == "·", repr(_dot.sep))

_empty = load_parts(
    ["surname", "ppm", "name", "name_ppm", "last", "last_ppm", "sep"],
    [["", "1", "", "1", "Evergreen", "1", ""]],
)
check("空单元格不贡献候选",
      _empty.surnames == [] and _empty.names == []
      and _empty.lasts == ["Evergreen"], str(_empty))

_none = load_parts(
    ["surname", "ppm", "name", "name_ppm", "last", "last_ppm", "sep"],
    [["NONE", "1", "NONE", "1", "NONE", "1", ""]],
)
check("NONE 贡献空候选而不是跳过",
      _none.surnames == [""] and _none.names == [""]
      and _none.lasts == [""], str(_none))

_zero = load_parts(
    ["surname", "ppm", "name", "name_ppm", "last", "last_ppm", "sep"],
    [["王", "0", "静", "-1", "末", "abc", ""]],
)
check("非正权重不入场，坏权重按 1",
      _zero.surnames == [] and _zero.names == []
      and _zero.lasts == ["末"] and _zero.last_weights == [1.0],
      str(_zero))

# ---------------- 3. 服务层：按权重抽与拼接 ----------------

_random = FakePartsRepo(NameData(
    surnames=["王"], surname_weights=[1.0],
    names=["甲", "乙"], name_weights=[0.0, 1.0],
    lasts=[], last_weights=[], sep="",
))
_name, _nick, _appellation = CreationService(
    name_repo=_random).generate_random_name_nick()
check("名按自己的权重抽（0 权不入场）", _name == "王乙", _name)

_west = FakePartsRepo(NameData(
    surnames=["Sylvia"], surname_weights=[1.0],
    names=[""], name_weights=[1.0],
    lasts=["Evergreen"], last_weights=[1.0],
    nicks=[NickEntry("{sur} {last}", 1)],
    sep=" ",
))
_name, _nick, _appellation = CreationService(
    name_repo=_west).generate_random_name_nick()
check("空名段不留下多余分隔符",
      _name == "Sylvia Evergreen", _name)
check("昵称占位符取同一轮的三段",
      _nick == "Sylvia Evergreen", _nick)

_no_last = FakePartsRepo(NameData(
    surnames=["Sylvia"], surname_weights=[1.0],
    names=[], name_weights=[],
    lasts=[], last_weights=[], sep=" ",
))
_name, _nick, _appellation = CreationService(
    name_repo=_no_last).generate_random_name_nick()
check("末段为空时不留尾随分隔符", _name == "Sylvia", _name)

# ---------------- 4. 占位符 ----------------

_resolve = CreationService.resolve_nick_placeholders
check("last 占位符单独可用",
      _resolve("{sur}·{last}", "Sylvia", "", "Evergreen")
      == "Sylvia·Evergreen")
check("last 为空时替换成空串",
      _resolve("{sur}[{last}]", "Sylvia", "", "") == "Sylvia[]")
check("旧调用仍只传姓与名",
      _resolve("{sur}{given}", "王", "静") == "王静")

# ---------------- 5. 旧 load 接口 ----------------

_folder = tempfile.mkdtemp(prefix="cg_name_parts_")
try:
    _path = os.path.join(_folder, "names.csv")
    with open(_path, "w", encoding="utf-8-sig", newline="") as _handle:
        _writer = csv.writer(_handle)
        _writer.writerow(["surname", "ppm", "name", "name_ppm", "last", "last_ppm", "sep"])
        _writer.writerow(["王", "1", "静", "1", "末", "1", ""])
    _repo = NameRepo()
    _repo.resolve = lambda group=None: _path
    _repo.resolve_nicks = lambda group=None: os.path.join(_folder, "nicks.csv")
    _legacy = _repo.load()
    check("旧 load 四元组仍可用",
          len(_legacy) == 4 and _legacy[0] == ["王"] and _legacy[2] == ["静"],
          str(_legacy))
finally:
    shutil.rmtree(_folder, ignore_errors=True)

# ---------------- 结论 ----------------

if failures:
    print(f"[check_name_parts] FAILED {len(failures)}/{total}: {failures}")
    sys.exit(1)
print(f"[check_name_parts] PASSED {total}/{total}")
