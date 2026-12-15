# -*- coding: utf-8 -*-
"""副本产物归位迁移自检：只搬旧档、指针跟改、幂等、不误伤其它产物。

用法：``python tests/check_migrate_sessions.py``
只碰系统临时目录。
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_report_path = os.path.join(tempfile.mkdtemp(prefix="migrate_sessions_check_"), "report.txt")
_log = open(_report_path, "w", encoding="utf-8")
sys.stdout = _log
sys.stderr = _log

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


from paths import DUNGEON_RECORDS_DIR  # noqa: E402
from persistence.json_store import write_json_atomic  # noqa: E402
from services.migration_sessions import (INFO_NAME, OLD_REPLAY_DIR,  # noqa: E402
                                         OLD_REPORT_DIR, apply, preview)

tmp = tempfile.mkdtemp(prefix="migrate_sessions_")
data_dir = os.path.join(tmp, "data")
alice = os.path.join(data_dir, "archives", "alice")
old_replay_dir = os.path.join(alice, OLD_REPLAY_DIR)
old_report_dir = os.path.join(alice, OLD_REPORT_DIR)
records_dir = os.path.join(alice, DUNGEON_RECORDS_DIR)
os.makedirs(old_replay_dir, exist_ok=True)
os.makedirs(old_report_dir, exist_ok=True)

abs_old = os.path.join(old_replay_dir, "alice_回放_1.replay.json")
rel_old = os.path.join("data", "archives", "alice", OLD_REPLAY_DIR,
                       "alice_回放_2.replay.json")
challenge_path = os.path.join("data", "user", "replays", "challenge.replay.json")
info_path = os.path.join(alice, INFO_NAME)
write_json_atomic(info_path, {
    "giantess_id": "alice", "name": "爱丽丝",
    "achieved_endings": [
        {"name": "结局一", "replay_path": abs_old},
        {"name": "结局二", "replay_path": rel_old},
        {"name": "挑战", "replay_path": challenge_path},
    ],
})
for path in (abs_old, os.path.join(old_replay_dir, "alice_回放_2.replay.json"),
             os.path.join(data_dir, "user", "replays", "challenge.replay.json")):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("[]")
measure_report = os.path.join(old_report_dir, "alice_报告_1.txt")
dungeon_report = os.path.join(old_report_dir, "alice_副本报告_2.txt")
for path in (measure_report, dungeon_report):
    with open(path, "w", encoding="utf-8") as f:
        f.write("内容")

# ---------------- 1. 预览不碰磁盘 ----------------
plan = preview(data_dir)
check("预览列出变更", len(plan.changes) >= 4, len(plan.changes))
check("预览不搬文件", os.path.isfile(abs_old))
check("预览不改 info.json",
      json.load(open(info_path, encoding="utf-8"))["achieved_endings"][0]["replay_path"] == abs_old)

# ---------------- 2. 落盘 ----------------
result = apply(data_dir)
check("回放搬到副本记录",
      os.path.isfile(os.path.join(records_dir, "alice_回放_1.replay.json")))
check("第二份回放也搬走",
      os.path.isfile(os.path.join(records_dir, "alice_回放_2.replay.json")))
check("旧回放目录已移除", not os.path.exists(old_replay_dir))
check("副本报告搬到副本记录",
      os.path.isfile(os.path.join(records_dir, "alice_副本报告_2.txt")))
check("测量报告留在报告目录", os.path.isfile(measure_report))
check("挑战回放不被搬动",
      os.path.isfile(os.path.join(data_dir, "user", "replays", "challenge.replay.json")))

moved = json.load(open(info_path, encoding="utf-8"))["achieved_endings"]
check("绝对路径指针跟改",
      moved[0]["replay_path"] == os.path.join(records_dir, "alice_回放_1.replay.json"),
      moved[0]["replay_path"])
check("相对路径指针跟改",
      moved[1]["replay_path"] == os.path.join("data", "archives", "alice",
                                              DUNGEON_RECORDS_DIR, "alice_回放_2.replay.json"),
      moved[1]["replay_path"])
check("挑战指针不动", moved[2]["replay_path"] == challenge_path, moved[2]["replay_path"])
check("info.json 留 .bak",
      json.load(open(info_path + ".bak", encoding="utf-8"))["achieved_endings"][0]["replay_path"] == abs_old)

# ---------------- 3. 幂等 ----------------
again = apply(data_dir)
check("重复执行 0 处变更", not again.changes, again.changes)
check("重复执行无人工项", not again.manual, again.manual)
check("重复执行后文件仍在",
      os.path.isfile(os.path.join(records_dir, "alice_回放_1.replay.json")))

# ---------------- 结论 ----------------
_log.flush()
sys.stdout = sys.__stdout__
sys.stderr = sys.__stderr__
if failures:
    print(f"[check_migrate_sessions] FAILED {len(failures)}/{total}: {failures}")
else:
    print(f"[check_migrate_sessions] PASSED {total}/{total}")
print(f"[check_migrate_sessions] report: {_report_path}")
sys.exit(1 if failures else 0)
