"""角色档案副本产物归位的一次性迁移（幂等）。

旧档把回放写在 ``<角色>/回放/``、副本报告写在 ``<角色>/报告/``；新档两者
都进 ``<角色>/副本记录/``，档案只读「报告/」。本模块把旧位置的文件搬过去，
并把 ``info.json`` 里 ``achieved_endings[].replay_path`` 指到新位置。挑战 /
无角色的 ``data/user/replays`` 不属于任何角色，不在此列。

每项落盘走 ``os.replace``（同目录）与 ``write_json_atomic``，因此重复执行
第二次必须是 0 处变更；目标同名已存在时留人工清单，不覆盖。
"""

import os

from paths import DUNGEON_RECORDS_DIR
from persistence.json_store import load_json_with_backup, write_json_atomic

OLD_REPLAY_DIR = "回放"
OLD_REPORT_DIR = "报告"
REPORT_MARK = "副本报告"
INFO_NAME = "info.json"


class Migration:
    """一次迁移：``apply=False`` 时只记变更，不碰磁盘。"""

    def __init__(self, data_dir: str, apply: bool):
        self.data_dir = data_dir
        self.apply = apply
        self.changes = []
        self.manual = []

    def note(self, detail: str):
        self.changes.append(detail)
        # 用 ASCII 标记：GBK 控制台打不出 ✓，预览 / --apply 都不能因此中断
        print(("  [x] " if self.apply else "  [ ] ") + detail)

    def manual_add(self, target: str, issue: str, advice: str = ""):
        entry = (os.path.normpath(target), issue, advice)
        if entry not in self.manual:
            self.manual.append(entry)
            print(f"  ! {entry[0]} —— {issue}")


def _move_file(m: Migration, src: str, dst: str, label: str):
    """搬一个文件；目标已存在就不覆盖，交给人工清单。"""
    if not os.path.isfile(src):
        return
    if os.path.exists(dst):
        m.manual_add(src, f"目标已存在，未覆盖（{label}）", "人工确认后再删旧文件")
        return
    if m.apply:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
    m.note(f"{label}：{src} → {dst}")


def _retarget(m: Migration, info_path: str):
    """把结局索引里的回放指针从「回放」段改到「副本记录」。"""
    info = load_json_with_backup(info_path)
    if not isinstance(info, dict):
        return
    endings = info.get("achieved_endings")
    if not isinstance(endings, list):
        return
    changed = False
    for record in endings:
        if not isinstance(record, dict):
            continue
        path = record.get("replay_path")
        if not isinstance(path, str) or not path:
            continue
        sep = "\\" if "\\" in path else "/"
        parts = path.replace("\\", "/").split("/")
        if len(parts) < 2 or parts[-2] != OLD_REPLAY_DIR:
            continue
        parts[-2] = DUNGEON_RECORDS_DIR
        updated = sep.join(parts)
        record["replay_path"] = updated
        changed = True
        m.note(f"结局回放指针：{path} → {updated}")
    if changed and m.apply:
        write_json_atomic(info_path, info)


def _migrate_character(m: Migration, char_dir: str):
    records_dir = os.path.join(char_dir, DUNGEON_RECORDS_DIR)

    old_replay = os.path.join(char_dir, OLD_REPLAY_DIR)
    if os.path.isdir(old_replay):
        for name in sorted(os.listdir(old_replay)):
            src = os.path.join(old_replay, name)
            if os.path.isfile(src):
                _move_file(m, src, os.path.join(records_dir, name), "回放")
        # 只删已经搬空的旧目录，不递归、不碰其它文件
        if m.apply and os.path.isdir(old_replay) and not os.listdir(old_replay):
            os.rmdir(old_replay)

    old_report = os.path.join(char_dir, OLD_REPORT_DIR)
    if os.path.isdir(old_report):
        for name in sorted(os.listdir(old_report)):
            if REPORT_MARK not in name or not name.endswith(".txt"):
                continue
            src = os.path.join(old_report, name)
            if os.path.isfile(src):
                _move_file(m, src, os.path.join(records_dir, name), "副本报告")

    # 文件可能已搬过、只剩指针没改，因此无条件走一次
    _retarget(m, os.path.join(char_dir, INFO_NAME))


def _run(m: Migration):
    archives = os.path.join(m.data_dir, "archives")
    if not os.path.isdir(archives):
        print("没有 archives/ 目录，无需迁移")
        return
    for name in sorted(os.listdir(archives)):
        char_dir = os.path.join(archives, name)
        if (not os.path.isdir(char_dir)
                or not os.path.isfile(os.path.join(char_dir, INFO_NAME))):
            continue
        _migrate_character(m, char_dir)


def preview(data_dir: str) -> Migration:
    """预览（不碰磁盘），返回计划变更与人工清单。"""
    m = Migration(data_dir, apply=False)
    _run(m)
    return m


def apply(data_dir: str) -> Migration:
    """落盘执行，返回结果；重复执行应为 0 处变更。"""
    m = Migration(data_dir, apply=True)
    _run(m)
    return m


def report_markdown(m: Migration, applied: bool) -> str:
    """把一次迁移（预览或落盘）的变更与人工清单渲染成 Markdown。"""
    lines = ["# 副本产物归位迁移清单", "",
             f"- 数据目录：`{m.data_dir}`",
             f"- 模式：{'已落盘' if applied else '预览（未落盘）'}",
             f"- 变更：{len(m.changes)} 处",
             f"- 需人工处理：{len(m.manual)} 项", ""]
    if m.changes:
        lines += ["## 变更明细", ""]
        lines += [f"- {detail}" for detail in m.changes]
        lines.append("")
    if m.manual:
        lines += ["## 需人工处理", "", "| 对象 | 问题 | 建议 |", "|---|---|---|"]
        lines += ["| " + " | ".join(x.replace("|", "\\|") for x in entry) + " |"
                  for entry in m.manual]
        lines.append("")
    return "\n".join(lines)
