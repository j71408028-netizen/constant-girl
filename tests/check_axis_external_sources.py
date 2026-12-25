# -*- coding: utf-8 -*-
"""§1.3 外部来源接线自检：新闻形态、聊天授权与档案事实门。

只跑离线纯服务与临时目录，不建窗口、不联网、不写 data/。
边界口径：
- 新闻是有来源与日期的条目，多来源可停用；只按观测等级与三轴总体高/低
  粗筛，不逐格指定；读一篇新闻不重复推进，未知人口/回应/伤亡保持未知；
- 聊天分离角色提示、近期记忆与玩家明确授权效果；step_nudge 不再开放，
  axis_nudge 带来源/目标/时间/去重依据并进 axis_event_log；
- 新轨档案在无在场者、影响范围、撤离或明确结局依据时显示未计算，
  不把接触当介入、俯视当破坏，也不由档案或报告推导新后果。

用法：``python tests/check_axis_external_sources.py``
"""

import csv
import datetime
import json
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
random.seed(20261223)

from core import axis_model as am  # noqa: E402
from core.models import CharacterSnapshot, ChatState, EvolutionRecord  # noqa: E402
from services.character.archive_export import export_character_mhtml  # noqa: E402
from services.chat import build_chat_system_prompt  # noqa: E402
from services.chat.experience_events import collect_experience_events  # noqa: E402
from services.chat.effects import run_effect  # noqa: E402
from services.news import (  # noqa: E402
    NewsArticle, NewsService, local_facts, overall_axis_band,
)

failures = []
total = 0
_report_dir = tempfile.mkdtemp(prefix="axis_external_sources_")
_log = open(os.path.join(_report_dir, "report.txt"), "w", encoding="utf-8")
sys.stdout = _log
sys.stderr = _log


def check(name, ok, extra=""):
    global total
    total += 1
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  <{extra}>" if extra and not ok else ""))
    if not ok:
        failures.append(name)


def _write_news(root, filename, rows):
    path = os.path.join(root, filename)
    cols = ["size_category", "axis_band", "memorial", "intrusion",
            "destruction", "text", "substitute_1", "substitute_2", "rating"]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\r\n")
        w.writeheader()
        for row in rows:
            w.writerow({col: row.get(col, "") for col in cols})
    return path


def _state(**kwargs):
    state = CharacterSnapshot(
        giantess_id="news1", name="试读娘", height=300.0,
        action_points=50.0, axis_coordinates=[3.2, 2.8, 3.4],
        axis_event_log=[],
    )
    for key, value in kwargs.items():
        setattr(state, key, value)
    return state


# ---------------- 1. 新闻：条目形态、来源与粗档 ----------------
root = tempfile.mkdtemp(prefix="news_sources_")
group = os.path.join(root, "default")
os.makedirs(group)
main_rows = [
    {"size_category": "large", "axis_band": "high", "intrusion": 1, "destruction": 1,
     "text": "主来源高档甲 {name} {1}", "substitute_1": "公园"},
    {"size_category": "large", "axis_band": "high", "intrusion": 4, "destruction": 4,
     "text": "主来源高档乙 {name} {1}", "substitute_1": "广场"},
    {"size_category": "small", "axis_band": "low", "intrusion": 1, "destruction": 1,
     "text": "主来源低档"},
    {"size_category": "", "axis_band": "", "memorial": "", "text": "主来源通用"},
    {"memorial": "元旦", "text": "元旦特刊"},
]
extra_rows = [
    {"size_category": "large", "axis_band": "high", "text": "都市报高档"},
    {"size_category": "", "axis_band": "", "text": "都市报通用"},
]
_write_news(root, os.path.join("default", "news.csv"), main_rows)
_write_news(root, os.path.join("default", "news_metro.csv"), extra_rows)

