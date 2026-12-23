"""角色近况动态（附加功能，2026-10-06 自 character_service/ 独立成包）。

按 CSV 来源表为角色生成近况新闻：一张表即一个来源，组内允许多份
（``news.csv`` + ``news_*.csv`` / ``news/*.csv``）。每条新闻是有来源与日期的
条目，来源可启用/停用；不再按旧二轴逐格索引，只按观测等级与三轴总体高/低
两档粗筛，日历纪念是唯一与状态无关的例外。

同时提供当地事实的只读接口 :func:`local_facts`：只反映已观测到的现场，
未知人口、回应与伤亡保持未知；读新闻不推进任何状态或外部后果。
"""

import csv
import datetime
import os
import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from core import axis_model as am
from core.logic import get_size_category
from core.resource_spec import spec_of
from persistence.material_tables import (
    DEFAULT_MATERIAL_TABLE,
    group_dir,
    list_groups,
    member_path,
)


# 列清单来自资源声明：表头顺序即界面列的顺序
NEWS_COLUMNS = spec_of("materials").member("news").field_keys()
MEMBER_KEY = "news"
# 粗档列：空值＝通配，high/low＝三轴总体高低；旧表缺列时由旧字段粗化派生
AXIS_BAND_COLUMN = "axis_band"
BAND_HIGH = "high"
BAND_LOW = "low"
DEFAULT_SOURCE_KEY = "news:morning"
DEFAULT_SOURCE_LABEL = "早报"
_REPLACEMENT_KEYS = {
    1: ("{a}", "{1}"),
    2: ("{b}", "{2}"),
}


_FESTIVAL = {
    "0101": "元旦",
    "0401": "愚人节",
    "0601": "儿童节",
    "1031": "万圣节",
}
# 兼容日期：Excel 打开会把前导零吞掉（0101→101、0401→401、0601→601）。
_LEGACY_FESTIVAL = {value: name for code, name in _FESTIVAL.items() for value in {code, code.lstrip("0")}}


def _normalize_memorial(value: str) -> str:
    """将旧版日期代码（0101/101 等）归一化为节日名；其他值原样返回。"""
    value = (value or "").strip()
    return _LEGACY_FESTIVAL.get(value, value)


@dataclass(frozen=True)
class NewsArticle:
    """一条带来源与日期的新闻条目（正文、来源 voice_key、日期、粗档标签）。"""

    text: str
    source: str = DEFAULT_SOURCE_KEY
    source_label: str = DEFAULT_SOURCE_LABEL
    date: str = ""
    band: str = ""


@dataclass(frozen=True)
class LocalFacts:
    """当地事实的只读快照：未结算的字段一律 None（未知，不等于零）。"""

    position: str = ""
    observation_level: str = ""
    axis_band: str = ""
    objects: Tuple[str, ...] = ()
    visible: Optional[bool] = None
    occupied: Optional[bool] = None
    population: Optional[int] = None
    response: Optional[str] = None
    casualties: Optional[float] = None


def overall_axis_band(coords) -> str:
    """三轴总体的高/低档：按观测下界起算的三轴均值与中性点比较。

    只分高/低，不逐轴或逐格指定；坐标缺失或非法时按未知返回空串。
    """
    try:
        values = tuple(float(c) for c in coords)
    except (TypeError, ValueError):
        return ""
    if len(values) != am.AXIS_COUNT:
        return ""
    clamped = [max(am.OBSERVATION_MIN_COORDINATE, min(am.MAX_COORDINATE, v))
               for v in values]
    return BAND_HIGH if sum(clamped) / am.AXIS_COUNT >= am.NEUTRAL_COORDINATE else BAND_LOW


def _legacy_axis_band(row: Dict[str, str]) -> str:
    """旧表没有 axis_band 列时，用旧两列粗化出高/低，不做逐格精确匹配。"""
    values = []
    for key in ("intrusion", "destruction"):
        try:
            text = (row.get(key) or "").strip()
            if text:
                values.append(float(text))
        except (TypeError, ValueError):
            continue
    if not values:
        return ""
    return BAND_HIGH if sum(values) / len(values) >= am.NEUTRAL_COORDINATE else BAND_LOW


def _row_band(row: Dict[str, str]) -> str:
    value = (row.get(AXIS_BAND_COLUMN) or "").strip().lower()
    if value in (BAND_HIGH, BAND_LOW):
        return value
    return _legacy_axis_band(row)


