# -*- coding: utf-8 -*-
"""档案隐私守卫：化名、词表替换与残留确认门。

用法：``python tests/check_archive_privacy.py``
只跑纯逻辑，不建窗口、不联网；数据目录走系统临时目录，不碰 data/。

覆盖设计（identity-and-archive §3.2/§6）：
- 通讯节选与「相关创作」里玩家一律以化名出现：用户名、身份名（含 former_labels）、
  身份标签、她对玩家的称呼都不进成品；
- 化名确定性（同一身份任何时间都是同一个编号）与跨身份不关联，并带本地私有盐；
- 副本正文不参与：档案源码不 import 副本回放，也不读 副本记录/；
- 替换后仍能查到词条时抛确认异常（不静默导出），关闭通讯收录且无相关创作时
  两栏都不出现，也不跑词表扫描。
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_report_path = os.path.join(
    tempfile.mkdtemp(prefix="archive_privacy_"), "report.txt")
_log = open(_report_path, "w", encoding="utf-8")
sys.stdout = _log
sys.stderr = _log

failures = []
total = 0


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


import ast  # noqa: E402
import json  # noqa: E402

from core.models import ChatMessage, ChatState, CharacterSnapshot  # noqa: E402
from persistence.chat_repo import ChatRepo  # noqa: E402
from services.character.archive_export import (  # noqa: E402
    ArchiveResidueError, _publish_alias, export_character_mhtml)

_USER_NAME = "张三"
_ID_LABEL = "夜班的我"
_ID_OLD_LABEL = "阿夜"
_ID_TAG = "同事"
_ID = "idnight01"


def _root():
    return tempfile.mkdtemp(prefix="archive_privacy_data_")


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def _seed_user(root, include_chats=True, world_history=True):
    _write_json(os.path.join(root, "user", "settings.json"), {
        "user_name": _USER_NAME,
        "archive_include_chats": include_chats,
        "world_history_enabled": world_history,
    })
    _write_json(os.path.join(root, "user", "identities.json"), {
        "claims": {"": _ID},
        "custom": [
            {"id": "default", "label": "默认身份", "world": ""},
            {"id": _ID, "label": _ID_LABEL, "world": "TH",
             "former_labels": [_ID_OLD_LABEL], "tags": [_ID_TAG]},
        ],
    })


def _seed_chat(root, giantess_id, identity_id, texts, user_nick=""):
    repo = ChatRepo(root)
    repo.save(ChatState(
        giantess_id=giantess_id, identity_id=identity_id, user_nick=user_nick,
        messages=[ChatMessage(role=role, text=text)
                  for role, text in texts]))


def _state(giantess_id="g1", name="档案娘", **kwargs):
    return CharacterSnapshot(giantess_id=giantess_id, name=name, height=30.0,
                             **kwargs)


def _export(state, root, name="档案.html", **kwargs):
    path = os.path.join(root, name)
    result = export_character_mhtml(state, path, data_dir=root, **kwargs)
    with open(path, "r", encoding="utf-8") as f:
        return result, f.read()


# ---------------- 1. 化名本身 ----------------
_account = "a1b2c3d4e5f60718"
_alias_default = _publish_alias(_account, "default")
check("化名形如 K-xxxx",
      _alias_default.startswith("K-") and len(_alias_default) == 6,
      _alias_default)
check("同一身份恒同号", _publish_alias(_account, "default") == _alias_default)
check("不同身份不同号", _publish_alias(_account, "abc") != _publish_alias(_account, "abd"))
check("换盐换号（不同玩家/账号不撞号）",
      _publish_alias(_account, "default") != _publish_alias("ffffffff0000", "default"))

# ---------------- 2. 通讯节选脱敏 ----------------
root = _root()
_seed_user(root)
_seed_chat(root, "g1", "default", [
    ("user", f"{_USER_NAME}来报到，{_ID_OLD_LABEL}就是我"),
    ("char", f"{_ID_OLD_LABEL}，你说的「{_ID_LABEL}」是什么意思"),
    ("user", "别把我当同事看"),
])
_seed_chat(root, "g1", _ID, [
    ("user", f"我是{_ID_LABEL}"),
    ("char", "知道了"),
], user_nick="阿夜")
result, doc = _export(_state(), root)
check("通讯节选已收录", result.chat_threads == 2 and result.chat_messages > 0,
      f"{result.chat_threads} 块 / {result.chat_messages} 条")
for term in (_USER_NAME, _ID_LABEL, _ID_OLD_LABEL, _ID_TAG):
    check(f"成品不含「{term}」", term not in doc)
check("成品含化名编号", "K-" in doc)
check("两个线程两个编号", len(set(result.aliases)) == 2, result.aliases)
check("摘要带化名", "化名" in result.summary(), result.summary())
check("一条线程一块", doc.count("<div class='chat-thread'>") == 2,
      doc.count("<div class='chat-thread'>"))

# 同上再导一次：化名的确定性跨导出成立
_, doc_again = _export(_state(), root, name="档案2.html")
check("重复导出化名不变",
      all(alias in doc_again for alias in result.aliases), result.aliases)

# ---------------- 3. 残留门禁 ----------------
report_dir = os.path.join(root, "archives", "g1", "报告")
os.makedirs(report_dir, exist_ok=True)
with open(os.path.join(report_dir, "档案娘_报告_20260101000000.txt"),
          "w", encoding="utf-8") as f:
    f.write(f"观测员：{_USER_NAME}\n身高：30 米\n")
blocked_path = os.path.join(root, "残留.html")
try:
    export_character_mhtml(_state(), blocked_path, data_dir=root)
    raised = None
except ArchiveResidueError as e:
    raised = e
check("词表外的名字触发确认", raised is not None)
check("残留报告栏目与次数",
      raised is not None and any(h["section"] == "测量报告" for h in raised.hits),
      raised.hits if raised else None)
check("未确认时不落盘", not os.path.exists(blocked_path))
if raised is not None:
    from services.character.archive_export import residue_prompt
    prompt = residue_prompt(raised.hits)
    check("确认文案含栏目与次数", "测量报告" in prompt and "处" in prompt, prompt[:80])

result_ok, _ = _export(_state(), root, name="残留确认后.html", allow_residue=True)
check("确认后照常导出", os.path.exists(result_ok.path))

# ---------------- 4. 关掉通讯收录 ----------------
root_off = _root()
_seed_user(root_off, include_chats=False)
_seed_chat(root_off, "g1", "default", [("user", f"我是{_USER_NAME}")])
report_off = os.path.join(root_off, "archives", "g1", "报告")
os.makedirs(report_off, exist_ok=True)
with open(os.path.join(report_off, "档案娘_报告_20260101000000.txt"),
          "w", encoding="utf-8") as f:
    f.write(f"观测员：{_USER_NAME}\n")
result_off, doc_off = _export(_state(), root_off, name="不收录.html")
check("关闭后无通讯栏",
      'class="section sec-hidden" id="chats"' in doc_off
      and result_off.chat_messages == 0)
check("关闭后不跑词表扫描（不因报告里的名字拦下）",
      result_off.path and os.path.exists(result_off.path))

# ---------------- 5. 身份文件读不出来 ----------------
root_broken = _root()
_seed_user(root_broken)
_seed_chat(root_broken, "g1", "default", [("user", "你好")])
with open(os.path.join(root_broken, "user", "identities.json"),
          "w", encoding="utf-8") as f:
    f.write("{broken")
result_broken, doc_broken = _export(_state(), root_broken, name="坏身份.html")
check("身份文件损坏时跳过通讯栏",
      result_broken.chat_messages == 0
      and 'class="section sec-hidden" id="chats"' in doc_broken)

# ---------------- 相关创作：同一套词表与残留门 ----------------
root_c = _root()
_seed_user(root_c)
_creation_text = (f"{_USER_NAME}与{_ID_LABEL}并肩，{_ID_OLD_LABEL}笑了；"
                  f"她是{_ID_TAG}。")
result_c, doc_c = _export(
    _state(achieved_endings=[{"name": "落幕",
                              "achieved_at": "2026-05-02T09:00:00",
                              "ending_text": _creation_text}]),
    root_c, name="创作.html")
check("相关创作已收录", result_c.creation_count == 1
      and "creation-item" in doc_c, result_c.creation_count)
for term in (_USER_NAME, _ID_LABEL, _ID_OLD_LABEL, _ID_TAG):
    check(f"相关创作不含「{term}」", term not in doc_c)
check("相关创作以化名呈现", "K-" in doc_c)
check("摘要报相关创作篇数", "相关创作" in result_c.summary(), result_c.summary())

root_c2 = _root()
_seed_user(root_c2, include_chats=False)
report_c2 = os.path.join(root_c2, "archives", "g1", "报告")
os.makedirs(report_c2, exist_ok=True)
with open(os.path.join(report_c2, "档案娘_报告_20260101000000.txt"),
          "w", encoding="utf-8") as f:
    f.write(f"观测员：{_USER_NAME}\n")
blocked_c = os.path.join(root_c2, "创作残留.html")
try:
    export_character_mhtml(
        _state(achieved_endings=[{"name": "落幕",
                                  "achieved_at": "2026-05-02T09:00:00",
                                  "ending_text": "平静的收尾"}]),
        blocked_c, data_dir=root_c2)
    raised_c = None
except ArchiveResidueError as e:
    raised_c = e
check("有相关创作时即使关通讯也跑扫描", raised_c is not None)
check("残留归因到测量报告",
      raised_c is not None and any(
          h["section"] == "测量报告" and h["term"] == _USER_NAME
          for h in raised_c.hits),
      raised_c.hits if raised_c else None)
check("未确认时不落盘", not os.path.exists(blocked_c))

# ---------------- 6. 层边界 ----------------
source = open(os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "services", "character",
    "archive_export.py"), "r", encoding="utf-8").read()
imported = set()
for node in ast.walk(ast.parse(source)):
    if isinstance(node, ast.Import):
        imported.update(alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom) and node.module:
        imported.add(node.module)
check("档案源码不 import 副本（正文与回放都不进档案）",
      not any(m.split(".")[0] == "dungeon" for m in imported), imported)
check("档案源码不读副本记录目录", "副本记录" not in source)

# ---------------- 汇总 ----------------
_log.flush()
sys.stdout = sys.__stdout__
sys.stderr = sys.__stderr__
if failures:
    print(f"[check_archive_privacy] FAILED {len(failures)}/{total}: {failures}")
else:
    print(f"[check_archive_privacy] PASSED {total}/{total}")
print(f"[check_archive_privacy] report: {_report_path}")
sys.exit(1 if failures else 0)
