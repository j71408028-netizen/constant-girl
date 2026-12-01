import csv
import os
import random
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from persistence.material_tables import (
    DEFAULT_MATERIAL_TABLE,
    list_groups,
    member_path,
)

#: 昵称里的轮换槽位：``{1}`` → ``substitute_1``。只认数字，``{sur}`` 留给创建期。
_SLOT_RE = re.compile(r"\{(\d+)\}")

#: 候选队列的分隔符：Excel 里手打容易敲成全角，两种都认。
_CANDIDATE_RE = re.compile(r"[,，]")

#: 单元格里的显式「无」。昵称列写它是「这行不是昵称、只提供称呼」；
#: 称呼列写它是「这行不给称呼」。两列含义不同，都只认大写。
NONE = "NONE"

#: 昵称行的称呼来源：行内固定（绑定）／从称呼池独立抽（解耦）／明确不给。
APPEL_BOUND = "bound"
APPEL_POOL = "pool"
APPEL_NONE = "none"


def _candidates(cell: str) -> Tuple[str, ...]:
    """``"啊啊啊啊, 呜呜呜"`` → 去空、去重、保序的候选元组。"""
    items = (part.strip() for part in _CANDIDATE_RE.split(cell or ""))
    return tuple(dict.fromkeys(item for item in items if item))


@dataclass(frozen=True)
class NickEntry:
    """昵称表里的一行：昵称与它怎么取称呼，可带 ``{1}`` 轮换槽位与自己的权重。

    ``appellation_mode`` 决定这一行的称呼从哪来：``bound`` 用行内称呼列
    （``appellation`` 为文本）；``pool`` 表示行内没指定，掷出后从称呼池独立
    抽一条；``none`` 表示她明确不给称呼，掷出即为空。``note`` 是 ``nick_note``
    列的原样文本，只用来在表里说明这一行是什么（原句、家族池、保留原因），
    不参与渲染，也不影响抽取权重。
    """

    text: str
    weight: float = 1.0
    substitutes: Dict[int, Tuple[str, ...]] = field(default_factory=dict)
    note: str = ""
    appellation: str = ""
    appellation_mode: str = APPEL_BOUND

    def _draw_slots(self, rng: random.Random) -> Dict[int, str]:
        """每个槽位抽一次值；同一轮渲染里昵称与称呼共用这份取值。"""
        return {index: rng.choice(values)
                for index, values in self.substitutes.items()}

    @staticmethod
    def _fill(text: str, drawn: Dict[int, str]) -> str:
        """单遍替换，候选里再出现花括号也不会被二次展开。"""
        def fill(match: re.Match) -> str:
            return drawn.get(int(match.group(1)), match.group(0))

        return _SLOT_RE.sub(fill, text).strip()

    def render(self, rng: random.Random = random) -> str:
        """填一次昵称槽；与称呼各自调用时槽位独立取值。"""
        return self._fill(self.text, self._draw_slots(rng))

    def render_appellation(self, rng: random.Random = random) -> str:
        """填一次称呼槽；要让它与昵称取到同一个值请用 render_pair。"""
        return self._fill(self.appellation, self._draw_slots(rng))

    def render_pair(self, rng: random.Random = random) -> Tuple[str, str]:
        """一次抽槽、双文本共用：返回 (昵称, 称呼)，两者的 {N} 取同一个值。"""
        drawn = self._draw_slots(rng)
        return (self._fill(self.text, drawn),
                self._fill(self.appellation, drawn))


@dataclass(frozen=True)
class AppellationEntry:
    """称呼池里的一条：任何昵称都可以借用的称呼。

    池由昵称表里所有非空、非 ``NONE`` 的称呼单元格组成，外加昵称列写 ``NONE``
    的纯称呼行。``text`` 为空的一条表示「这次不给称呼」，它的权重就是留空的
    比例。``substitutes`` 是这一条自己的槽位候选，与借它的那行昵称无关——
    解耦的称呼只能用自己这一条的 ``{N}``，要跟昵称共槽得写回行内（绑定）。
    """

    text: str = ""
    weight: float = 1.0
    substitutes: Dict[int, Tuple[str, ...]] = field(default_factory=dict)
    note: str = ""

    def render(self, rng: random.Random = random) -> str:
        """填一次自己这一条的槽位；空条目渲染成空串。"""
        drawn = {index: rng.choice(values)
                 for index, values in self.substitutes.items()}
        return NickEntry._fill(self.text, drawn)