def local_facts(state, scene=None) -> LocalFacts:
    """从当前现场提取只读的当地事实，不写入、不推进、不推断未知项。

    ``scene`` 可直接传 ``state.axis_scene``；未传时从 ``state`` 读取。
    人口、外界回应与伤亡只有在结算结果中显式给出时才有值，否则恒为 None。
    """
    scene = scene if scene is not None else getattr(state, "axis_scene", None)
    scene = scene if isinstance(scene, dict) else {}
    height = getattr(state, "height", None)
    position = getattr(state, "position", "") or ""
    place = str(position or "local")
    zone = (scene.get("zones") or {}).get(place) if position else None
    visible = None
    occupied = None
    objects = ()
    if zone:
        from core.axis_scene import relations
        try:
            facts, ahead = relations(zone, float(height or 0))
        except (TypeError, ValueError, KeyError):
            facts, ahead = {}, []
        visible = bool(facts.get("visible"))
        occupied = bool(facts.get("crossing"))
        objects = tuple(
            str(obj.get("kind") or obj.get("key") or "")
            for obj in ahead if isinstance(obj, dict))
        objects = tuple(item for item in objects if item)
    return LocalFacts(
        position=position,
        observation_level=get_size_category(height) or "",
        axis_band=overall_axis_band(getattr(state, "axis_coordinates", None)),
        objects=objects,
        visible=visible,
        occupied=occupied,
        # 未知人口、回应与伤亡保持未知，绝不填 0。
        population=None,
        response=None,
        casualties=None,
    )


@dataclass(frozen=True)
class _NewsSource:
    key: str
    label: str
    path: str
    rows: Tuple[Dict[str, str], ...]


