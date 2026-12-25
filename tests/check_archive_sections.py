# -*- coding: utf-8 -*-
"""档案栏目守卫：旅居履历与通讯节选的收录规则。

用法：``python tests/check_archive_sections.py``
只跑纯逻辑，不建窗口、不联网；数据目录走系统临时目录，不碰 data/。

覆盖设计（identity-and-archive §5）：
- 旅居履历只读 world_history 且尊重 world_history_enabled，出身条目带标记；
- 副本结算造成的记录中断与主世界连带变化一律不进档案，也不另设栏目；
- 结局在人物简介里只留名称与时间，正文只进「相关创作」栏目，开关可关；
- 隐藏简介改写为「未经证实的说法」并标注来源不明；
- 通讯节选排除 queued，单线程最多 CHAT_EXCERPT_LIMIT 条并在块尾说明节选了多少。
"""

import datetime
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_report_path = os.path.join(
    tempfile.mkdtemp(prefix="archive_sections_"), "report.txt")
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


from core.models import (ChatMessage, ChatState, CharacterSnapshot,  # noqa: E402
                         EvolutionRecord)
from persistence.chat_repo import ChatRepo  # noqa: E402
from services.character.archive_export import (  # noqa: E402
    CHAT_EXCERPT_LIMIT, export_character_mhtml)

_T0 = datetime.datetime(2026, 5, 1, 8, 0, 0)