def render_nick(entry, rng: random.Random = random) -> str:
    """把一行昵称条目渲染成文本；兼容旧调用方直接传字符串的情况。"""
    if isinstance(entry, NickEntry):
        return entry.render(rng)
    return str(entry) if entry is not None else ""


def render_appellation(entry, rng: random.Random = random) -> str:
    """把一行昵称条目的称呼列渲染成文本；未附称呼或旧调用方传字符串时为空。"""
    if isinstance(entry, NickEntry):
        return entry.render_appellation(rng)
    return ""


def render_pair(entry, rng: random.Random = random) -> Tuple[str, str]:
    """渲染成 (昵称, 称呼)，槽内取值共用；旧调用方传字符串时称呼为空。"""
    if isinstance(entry, NickEntry):
        return entry.render_pair(rng)
    return render_nick(entry, rng), ""


@dataclass(frozen=True)
class NameData:
    """一组取材表读出来的姓名三段、各自权重、昵称行与称呼池。

    三段的候选各自收集：某一格为空表示这一行不向该段贡献候选；
    写 ``NONE`` 则贡献一个空候选，仍按该段的权重参与抽取。
    ``sep`` 是整表共用的三段拼接分隔符，空串表示直接相连。
    """

    surnames: List[str] = field(default_factory=list)
    surname_weights: List[float] = field(default_factory=list)
    names: List[str] = field(default_factory=list)
    name_weights: List[float] = field(default_factory=list)
    lasts: List[str] = field(default_factory=list)
    last_weights: List[float] = field(default_factory=list)
    nicks: List[NickEntry] = field(default_factory=list)
    appellations: List[AppellationEntry] = field(default_factory=list)
    sep: str = ""