class NewsService:
    """加载取材表组内的多来源新闻表，并按来源与粗档选择新闻条目。"""

    def __init__(self, group: Optional[str] = None, world_state=None,
                 settings: Optional[Dict] = None,
                 disabled_sources=None):
        self._world_state = world_state
        self._group = group or DEFAULT_MATERIAL_TABLE
        self._settings = settings or {}
        self._disabled = set(disabled_sources or [])
        self._cache: Optional[List[_NewsSource]] = None

    def _read_dir(self) -> str:
        return group_dir(self._group, world_state=self._world_state)

    def get_groups(self) -> List[str]:
        """返回可用取材表组名。"""
        return list_groups(world_state=self._world_state)

    def resolve(self, group: Optional[str] = None) -> str:
        """返回指定组内主新闻表的完整路径（缺席时已回落到内置组）。"""
        return member_path(group or self._group, MEMBER_KEY,
                           world_state=self._world_state)

    def set_group(self, group: Optional[str]):
        self._group = group or DEFAULT_MATERIAL_TABLE
        self._cache = None

    @staticmethod
    def _read_rows(path: str) -> List[Dict[str, str]]:
        rows: List[Dict[str, str]] = []
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                for raw in reader:
                    row = {key: (raw.get(key) or "").strip() for key in NEWS_COLUMNS}
                    row[AXIS_BAND_COLUMN] = (raw.get(AXIS_BAND_COLUMN) or "").strip()
                    if row["text"]:
                        rows.append(row)
        except Exception as e:
            print(f"加载新闻表失败: {e}")
        return rows

    def _source_paths(self) -> List[Tuple[str, str, str]]:
        """主表 + 同目录扩展来源表，按固定顺序返回 (key, label, path)。"""
        primary = self.resolve()
        sources = [(DEFAULT_SOURCE_KEY, DEFAULT_SOURCE_LABEL, primary)]
        primary_name = os.path.basename(primary)
        directory = os.path.dirname(primary)
        extras = []
        try:
            for name in sorted(os.listdir(directory)):
                if not name.endswith(".csv") or name == primary_name:
                    continue
                if name.startswith("news_"):
                    stem = name[len("news_"):-len(".csv")]
                else:
                    continue
                if stem:
                    extras.append((f"news:{stem}", stem,
                                   os.path.join(directory, name)))
        except OSError:
            pass
        news_subdir = os.path.join(directory, "news")
        try:
            for name in sorted(os.listdir(news_subdir)):
                if name.endswith(".csv"):
                    stem = name[:-len(".csv")]
                    if stem:
                        extras.append((f"news:{stem}", stem,
                                       os.path.join(news_subdir, name)))
        except OSError:
            pass
        seen = {primary_name}
        result = []
        for key, label, path in sources + extras:
            if path in seen:
                continue
            seen.add(path)
            result.append((key, label, path))
        return result

    def _sources(self) -> List[_NewsSource]:
        if self._cache is not None:
            return self._cache
        result = []
        for key, label, path in self._source_paths():
            rows = self._read_rows(path)
            if rows:
                result.append(_NewsSource(key, label, path, tuple(rows)))
        self._cache = result
        return result

    @staticmethod
    def _is_birthday(birthday: str, day: datetime.date) -> bool:
        value = (birthday or "").strip().replace("/", "-")
        try:
            parts = value[:10].split("-")
            if len(parts) == 2:
                month, date = map(int, parts)
            elif len(parts) == 3:
                _, month, date = map(int, parts)
            else:
                return False
            return (month, date) == (day.month, day.day)
        except (TypeError, ValueError):
            return False

    @classmethod
    def _memorial_for_day(cls, birthday: str, day: datetime.date) -> str:
        if cls._is_birthday(birthday, day):
            return "生日"
        memorial = f"{day.month:02d}{day.day:02d}"
        return _FESTIVAL.get(memorial, "无")

    @staticmethod
    def _parse_int(value: str) -> Optional[int]:
        try:
            return max(0, min(4, int(round(float(value))))) if value != "" else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _coarse_score(row: Dict[str, str], size: str, band: str) -> int:
        """观测等级 + 三轴总体高/低的粗档匹配分；空列视为通配。"""
        size_ok = not row["size_category"] or (bool(size) and row["size_category"] == size)
        band_ok = not _row_band(row) or (bool(band) and _row_band(row) == band)
        return int(size_ok) + int(band_ok)

    def _pick_different(self, pool: List[Dict[str, str]], state,
                        exclude: Optional[str] = None) -> Dict[str, str]:
        """优先选取与上次正文不同的条目，全部相同才复用，避免主干完全一致。"""
        blocked = {state.last_news, exclude}
        different = [row for row in pool if row["text"] not in blocked]
        return random.choice(different or pool)

    def _make_article(self, row: Dict[str, str], state, source: _NewsSource,
                      now: datetime.datetime, band: str) -> NewsArticle:
        text = self._render(row, state)
        state.last_news = text
        return NewsArticle(text=text, source=source.key,
                           source_label=source.label,
                           date=now.date().isoformat(), band=band)

    def _candidates(self, source: _NewsSource, state, day: datetime.date,
                    info_update_rate: float, force_general: bool
                    ) -> Tuple[List[Dict[str, str]], str]:
        """按日历例外 → 通用条目 → 粗档匹配的次序收窄候选；不做逐格指定。"""
        rows = list(source.rows)
        memorial = self._memorial_for_day(state.birthday, day)
        if memorial != "无":
            exact = [row for row in rows
                     if _normalize_memorial(row["memorial"]) == memorial]
            if exact:
                return exact, memorial
        # 日历条目只由纪念命中参与，不混进普通档位池
        rows = [row for row in rows if not row["memorial"]]

        rate = max(0.0, min(1.0, float(info_update_rate)))
        if force_general or random.random() >= rate:
            general = [row for row in rows
                       if not row["size_category"] and not _row_band(row)]
            if general:
                return general, ""

        size = get_size_category(state.height) or ""
        band = overall_axis_band(getattr(state, "axis_coordinates", None))
        if size or band:
            scored = [(self._coarse_score(row, size, band), row) for row in rows]
            best = max(score for score, _ in scored)
            if best > 0:
                chosen = [row for score, row in scored if score == best]
                label = ("｜".join(part for part in (
                    size, "高" if band == BAND_HIGH else "低" if band == BAND_LOW else "")
                    if part))
                return chosen, label
        return rows, ""

    @staticmethod
    def _render(row: Dict[str, str], state) -> str:
        # 近况新闻是 AI 语境：{nick} 填实际称呼回落链
        text = row["text"].replace("{name}", state.name).replace(
            "{nick}", state.effective_appellation)
        for index in range(1, 3):
            values = [item.strip() for item in row[f"substitute_{index}"].split(",") if item.strip()]
            replacement = random.choice(values) if values else ""
            for key in _REPLACEMENT_KEYS[index]:
                text = text.replace(key, replacement)
        return text

    def _weighted_source(self, sources: List[_NewsSource]) -> _NewsSource:
        weights = []
        for source in sources:
            try:
                weight = float(self._settings.get("news_source_weights", {}).get(
                    source.key, 1.0))
            except (AttributeError, TypeError, ValueError):
                weight = 1.0
            weights.append(weight if weight > 0 else 0.0)
        if sum(weights) <= 0:
            return random.choice(sources)
        return random.choices(sources, weights=weights, k=1)[0]

    def choose_for_load(self, state, info_update_rate: float,
                        saved_at: Optional[str] = None,
                        now: Optional[datetime.datetime] = None,
                        *, disabled_sources=None
                        ) -> Optional[NewsArticle]:
        """按来源与粗档为角色加载选择一条新闻；只写新闻门控与 last_news。"""
        now = now or datetime.datetime.now()
        if now.hour < 9:
            return None

        last_check = None
        if state.news_checked_at:
            try:
                last_check = datetime.datetime.fromisoformat(state.news_checked_at)
            except ValueError:
                pass
        if last_check is not None and last_check.date() == now.date():
            return None

        last_saved = None
        if saved_at:
            try:
                last_saved = datetime.datetime.fromisoformat(saved_at)
            except ValueError:
                pass
        elapsed_days = (now - last_saved).total_seconds() / 86400 if last_saved else None
        force_general = elapsed_days is not None and elapsed_days >= 7

        disabled = set(self._disabled)
        if disabled_sources:
            disabled.update(disabled_sources)
        disabled.update(self._settings.get("news_disabled_sources", []) or [])
        sources = [source for source in self._sources()
                   if source.key not in disabled and source.rows]
        if not sources:
            return None

        state.news_checked_at = now.isoformat()
        source = self._weighted_source(sources)
        candidates, band = self._candidates(
            source, state, now.date(), info_update_rate, force_general)
        row = self._pick_different(candidates, state)
        return self._make_article(row, state, source, now, band)


__all__ = [
    "NEWS_COLUMNS", "MEMBER_KEY", "AXIS_BAND_COLUMN",
    "BAND_HIGH", "BAND_LOW", "DEFAULT_SOURCE_KEY", "DEFAULT_SOURCE_LABEL",
    "NewsArticle", "NewsService", "LocalFacts",
    "overall_axis_band", "local_facts",
]