def _root(world_history=True):
    root = tempfile.mkdtemp(prefix="archive_sections_data_")
    os.makedirs(os.path.join(root, "user"), exist_ok=True)
    with open(os.path.join(root, "user", "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"world_history_enabled": world_history}, f)
    return root


def _row(at, *, source="", intrusion=2.0, destruction=1.5, casualties=1000.0,
         position="", step=0.0):
    return EvolutionRecord(
        changed_at=at.isoformat(timespec="seconds"), step=step,
        intrusion=intrusion, destruction=destruction, casualties=casualties,
        source=source, position=position)


def _state(rows, **kwargs):
    return CharacterSnapshot(giantess_id="g1", name="推演娘", height=40.0,
                             evolution=rows, **kwargs)


def _window(doc: str, marker: str, size: int = 600) -> str:
    """从成品的实际标记处取一段（避开同名的 CSS 规则）。"""
    index = doc.find(marker)
    return doc[index:index + size] if index >= 0 else ""


def _export(state, root, name="档案.html", **kwargs):
    path = os.path.join(root, name)
    result = export_character_mhtml(state, path, data_dir=root, **kwargs)
    with open(path, "r", encoding="utf-8") as f:
        return result, f.read()


# ---------------- 1. 旅居履历 ----------------
_rows = [_row(_T0, source="recover_evolution")]
_history = [
    {"pack_id": "townlife", "name": "小镇日常", "version": "1.2",
     "first_at": "2026-04-01T10:00:00", "last_at": "2026-05-01T10:00:00",
     "born": True},
    {"pack_id": "redwood", "name": "红杉林", "version": "0.9",
     "first_at": "2026-04-20T10:00:00", "last_at": "2026-04-28T10:00:00"},
]
root = _root()
_, doc = _export(_state(_rows, world_history=_history), root)
check("履历表已渲染", "旅居履历" in doc and "小镇日常" in doc and "红杉林" in doc)
check("出身条目带标记", "wt-born" in doc and "出身" in doc)
check("履历带尾注", "同一世界可能被多次记录" in doc)
check("履历进顶部导航", "#worlds" in doc)

root_off = _root(world_history=False)
_, doc_off = _export(_state(_rows, world_history=_history), root_off, name="关履历.html")
check("关闭后无履历栏",
      'class="sub-section sec-hidden" id="worlds"' in doc_off
      and "小镇日常" not in doc_off)

# ---------------- 2. 副本结算不进档案 ----------------
# 副本期间主世界的变化（记录中断、结算后的跳变）一概不写：档案里既没有专门的
# 栏目，也不会借演化表把这些变化带出来。
_copy = [
    _row(_T0, position="2e6_3e5_5e4@!RW-CN1"),
    _row(_T0 + datetime.timedelta(days=3, hours=4), source="_apply_ending_effects",
         intrusion=2.74, destruction=1.55, casualties=2240.0,
         position="2e6_3e5_5e4@!TH-DL1"),
    _row(_T0 + datetime.timedelta(days=6), source="recover_evolution",
         intrusion=2.8, casualties=9000.0, position="2e6_3e5_5e4@!RW-CN1"),
]
root = _root()
result, doc = _export(_state(_copy, world_history=_history), root, name="副本.html")
check("档案没有去向不明栏",
      "去向不明" not in doc and 'id="conjecture"' not in doc, "")
check("档案不写记录中断", "记录中断" not in doc and "未见记载" not in doc)
check("没有残留的推测块", "<div class='cj-item'>" not in doc
      and "cj-guess" not in doc)
check("导航不含去向条目", "去向" not in doc)
check("摘要不提去向", "去向" not in result.summary(), result.summary())

# ---------------- 3. 结局正文只进「相关创作」，不进人物简介 ----------------
_endings = [
    {"name": "落幕", "ending_text": "这是副本内部的结局正文",
     "achieved_at": "2026-05-02T09:00:00"},
    {"name": "空结局", "ending_text": "", "achieved_at": "2026-05-03T09:00:00"},
]
root = _root()
_, doc = _export(_state(_rows, achieved_endings=_endings,
                        intro_hidden="她其实来自另一个世界"), root, name="简介.html")
_bio = doc[doc.find('<div class="sub-section" id="bio">'):
           doc.find('<div class="sub-section" id="sizes">')]
check("人物简介里结局只留名称与时间",
      "落幕" in _bio and "2026-05-02 09:00:00" in _bio)
check("结局正文不进人物简介", "这是副本内部的结局正文" not in _bio)
check("相关创作已渲染", "相关创作" in doc and "这是副本内部的结局正文" in doc)
check("相关创作计数进导航", "#creations" in doc and "相关创作（1）" in doc)
check("空正文不成篇", doc.count("class='creation-item'") == 1,
      doc.count("class='creation-item'"))
check("相关创作带日期", "2026-05-02" in doc)

root_creation_off = _root()
with open(os.path.join(root_creation_off, "user", "settings.json"),
          "w", encoding="utf-8") as f:
    json.dump({"archive_include_creations": False}, f)
_, doc_creation_off = _export(_state(_rows, achieved_endings=_endings),
                             root_creation_off, name="关创作.html")
check("关闭后无相关创作栏",
      'class="section sec-hidden" id="creations"' in doc_creation_off
      and "这是副本内部的结局正文" not in doc_creation_off)
check("隐藏简介改称未经证实的说法", "未经证实的说法" in doc)
check("隐藏简介标注未能核实", "未能核实" in doc)
check("隐藏简介内容仍在", "她其实来自另一个世界" in doc)

# ---------------- 4. 通讯节选 ----------------
root = _root()
repo = ChatRepo(root)
messages = []
for i in range(CHAT_EXCERPT_LIMIT + 5):
    messages.append(ChatMessage(role="user", text=f"第 {i} 条"))
messages.insert(3, ChatMessage(role="char", text="排队中的回复", status="queued"))
repo.save(ChatState(giantess_id="g1", messages=messages))
result, doc = _export(_state(_rows), root, name="通讯.html")
check("消息数按上限节选", result.chat_messages == CHAT_EXCERPT_LIMIT,
      result.chat_messages)
check("queued 消息不收录", "排队中的回复" not in doc)
_hidden = (CHAT_EXCERPT_LIMIT + 5) - CHAT_EXCERPT_LIMIT
check("块尾说明节选条数",
      f"<div class='chat-more'>已节选 {_hidden} 条，完整记录不公开。" in doc)
check("通讯进顶部导航", "#chats" in doc)

# ---------------- 5. 文案口径 ----------------
# 档案是 GtsWiki 的条目，不是设计说明书：页面上不解释观测边界、不署编者说明；
# 作息等离线恢复的信息是现成的观测结果，不另加"模型推算"的出处。灾害范围不同，
# 它确实是 GtsWiki 自己的测算模型算出来的，免责文案照旧。
_, doc = _export(_state(_rows), _root(), name="口径.html")
for _word in ("编者", "无法观测", "角色扮演"):
    check(f"页面不出现「{_word}」", _word not in doc, _word)
check("页脚保留出处", "由 GtsWiki 导出" in doc)
check("无三轴读数的档案也不伪造疏散推算",
      "影响范围尚无结算依据" in doc and "GtsWiki 内部模型推算" not in doc)
check("简介不声明模型推算", "由内部模型" not in doc and "活动记录推得" not in doc)

# ---------------- 汇总 ----------------
_log.flush()
sys.stdout = sys.__stdout__
sys.stderr = sys.__stderr__
if failures:
    print(f"[check_archive_sections] FAILED {len(failures)}/{total}: {failures}")
else:
    print(f"[check_archive_sections] PASSED {total}/{total}")
print(f"[check_archive_sections] report: {_report_path}")
sys.exit(1 if failures else 0)