class NameRepo:
    """姓名表与昵称表读取器：定位取材表组内的 ``names.csv`` 与 ``nicks.csv``。"""

    def __init__(self, world_state=None):
        self._world_state = world_state
        self._cache: Dict[Optional[str], NameData] = {}

    def get_groups(self) -> List[str]:
        """返回可用取材表组名（按名称排序）。"""
        return list_groups(world_state=self._world_state)

    def resolve(self, group: Optional[str] = None) -> str:
        """返回指定组内姓名表的完整路径（缺席时已回落到内置组）。"""
        return member_path(group, "names", world_state=self._world_state)

    def resolve_nicks(self, group: Optional[str] = None) -> str:
        """返回指定组内昵称表的完整路径（缺席时回落到内置组；旧包没有这张表）。"""
        return member_path(group, "nicks", world_state=self._world_state)

    def load(self, group: Optional[str] = None) -> Tuple[List[str], List[float], List[str], List[NickEntry]]:
        """加载姓名表与昵称表，返回 (surnames, weights, names, nicks)。

        两张表各读各的：姓名表只贡献姓与名，昵称表只贡献昵称，删一行的代价
        不跨表。昵称按 ``nick_weight`` 抽取（缺省 1、非正数不入场），``{1}``
        一类槽位由同行的 ``substitute_N`` 轮换取词；缺候选的行整行跳过。
        ``nick_note`` 是纯说明列，缺这列按空注释处理。

        这是旧调用方的四元组接口；需要 ``last``、名权重与分隔符时用
        :meth:`load_parts`。昵称表缺席时按惯例回落到内置组；``nicks.csv``
        在整个回落链上都找不到（拆分前导出的旧包把昵称写在姓名表里）时，
        退回读姓名表的 ``nick`` 列，读法与拆分前一致。
        """
        data = self._load(group)
        return list(data.surnames), list(data.surname_weights), list(data.names), list(data.nicks)

    def load_parts(self, group: Optional[str] = None) -> NameData:
        """加载姓名表的三段池、各自权重与拼接分隔符。

        与 :meth:`load` 共用同一份解析缓存；返回的 ``NameData`` 同时带着昵称
        与称呼池，服务层只取自己需要的字段。
        """
        return self._load(group)

    def load_appellations(self, group: Optional[str] = None) -> List[AppellationEntry]:
        """加载称呼池：昵称表里所有非空、非 ``NONE`` 的称呼单元格 + 纯称呼行。

        池与昵称共用一次解析（同一份 CSV 不重复读）。池为空表示这张表只走
        行内绑定；有池时，行内没指定称呼的昵称行会从池里独立抽一条。
        """
        return list(self._load(group).appellations)

    def _load(self, group: Optional[str] = None) -> NameData:
        """按组缓存的一次解析；``load`` 与 ``load_appellations`` 共用结果。"""
        cached = self._cache.get(group)
        if cached is not None:
            return cached
        csv_path = self.resolve(group)
        (surnames, weights, names, name_weights,
         lasts, last_weights, sep) = self._read_names(csv_path, group)
        nicks, appellations = self._read_nicks(group, csv_path)
        data = NameData(
            surnames=surnames,
            surname_weights=weights,
            names=names,
            name_weights=name_weights,
            lasts=lasts,
            last_weights=last_weights,
            nicks=nicks,
            appellations=appellations,
            sep=sep,
        )
        self._cache[group] = data
        return data

    @staticmethod
    def _rows(path: str, label: str, group: Optional[str]) -> Optional[List[Dict[str, str]]]:
        """整张表读成字典行；文件不存在返回 None，读坏了打印并返回空表。"""
        if not os.path.exists(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8-sig') as f:
                return list(csv.DictReader(f))
        except Exception as e:
            print(f"加载{label} {group or DEFAULT_MATERIAL_TABLE} 失败: {e}")
            return []

    def _read_names(self, path: str, group: Optional[str]):
        """姓名表 → 三段候选、各自权重与整表分隔符。

        每一格独立收集：空单元格不贡献候选，``NONE`` 贡献一个空候选；
        非正权重与坏权重按不入场处理（坏值先按 1 读，和旧表一致）。
        ``sep`` 取第一个非空值，``SPACE`` 映射成空格，其余按字面值。
        """
        surnames: List[str] = []
        surname_weights: List[float] = []
        names: List[str] = []
        name_weights: List[float] = []
        lasts: List[str] = []
        last_weights: List[float] = []
        sep = ""
        sep_warned = False
        for row in self._rows(path, "姓名表", group) or []:
            for key, values, weights, weight_key in (
                    ("surname", surnames, surname_weights, "ppm"),
                    ("name", names, name_weights, "name_ppm"),
                    ("last", lasts, last_weights, "last_ppm")):
                value = _part_cell(row, key)
                if value is None:
                    continue
                weight = _number_cell(row, weight_key, 1.0)
                if weight > 0:
                    values.append(value)
                    weights.append(weight)

            raw_sep = (row.get("sep") or "").strip()
            if not raw_sep:
                continue
            value = " " if raw_sep.upper() == "SPACE" else raw_sep
            if not sep:
                sep = value
            elif value != sep and not sep_warned:
                print(f"姓名表 {group or DEFAULT_MATERIAL_TABLE} 的 sep 不一致，"
                      f"按第一个值 {sep!r} 拼接")
                sep_warned = True
        return surnames, surname_weights, names, name_weights, lasts, last_weights, sep

    def _read_nicks(self, group: Optional[str], names_path: str) -> Tuple[List[NickEntry], List[AppellationEntry]]:
        nicks_path = self.resolve_nicks(group)
        rows = self._rows(nicks_path, "昵称表", group)
        if rows is None:
            # 拆分前的旧包：昵称列还在姓名表里
            rows = self._rows(names_path, "姓名表", group) or []
        nicks: List[NickEntry] = []
        appellations: List[AppellationEntry] = []
        for row in rows:
            nick, appellation = _parse_row(row)
            if nick is not None:
                nicks.append(nick)
            if appellation is not None:
                appellations.append(appellation)
        return nicks, appellations


def _part_cell(row: Dict[str, str], key: str) -> Optional[str]:
    """姓名的一段；空单元格返回 ``None``，``NONE`` 返回空候选。"""
    value = (row.get(key) or "").strip()
    if not value:
        return None
    return "" if value == NONE else value


def _number_cell(row: Dict[str, str], key: str, default: float) -> float:
    """数值列；缺列、空值、坏值都按默认值。"""
    try:
        return float((row.get(key) or "").strip() or default)
    except ValueError:
        return default


def _parse_row(row: Dict[str, str]):
    """一行昵称表 → ``(昵称条目 | None, 称呼池条目 | None)``。

    ``nick`` 为空的行整行跳过（与拆分前一致）；``nick`` 为 ``NONE`` 的行不参与
    掷昵称，只把称呼列放进池。称呼列三种取值的含义见 ``NONE`` 常量：文本＝
    行内绑定，空＝从池抽，``NONE``＝明确不给。行内称呼同时是池的一条，除非它
    就是 ``NONE``。
    """
    nick = (row.get("nick") or "").strip()
    if not nick:
        return None, None
    raw_appellation = (row.get("appellation") or "").strip()
    note = (row.get("nick_note") or "").strip()
    pool_only = nick == NONE
    has_appellation = bool(raw_appellation) and raw_appellation != NONE

    nick_slots = set() if pool_only else {int(n) for n in _SLOT_RE.findall(nick)}
    app_slots = {int(n) for n in _SLOT_RE.findall(raw_appellation)} if has_appellation else set()
    slots: Dict[int, Tuple[str, ...]] = {}
    broken_appellation = False
    for index in sorted(nick_slots | app_slots):
        values = _candidates(row.get(f"substitute_{index}", ""))
        if values:
            slots[index] = values
        elif index in nick_slots:
            print(f"昵称表：昵称 {nick!r} 缺 substitute_{index}，跳过这一行")
            return None, None
        else:
            print(f"昵称表：昵称 {nick!r} 的称呼缺 substitute_{index}，这行不给称呼")
            broken_appellation = True
    if broken_appellation:
        has_appellation = False

    entry = None
    if not pool_only:
        weight = _number_cell(row, "nick_weight", 1.0)
        if weight <= 0:
            # 权重 0 的行整行停用：既不入池，也不参与掷昵称。
            return None, None
        if has_appellation:
            mode = APPEL_BOUND
        elif raw_appellation == NONE or broken_appellation:
            mode = APPEL_NONE
        else:
            mode = APPEL_POOL
        entry = NickEntry(nick, weight, slots, note,
                          raw_appellation if has_appellation else "", mode)

    pool_entry = None
    pool_weight = _pool_weight(row, pool_only)
    if pool_weight > 0:
        if has_appellation:
            pool_entry = AppellationEntry(raw_appellation, pool_weight, slots, note)
        elif pool_only and raw_appellation == NONE:
            # 纯称呼行里的 NONE：池里的一条「这次不给称呼」，权重即留空比例
            pool_entry = AppellationEntry("", pool_weight, {}, note)
    return entry, pool_entry


def _pool_weight(row: Dict[str, str], pool_only: bool) -> float:
    """称呼作为池条目的权重。

    可选列 ``appellation_weight`` 优先（行内称呼想比别的更常被借用时就填它）；
    纯称呼行没有昵称可加权，权重就写在 ``nick_weight`` 那一列；其余按等权 1。
    """
    if "appellation_weight" in row:
        return _number_cell(row, "appellation_weight", 1.0)
    if pool_only:
        return _number_cell(row, "nick_weight", 1.0)
    return 1.0
