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


def _candidates(cell: str) -> Tuple[str, ...]:
    """``"啊啊啊啊, 呜呜呜"`` → 去空、去重、保序的候选元组。"""
    items = (part.strip() for part in _CANDIDATE_RE.split(cell or ""))
    return tuple(dict.fromkeys(item for item in items if item))


@dataclass(frozen=True)
class NickEntry:
    """昵称表里的一行：昵称与可选的实际称呼，可带 ``{1}`` 轮换槽位与自己的权重。

    ``appellation`` 是称呼列的实际称呼（世界里她实际被叫的名字，供 AI 语境
    使用）；列空表示未附，掷出后由调用方默认姓名。``note`` 是 ``nick_note``
    列的原样文本，只用来在表里说明这一行是什么（原句、家族池、保留原因），
    不参与渲染，也不影响抽取权重。
    """

    text: str
    weight: float = 1.0
    substitutes: Dict[int, Tuple[str, ...]] = field(default_factory=dict)
    note: str = ""
    appellation: str = ""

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


class NameRepo:
    """姓名表与昵称表读取器：定位取材表组内的 ``names.csv`` 与 ``nicks.csv``。"""

    def __init__(self, world_state=None):
        self._world_state = world_state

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
        ``appellation`` 称呼列缺省按未附处理；称呼槽位缺候选只丢称呼、不丢整行。
        ``nick_note`` 是纯说明列，缺这列按空注释处理。

        昵称表缺席时按惯例回落到内置组；``nicks.csv`` 在整个回落链上都找不到
        （拆分前导出的旧包把昵称写在姓名表里）时，退回读姓名表的 ``nick`` 列，
        读法与拆分前一致。
        """
        csv_path = self.resolve(group)
        surnames, weights, names = self._read_names(csv_path, group)
        nicks = self._read_nicks(group, csv_path)
        return surnames, weights, names, nicks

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
        surnames: List[str] = []
        weights: List[float] = []
        names: List[str] = []
        for row in self._rows(path, "姓名表", group) or []:
            surname = (row.get('surname') or '').strip()
            name = (row.get('name') or '').strip()
            if surname:
                surnames.append(surname)
                try:
                    weights.append(float((row.get('ppm') or '').strip() or 1.0))
                except ValueError:
                    weights.append(1.0)
            if name:
                names.append(name)
        return surnames, weights, names

    def _read_nicks(self, group: Optional[str], names_path: str) -> List[NickEntry]:
        nicks_path = self.resolve_nicks(group)
        rows = self._rows(nicks_path, "昵称表", group)
        if rows is None:
            # 拆分前的旧包：昵称列还在姓名表里
            rows = self._rows(names_path, "姓名表", group) or []
        nicks: List[NickEntry] = []
        for row in rows:
            entry = _nick_from_row(row)
            if entry is not None:
                nicks.append(entry)
        return nicks


def _nick_from_row(row: Dict[str, str]) -> Optional[NickEntry]:
    """一行昵称 → ``NickEntry``；空昵称、非正权重、缺槽位候选时返回 None。"""
    nick = (row.get('nick') or '').strip()
    if not nick:
        return None
    try:
        nick_weight = float((row.get('nick_weight') or '').strip() or 1)
    except ValueError:
        nick_weight = 1.0
    if nick_weight <= 0:
        return None
    appellation = (row.get('appellation') or '').strip()
    nick_slots = {int(n) for n in _SLOT_RE.findall(nick)}
    appellation_slots = {int(n) for n in _SLOT_RE.findall(appellation)}
    slots: Dict[int, Tuple[str, ...]] = {}
    for index in sorted(nick_slots | appellation_slots):
        values = _candidates(row.get(f'substitute_{index}', ''))
        if values:
            slots[index] = values
        elif index in nick_slots:
            print(f"昵称表：昵称 {nick!r} 缺 substitute_{index}，跳过这一行")
            return None
        else:
            print(f"昵称表：昵称 {nick!r} 的称呼缺 substitute_{index}，称呼按未附处理")
            appellation = ""
    note = (row.get('nick_note') or '').strip()
    return NickEntry(nick, nick_weight, slots, note, appellation)