day = datetime.datetime(2026, 12, 23, 10, 0, 0)
settings = {"news_disabled_sources": ["news:metro"]}
svc = NewsService(group="default", settings=settings)
svc._cache = [s for s in svc._sources() if s.path.startswith(group)]
# 直接把临时目录注入路径解析，避免读取仓库内 data/
svc.resolve = lambda group=None: os.path.join(group if isinstance(group, str) and os.path.isabs(group) else os.path.join(root, "default"), "news.csv")
svc._cache = None
state = _state()
article = svc.choose_for_load(state, 1.0, now=day)
check("新闻条目带来源、日期与粗档标签",
      isinstance(article, NewsArticle)
      and article.source == "news:morning"
      and article.date == "2026-12-23"
      and article.text.startswith("主来源高档")
      and "large" in article.band and "高" in article.band,
      article)
check("条目不再依赖旧 indexed 补丁", not hasattr(article, "indexed"))
check("高档不按旧 intrusion/destruction 逐格收窄",
      article.text.startswith("主来源高档"), article.text)
check("只写新闻门控与 last_news",
      state.news_checked_at == day.isoformat()
      and state.last_news == article.text)
check("同一天重复加载不重复推进",
      svc.choose_for_load(state, 1.0, now=day) is None
      and state.last_news == article.text)
check("9 点前不出新闻",
      NewsService(group="default").choose_for_load(_state(), 1.0,
                                                    now=day.replace(hour=8)) is None)

# 来源停用与启用
svc_all = NewsService(group="default")
svc_all.resolve = lambda group=None: os.path.join(group if isinstance(group, str) and os.path.isabs(group) else os.path.join(root, "default"), "news.csv")
seen_sources = set()
for _ in range(40):
    st = _state()
    a = svc_all.choose_for_load(st, 1.0, now=day)
    if a:
        seen_sources.add(a.source)
check("多来源可出现不同声部",
      {"news:morning", "news:metro"} <= seen_sources, seen_sources)

svc_metro_only = NewsService(group="default",
                             disabled_sources=["news:morning"])
svc_metro_only.resolve = lambda group=None: os.path.join(group if isinstance(group, str) and os.path.isabs(group) else os.path.join(root, "default"), "news.csv")
a_metro = svc_metro_only.choose_for_load(_state(), 1.0, now=day)
check("停用某来源后其条目不再出现",
      a_metro is not None and a_metro.source == "news:metro"
      and not a_metro.text.startswith("主来源"), a_metro)

# 日历例外（生日）
festival_state = _state()
svc_fest = NewsService(group="default", disabled_sources=["news:metro"])
svc_fest.resolve = lambda group=None: os.path.join(group if isinstance(group, str) and os.path.isabs(group) else os.path.join(root, "default"), "news.csv")
festival_day = datetime.datetime(2026, 1, 1, 10, 0, 0)
for _ in range(10):
    festival_state.news_checked_at = ""
    a_fest = svc_fest.choose_for_load(festival_state, 1.0, now=festival_day)
check("日历纪念作为稳定时间事实优先",
      a_fest is not None and a_fest.text.startswith("元旦特刊"), a_fest)

# 总体高/低档与不逐格指定
check("三轴总体高/低只取均值粗档",
      overall_axis_band([3.2, 2.8, 3.4]) == "high"
      and overall_axis_band([1.0, 1.2, 1.1]) == "low"
      and overall_axis_band(None) == "")

# 七天闲置回落通用条目
old = _state(updated_at=(day - datetime.timedelta(days=9)).isoformat())
svc_old = NewsService(group="default", disabled_sources=["news:metro"])
svc_old.resolve = lambda group=None: os.path.join(group if isinstance(group, str) and os.path.isabs(group) else os.path.join(root, "default"), "news.csv")
a_old = svc_old.choose_for_load(old, 1.0,
                                saved_at=old.updated_at, now=day)
check("闲置七天优先通用条目",
      a_old is not None and a_old.text == "主来源通用", a_old)

# ---------------- 2. 当地事实只读接口 ----------------
scene = {
    "zones": {
        "1e4_1e3@*!TH-East": {
            "x": 0.0, "length": 120.0, "kinds": ["街区"],
            "objects": [
                {"key": "o1", "kind": "路灯", "x": 40.0, "size": 3.0,
                 "dimension": "vertical", "durability": 1.0, "done": False},
            ],
            "agents": [
                {"key": "p1", "x": 30.0, "speed": 1.0, "crossing": True,
                 "request": "让行", "gone": False},
            ],
        }
    },
    "tick": 7, "offsets": [0.0, 0.0, 0.0], "previous": [0, 0, 0], "damage": {},
}
fact_state = _state(position="1e4_1e3@*!TH-East", axis_scene=scene)
facts = local_facts(fact_state)
check("只读事实带观测等级与总体高低",
      facts.observation_level == "large" and facts.axis_band == "high", facts)
check("只读事实列当地对象与通行、可见",
      "路灯" in facts.objects and facts.visible is True
      and facts.occupied is True, facts)
check("未知人口、回应与伤亡保持未知而非零",
      facts.population is None and facts.response is None
      and facts.casualties is None, facts)
check("读事实不改现场或坐标",
      scene["tick"] == 7 and fact_state.axis_coordinates == (3.2, 2.8, 3.4)
      and local_facts(fact_state) == facts)

# 读新闻不重复推进
before_scene = json.dumps(scene, ensure_ascii=False, sort_keys=True)
before_coords = list(fact_state.axis_coordinates)
before_ap = fact_state.action_points
svc_read = NewsService(group="default", disabled_sources=["news:metro"])
svc_read.resolve = lambda group=None: os.path.join(group if isinstance(group, str) and os.path.isabs(group) else os.path.join(root, "default"), "news.csv")
article2 = svc_read.choose_for_load(fact_state, 1.0, now=day)
check("读一篇新闻不推进现场、坐标、AP 或事件日志",
      article2 is not None
      and json.dumps(scene, ensure_ascii=False, sort_keys=True) == before_scene
      and list(fact_state.axis_coordinates) == before_coords
      and fact_state.action_points == before_ap
      and fact_state.axis_event_log == []
      and fact_state.total_casualties == 0.0
      and len(fact_state.evolution) == 0,
      (article2, json.dumps(scene, ensure_ascii=False, sort_keys=True) == before_scene,
       fact_state.axis_coordinates, before_coords, fact_state.action_points, before_ap,
       fact_state.axis_event_log, fact_state.total_casualties, len(fact_state.evolution)))

# ---------------- 3. 聊天来源分离与授权效果 ----------------
chat = ChatState(giantess_id="news1", memory="他提过要来城里。")
prompt = build_chat_system_prompt(fact_state, chat)
check("聊天提示分离近期记忆段",
      "【近期记忆】" in prompt and "他提过要来城里。" in prompt)
check("提示词明确授权门与新轨工具",
      "明确授权" in prompt and "axis_nudge" in prompt)

record, changed = run_effect(
    fact_state, chat,
    {"tool": "axis_nudge", "args": {"axis": "contact", "direction": 1}})
check("未授权效果只记提案不改坐标",
      record is not None and not changed
      and record.source == "chat:ai_proposal"
      and list(fact_state.axis_coordinates) == before_coords,
      (record, fact_state.axis_coordinates, before_coords))

record, changed = run_effect(
    fact_state, chat,
    {"tool": "axis_nudge", "args": {"axis": "contact", "direction": 1}},
    authorized=True)
check("授权效果写来源/目标/时间/去重依据并进日志",
      record is not None and changed
      and record.source == "chat:player_authorized"
      and record.target == "axis:contact"
      and bool(record.applied_at) and ":contact:" in record.dedup_key
      and len(fact_state.axis_event_log) == 1
      and fact_state.axis_event_log[0]["source"] == "chat"
      and fact_state.axis_event_log[0]["rule"] == f"chat.authorized.{record.id}",
      record)
again, changed = run_effect(
    fact_state, chat,
    {"tool": "axis_nudge", "args": {"axis": "contact", "direction": 1}},
    authorized=True)
check("授权效果同日只结算一次",
      again is not None and not changed and "当日已结算" in again.result
      and len(fact_state.axis_event_log) == 1, again)

old_step = fact_state.depth_intrusion
old_tool, old_changed = run_effect(
    fact_state, chat,
    {"tool": "step_nudge", "args": {"axis": "intrusion", "direction": 1}},
    authorized=True)
check("已退役的旧 step_nudge 不再作为工具执行",
      old_tool is not None and not old_changed
      and "未知工具" in old_tool.result
      and fact_state.depth_intrusion == old_step, old_tool)

events = collect_experience_events(fact_state, chat)
check("新轨近期经历读 axis_event_log 而非旧演化表",
      any(e["type"] == "axis_event" for e in events)
      and not any(e["type"] == "evolution" for e in events), events)
check("新闻经历按正文去重只提一次",
      sum(1 for e in events if e["type"] == "news") == 1, events)

legacy = CharacterSnapshot(
    giantess_id="legacy1", name="旧轨娘", height=40.0,
    evolution=[EvolutionRecord(changed_at=day.isoformat(), step=1.0,
                               intrusion=2.5, destruction=2.5, casualties=0.0,
                               source="explore")])
legacy_events = collect_experience_events(legacy, ChatState(giantess_id="legacy1"))
check("旧轨仍读演化表", any(e["type"] == "evolution" for e in legacy_events))

# ---------------- 4. 档案事实门：零与未计算 ----------------
axis_root = tempfile.mkdtemp(prefix="archive_axis_")
axis_path = os.path.join(axis_root, "axis.html")
axis_state = _state()
export_character_mhtml(axis_state, axis_path, data_dir=axis_root)
with open(axis_path, "r", encoding="utf-8") as f:
    axis_doc = f.read()
i = axis_doc.find("<div class='ana-guide'>")
guide = axis_doc[i:i + 700] if i >= 0 else ""
check("新轨档案影响范围显示未计算",
      "未计算（缺少在场者、影响范围与撤离依据）" in guide
      and "疏散范围" not in guide, guide[:300])
check("新轨档案导航不再称灾害分析",
      "href='#analysis'>状态与应对" in axis_doc
      and "href='#analysis'>灾害分析" not in axis_doc)
check("新轨档案不把接触/俯视当介入/破坏推算",
      "三轴总体" in axis_doc and "不代替介入或破坏" in axis_doc)

legacy_root = tempfile.mkdtemp(prefix="archive_legacy_")
legacy_path = os.path.join(legacy_root, "legacy.html")
legacy_doc_state = CharacterSnapshot(
    giantess_id="legacy2", name="旧档娘", height=40.0)
legacy_doc_state.record_change(step=0.0, intrusion=2.0, destruction=2.0,
                               casualties=0.0, source="recover_evolution")
export_character_mhtml(legacy_doc_state, legacy_path, data_dir=legacy_root)
with open(legacy_path, "r", encoding="utf-8") as f:
    legacy_doc = f.read()
check("未迁移旧档档案也不回退旧模型推算",
      "疏散范围" not in legacy_doc and "GtsWiki 内部模型推算" not in legacy_doc
      and "影响范围尚无结算依据" in legacy_doc
      and "href='#analysis'>状态与应对" in legacy_doc)

_log.flush()
sys.stdout = sys.__stdout__
sys.stderr = sys.__stderr__
if failures:
    print(f"[check_axis_external_sources] FAILED {len(failures)}/{total}: {failures}")
else:
    print(f"[check_axis_external_sources] PASSED {total}/{total}")
print(f"[check_axis_external_sources] report: {_report_dir}")
sys.exit(1 if failures else 0)
