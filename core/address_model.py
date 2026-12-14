"""地标风格 / 独特地标 / 描述风格的注册地址系统。

地址格式（新分离写法）：:

    <绝对规模>@[<私有名或*>!]<维度>-<一级地域>-<二级地域>-<三级地域>

- 绝对规模：以 ``_`` 分隔的 3 个数字，按 一级/二级/三级 给出边长（米），
  例如 ``1e5_5e3_1e2`` = 一级地域 100 km、二级地域 5 km、三级地域 100 m。
  绝对规模**必须提供**（除非地址仅包含维度，不包含任何地域段）。
- ``@`` 之后、``!`` 之前是“约束段”（可有可无；空或 ``*`` 表示不指定私有名）：
  - 完全没有 ``@...!`` 段 → 不可与任何带约束的地址匹配（仅用于无约束地址）；
  - ``@!`` / ``@*!`` → 只能与**相同规模组**的地址匹配；
  - ``@abc!`` → 只能与规模组相同、且私有名恰为 ``abc`` 的地址匹配。
  注：``*`` 与空等价（都只要求规模组相同）。
- ``-`` 连接维度与地域 id。地域 id 为任意字母/数字/下划线，不再兼任缩放指数。
- 维度为字母/数字/下划线，长度 1~48。

距离规则
--------
- 两地址相同 → 距离 0。
- 一方包含另一方 → 距离是区间：若被查询的一方（第一个参数）更粗，
  距离在 ``0`` 到该方最小单元边长之间；若目标更粗，距离为 ``0``。
  ``distance_m`` 返回区间下界（兼容旧调用），``distance_interval_m``
  返回完整区间，供需要“定位精度”判断的调用方使用。
- 其余情况（同一维度）：以"共同前缀之后编号首次不同"的那一级作为分歧级，
  距离查注册表的横向声明（``links``：``adjacent`` 一层一步、``same`` 零权，
  见「邻接 / 同址声明」一节）：
  - 双方精度正好停在分歧级、该级有声明链 → 链和；
  - 只有更粗一级的声明 → 区间 ``(0, 该级单元边长)``：知道"通"，不知道"多远"；
  - 没有任何声明可依 → ``½ × 上一级单元边长``（一级分歧的上一级是维度、
    尚无规模，沿用双方该级边长均值）。
- 维度不同 → 距离未知（不可达）。

相对地址
--------
地标可以只写风格注册地址之下的剩余级（如风格注册到 ``RW-CN1``，地标写
``East-3``）。``parse_full`` 只接受完整地址；``parse_address(text, base)``
在给出 ``base`` 时把无 ``@``、含 ``-`` 的文本解析为相对后缀。组合时
``compose_address_ex`` 会拒绝跨维度、分支分叉、层级超过三级和私有名冲突，
不再“尽量拼接”。

邻接 / 同址声明
--------------
地址只描述纵向包含；同级两块地是接壤还是隔了半个世界，由注册表在节点上
用 ``links`` 声明（不进地址文本，见「邻接 / 同址声明」一节）：上级
``adjacent`` 回答"能不能过去"，下级 ``same`` 回答"从哪个口过去"。声明
只改距离档与同址判定，不改地址文本本身。

配对规则
--------
- 判定统一经 ``relate`` 一次算清（``AddressRelation``：空间关系 / 距离区间 /
  私有名约束）；``touches`` / ``covers`` / ``can_pair`` / ``distance_interval_m``
  等为兼容保留的薄封装，消费端不要再各自拼装规则。
- 地域序列同址 / 互相包含即可配对（不再要求规模三元组相等）；
- 私有名约束仍然有效：一方声明了私有名时，另一方必须声明相同私有名。
- 私有名取"最先声明的值"：地址树中子地址的私有名覆写无效（想在其他私有名
  的语境下扩展，应申领平行地址）；组合时风格（较粗一方）的约束优先。

风格注册地址通常包含绝对规模和前几级地域；地标注册地址仅含剩余级（可省略规模，
继承风格的规模）。组合时规模的优先级为"更细的一方胜出"（地标的规模覆写风格的
规模），约束的优先级为"先声明的一方胜出"。
"""

import heapq
import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from paths import data_dir

LEVEL_NAMES = ("world", "large", "medium", "small")
LEVEL_LABELS = {"world": "维度", "large": "一级地域", "medium": "二级地域", "small": "三级地域"}
REGION_LABELS = ("一级地域", "二级地域", "三级地域")

MAX_PARTS = 4

_WORLD_RE = re.compile(r"^[A-Za-z0-9_]{1,48}$")
_REGION_RE = re.compile(r"^[A-Za-z0-9_]{1,16}$")          # 地域id，字母数字下划线
_CHUNK_RE = re.compile(r"^[A-Za-z0-9_]{0,64}$")          # 私有名允许空
_SCALE_ITEM_RE = re.compile(r"^\d+(\.\d+)?([eE][+-]?\d+)?$")


@dataclass
class Addr:
    """解析后的完整地址。"""
    world: str
    regions: Tuple[str, str, str]   # (一级, 二级, 三级)，缺省为 ""
    scale: Tuple[float, float, float]   # (一级,二级,三级) 边长（米），必须存在（除非纯维度）
    scale_raw: str                  # 原始规模字符串，如 "1e5_5e3_1e2"
    chunk: str                      # 约束段私有名，"" 或 "*" 表示不指定；其他为具体名
    has_mark: bool                  # 是否带有 @...! 段（带则要求规模组/私有名匹配）
    relative: bool = False          # 是否由相对后缀 + base 组合而来（仅 parse_address 会置位）

    @property
    def depth(self) -> int:
        if not self.world:
            return 0
        return 1 + sum(1 for r in self.regions if r)

    @property
    def has_regions(self) -> bool:
        return any(self.regions)

    def ids_text(self) -> str:
        return "-".join(p for p in (self.world,) + self.regions if p)

    def prefix_text(self) -> str:
        """重建地址中的“规模/约束段”前缀。"""
        if not self.has_mark and not self.scale_raw:
            return ""
        return f"{self.scale_raw}@{self.chunk}!"


def _parse_scale(text: str) -> Optional[Tuple[float, float, float]]:
    if not text:
        return None
    items = [t.strip() for t in text.split("_") if t.strip()]
    if len(items) != 3:
        return None
    values = []
    for it in items:
        if not _SCALE_ITEM_RE.match(it):
            return None
        try:
            values.append(float(it))
        except ValueError:
            return None
    return (values[0], values[1], values[2])


def parse_full(text: str) -> Optional[Addr]:
    """解析地址；非法/空返回 None。

    强制要求：
    - 纯维度（如 "world"）允许没有 @...! 段，且无地域；
    - 包含地域（至少一级）必须提供绝对规模（即必须有 @ 且 scale_raw 非空）。
    """
    s = (text or "").strip()
    if not s:
        return None

    scale_raw = ""
    chunk = ""
    has_mark = False
    at = s.find("@")
    if at < 0:
        # 没有 @，必须是纯维度（无 '-'）
        if "-" in s:
            return None   # 有地域但缺少规模，非法
        # 纯维度
        if not _WORLD_RE.match(s):
            return None
        return Addr(world=s, regions=("", "", ""), scale=(0.0, 0.0, 0.0),
                    scale_raw="", chunk="", has_mark=False)
    else:
        # 有 @，解析前缀和剩余
        has_mark = True
        pre = s[:at].strip()
        rest = s[at+1:].strip()
        if not pre:
            return None   # 必须有绝对规模
        scale_raw = pre
        scale = _parse_scale(scale_raw)
        if scale is None:
            return None

        # 分离 ! 后与 ! 前
        bang = rest.find("!")
        if bang < 0:
            chunk = ""
            ids_text = rest
        else:
            chunk = rest[:bang]
            ids_text = rest[bang+1:]

        # 校验私有名
        if chunk not in ("", "*") and not _CHUNK_RE.match(chunk):
            return None

        # 解析地域段
        raw_parts = [p.strip() for p in ids_text.split("-") if p.strip()]
        if not raw_parts or len(raw_parts) > MAX_PARTS:
            return None
        if not _WORLD_RE.match(raw_parts[0]):
            return None
        world = raw_parts[0]
        regions = ["", "", ""]
        for i in range(1, len(raw_parts)):
            seg = raw_parts[i]
            if not _REGION_RE.match(seg):
                return None
            regions[i-1] = seg

        return Addr(world=world,
                    regions=(regions[0], regions[1], regions[2]),
                    scale=scale,
                    scale_raw=scale_raw,
                    chunk=chunk,
                    has_mark=has_mark)


def _parse_relative_ex(text: str, base: Addr):
    """把 ``East-3`` 这类剩余级解析为 base 之下的相对地址。"""
    s = (text or "").strip()
    parts = [p.strip() for p in s.split("-") if p.strip()]
    if not parts:
        return None, "相对地址为空"
    if len(parts) > 3:
        return None, "地址层级超过三级"
    for seg in parts:
        if not _REGION_RE.match(seg):
            return None, f"地域段 '{seg}' 应为字母/数字/下划线"
    base_regions = [p for p in base.regions if p]
    combined = base_regions + parts
    if len(combined) > 3:
        return None, "地址层级超过三级"
    if not base.scale_raw:
        return None, "相对地址需要风格注册地址提供绝对规模"
    regions = (combined + ["", "", ""])[:3]
    return Addr(world=base.world,
                regions=(regions[0], regions[1], regions[2]),
                scale=base.scale,
                scale_raw=base.scale_raw,
                chunk=base.chunk,
                has_mark=base.has_mark,
                relative=True), ""


def parse_address_ex(text: str, base=None):
    """解析地址，支持相对写法。返回 ``(Addr, 错误文本)``。

    - 有 ``@``：按完整地址解析；
    - 无 ``@``、无 ``-``：有 ``base`` 时按剩余一级解析，否则按纯维度解析；
    - 无 ``@``、有 ``-``：需要 ``base``（风格注册地址），按剩余级解析。
    """
    s = (text or "").strip()
    if not s:
        return None, ""
    if "@" in s:
        addr = parse_full(s)
        return addr, "" if addr is not None else "地址格式不正确"
    if "-" not in s and base is None:
        addr = parse_full(s)
        return addr, "" if addr is not None else "维度格式不正确"

    if base is None:
        return None, "相对地址需要风格注册地址作为基准"
    base_addr = parse_full(base) if isinstance(base, str) else base
    if not isinstance(base_addr, Addr) or not base_addr.world:
        return None, "风格注册地址无法解析，不能使用相对地址"
    parts = [p.strip() for p in s.split("-") if p.strip()]
    # 以 base 的维度开头却缺少规模，通常是“完整地址漏了 @”，不要误当成相对后缀
    if len(parts) > 1 and parts[0] == base_addr.world:
        return None, "包含地域段时必须提供绝对规模（...@...）"
    return _parse_relative_ex(s, base_addr)


def parse_address(text: str, base=None) -> Optional[Addr]:
    """解析地址（支持相对写法）；非法/空返回 None。"""
    return parse_address_ex(text, base)[0]


def split_address(text: str) -> List[str]:
    """返回地址的地域 id 段列表（不含前缀）。"""
    addr = parse_full(text)
    if addr is None:
        return []
    return [p for p in (addr.world,) + addr.regions if p]


def parse_parts(text: str) -> Optional[Tuple[str, str, str, str]]:
    """返回 (world, large, medium, small) 元组（仅地域 id）。"""
    addr = parse_full(text)
    if addr is None:
        return None
    return (addr.world, addr.regions[0], addr.regions[1], addr.regions[2])


def world_of(text: str) -> str:
    addr = parse_full(text)
    return addr.world if addr else ""


def valid_world_id(text: str) -> bool:
    """维度段（地址第一段）是否合法：字母/数字/下划线，1~48 位。"""
    return bool(text) and bool(_WORLD_RE.match(text))


def depth_of(text: str) -> int:
    addr = parse_full(text)
    return addr.depth if addr else 0


def addr_widths(addr: Addr) -> Tuple[float, float, float]:
    """返回 (一级,二级,三级) 边长（米）。要求地址必须已有 scale。"""
    if addr.scale is None:
        raise ValueError(f"地址 {addr.ids_text()} 缺少绝对规模")
    return addr.scale


def cell_width_m(full_addr_text: str) -> float:
    """返回完整地址所在“最小单元”的边长（米）。"""
    addr = parse_full(full_addr_text)
    if addr is None:
        return 0.0
    if addr.regions[2]:
        return addr_widths(addr)[2]
    if addr.regions[1]:
        return addr_widths(addr)[1]
    if addr.regions[0]:
        return addr_widths(addr)[0]
    return 0.0   # 纯维度，无单元


def _chunk_requirement_ok(this: Addr, other: Addr) -> bool:
    """检查 this 声明的私有名约束对 other 是否满足。

    规模一致性不再作为配对条件（由注册表地址树保证），私有名仍有效。
    """
    if not this.has_mark:
        return True
    if this.chunk not in ("", "*"):
        return other.chunk == this.chunk
    return True


# ==================== 邻接 / 同址声明（横向关系） ====================

#: 两块地接壤：一步的代价按声明所在层的单元边长算
LINK_ADJACENT = "adjacent"
#: 两格是同一处：零权；要求同级同边长，且父级已声明相邻 / 同址
LINK_SAME = "same"

#: 生效
LINK_OK = "ok"
#: 单方面声明：对方没有反向声明，暂不生效
LINK_PENDING = "pending"
#: 悬空：父级没有相邻 / 同址声明，暂不生效
LINK_DANGLING = "dangling"

# 本地注册表缓存（注册表客户端 decode 后的 {data, fetched_at, gist_updated_at}）
_REGISTRY_CACHE_REL = os.path.join("user", "address_registry.json")


@dataclass(frozen=True)
class Link:
    """一条横向声明：``src`` 与 ``dst`` 同址或接壤。

    路径是完整 id 序列（维度 + 各级地域），``level`` 是声明所在层
    （0=一级、1=二级、2=三级）；``cost`` 是走这一步的代价（米），``same``
    恒为 0，``adjacent`` 取该层双方边长均值。
    """

    kind: str
    src: Tuple[str, ...]
    dst: Tuple[str, ...]
    level: int
    cost: float = 0.0
    status: str = LINK_OK

    @property
    def active(self) -> bool:
        return self.status == LINK_OK

    def label(self) -> str:
        arrow = "≡" if self.kind == LINK_SAME else "~"
        return f"{path_text(self.src)} {arrow} {path_text(self.dst)}"


@dataclass
class DeclarationSet:
    """注册表里的横向声明，解析后即按层建好图。

    - ``graph[(world, level)][path]``：``[(邻居路径, 代价)]``，双向；
    - ``groups[(world, level)]``：``path -> 同址组代表路径``（组代表取字典序最小）；
    - ``by_node[path]``：该节点自己写的声明（含未生效项），供界面显示三态；
    - ``issues``：被忽略或待确认的声明，给作者看的一句话说明。
    """

    links: List[Link] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)
    graph: Dict[Tuple[str, int], Dict[Tuple[str, ...], List[tuple]]] = field(
        default_factory=dict)
    groups: Dict[Tuple[str, int], Dict[Tuple[str, ...], Tuple[str, ...]]] = field(
        default_factory=dict)
    by_node: Dict[Tuple[str, ...], List[Link]] = field(default_factory=dict)

    def has_data(self) -> bool:
        return bool(self.graph)


def path_text(path) -> str:
    """id 路径 → 地址文本（不含规模 / 私有名）。"""
    return "-".join(p for p in path if p)


def _declared_path(text, world: str) -> Optional[Tuple[str, ...]]:
    """``links[].to`` → 完整 id 路径；允许相对维度书写（``CN1-Shanghai``）。"""
    s = (text or "").strip()
    if not s:
        return None
    parts = [p.strip() for p in s.split("-") if p.strip()]
    if not parts:
        return None
    ids = parts if parts[0] == world else [world] + parts
    if len(ids) > MAX_PARTS or not _WORLD_RE.match(ids[0]):
        return None
    for seg in ids[1:]:
        if not _REGION_RE.match(seg):
            return None
    return tuple(ids)


def _walk_claims(data) -> tuple:
    """读注册表树 → ``(已申领路径, (维度, 层, 路径) → 边长, [(路径, 层, 原始声明)], 问题)``。

    边长沿路径继承（一级带 3 个、二级可选 2 个、三级可选 1 个），与注册表
    客户端的扁平化同口径。旧扁平格式没有树，也就没有横向声明。
    """
    paths: Dict[str, set] = {}
    widths: Dict[tuple, float] = {}
    raw: List[tuple] = []
    issues: List[str] = []
    worlds = data.get("worlds") if isinstance(data, dict) else None
    if not isinstance(worlds, dict):
        return paths, widths, raw, issues

    def walk(node, ids, inherited, level: int, world: str) -> None:
        node = node if isinstance(node, dict) else {}
        scale = list(inherited)
        raw_scale = node.get("scale")
        if isinstance(raw_scale, list):
            for offset, value in enumerate(raw_scale):
                if level + offset >= 3:
                    break
                try:
                    width = float(value)
                except (TypeError, ValueError):
                    continue
                if width > 0:
                    scale[level + offset] = width
        path = tuple(ids)
        paths.setdefault(world, set()).add(path)
        if 0 <= level < 3 and scale[level] > 0:
            widths[(world, level, path)] = scale[level]
        links = node.get("links")
        if isinstance(links, list):
            raw.append((path, level, links))
        regions = node.get("regions")
        if not isinstance(regions, dict):
            return
        for rid, child in regions.items():
            rid = str(rid).strip()
            if not _REGION_RE.match(rid):
                continue
            walk(child, ids + [rid], scale, level + 1, world)

    for world, wnode in worlds.items():
        world = str(world).strip()
        if not _WORLD_RE.match(world):
            continue
        paths.setdefault(world, set()).add((world,))
        wnode = wnode if isinstance(wnode, dict) else {}
        if isinstance(wnode.get("links"), list):
            issues.append(f"{world}：维度节点没有同级，不能写 links，已忽略")
        regions = wnode.get("regions")
        if not isinstance(regions, dict):
            continue
        for rid, child in regions.items():
            rid = str(rid).strip()
            if not _REGION_RE.match(rid):
                continue
            walk(child, [world, rid], (0.0, 0.0, 0.0), 0, world)
    return paths, widths, raw, issues


def parse_declarations(data) -> DeclarationSet:
    """解析注册表里的 ``links``：校验同级、同边长、父级前提、悬空与单方面。

    不合格项只留一句话问题、不进图：一条坏声明不该让整张注册表失效，也不该
    悄悄改动距离。
    """
    result = DeclarationSet()
    paths, widths, raw, issues = _walk_claims(data)
    result.issues.extend(issues)
    if not raw:
        return result

    def width_of(world: str, level: int, path) -> float:
        return widths.get((world, level, path), 0.0)

    declared = set()      # (kind, src, dst) 通过语法/数据校验的声明
    candidates: List[Link] = []
    for path, level, items in raw:
        world = path[0]
        for item in items:
            if not isinstance(item, dict):
                result.issues.append(f"{path_text(path)}：声明应为 {{kind, to}} 对象，已忽略")
                continue
            kind = str(item.get("kind") or "").strip().lower()
            if kind not in (LINK_ADJACENT, LINK_SAME):
                result.issues.append(f"{path_text(path)}：未知声明类型「{kind}」，已忽略")
                continue
            dst = _declared_path(item.get("to"), world)
            if dst is None:
                result.issues.append(
                    f"{path_text(path)}：声明目标「{item.get('to')}」不是合法路径，已忽略")
                continue
            if dst not in paths.get(world, set()):
                result.issues.append(
                    f"{path_text(path)}：声明目标 {path_text(dst)} 未申领，已忽略")
                continue
            if len(dst) != len(path):
                result.issues.append(
                    f"{path_text(path)}：声明目标 {path_text(dst)} 与自身不同级，已忽略")
                continue
            own = width_of(world, level, path)
            other = width_of(world, level, dst)
            if kind == LINK_SAME and not (
                    own > 0 and other > 0 and abs(own - other) <= 1e-9 * max(own, other)):
                result.issues.append(
                    f"{path_text(path)}：同址声明要求同级同边长（对方 {other:g} 米），已忽略")
                continue
            declared.add((kind, path, dst))
            cost = 0.0 if kind == LINK_SAME else (own + other) / 2.0
            candidates.append(Link(kind, path, dst, level, cost))

    # 逐层升序判定：同址的父级前提用的是更粗一级的结论，先算粗层
    active = set()
    reported = set()    # 同一对的两个方向只报一次
    for level in range(3):
        for link in [item for item in candidates if item.level == level]:
            status, note = LINK_OK, ""
            if link.kind == LINK_SAME:
                parent_ok = link.src[:-1] == link.dst[:-1] or any(
                    (kind, left, right) in active
                    for kind in (LINK_ADJACENT, LINK_SAME)
                    for left, right in ((link.src[:-1], link.dst[:-1]),
                                        (link.dst[:-1], link.src[:-1])))
                if not parent_ok:
                    status, note = LINK_DANGLING, "父级未声明相邻 / 同址"
                elif (LINK_SAME, link.dst, link.src) not in declared:
                    status, note = LINK_PENDING, "对方未反向声明"
            resolved = Link(link.kind, link.src, link.dst, link.level,
                            link.cost, status)
            result.links.append(resolved)
            result.by_node.setdefault(link.src, []).append(resolved)
            if status == LINK_OK:
                active.add((link.kind, link.src, link.dst))
                continue
            pair = (link.kind, frozenset((link.src, link.dst)))
            if pair in reported:
                continue
            reported.add(pair)
            suffix = "，暂不生效" if status == LINK_DANGLING else "，待确认"
            result.issues.append(f"{resolved.label()}：{note}{suffix}")

    for link in result.links:
        if not link.active:
            continue
        bucket = result.graph.setdefault((link.src[0], link.level), {})
        bucket.setdefault(link.src, []).append((link.dst, link.cost))
        bucket.setdefault(link.dst, []).append((link.src, link.cost))

    # 同址组：并查集，组代表取字典序最小的成员路径（书写顺序不影响归并）
    parent: Dict[Tuple[str, ...], Tuple[str, ...]] = {}

    def find(node):
        parent.setdefault(node, node)
        root = node
        while parent[root] != root:
            root = parent[root]
        while parent[node] != root:
            parent[node], node = root, parent[node]
        return root

    for link in result.links:
        if link.kind != LINK_SAME or not link.active:
            continue
        left, right = find(link.src), find(link.dst)
        if left != right:
            if left > right:
                left, right = right, left
            parent[right] = left
    for node in list(parent):
        result.groups.setdefault((node[0], len(node) - 2), {})[node] = find(node)
    return result


# 注入源（测试 / 注册表客户端）；None = 读本地注册表缓存
_decl_override = None
_decl_cache: Dict[str, object] = {"mtime": None, "set": None, "override": None}


def set_adjacency_declarations(source=None) -> None:
    """注入横向声明来源：注册表 dict 或 ``DeclarationSet``；传 None 恢复读缓存。

    判定只需要"哪些地域接壤、哪些格子同一处"，不需要联网。
    """
    global _decl_override
    _decl_override = source
    _decl_cache["override"] = None


def get_declarations() -> DeclarationSet:
    """当前生效的横向声明（注入优先，否则按 mtime 缓存读本地注册表）。"""
    if _decl_override is not None:
        if isinstance(_decl_override, DeclarationSet):
            return _decl_override
        cached = _decl_cache.get("override")
        if cached is not None and cached[0] is _decl_override:
            return cached[1]
        parsed = parse_declarations(_decl_override)
        _decl_cache["override"] = (_decl_override, parsed)
        return parsed
    path = os.path.join(data_dir(), _REGISTRY_CACHE_REL)
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return DeclarationSet()
    if _decl_cache.get("mtime") == mtime and _decl_cache.get("set") is not None:
        return _decl_cache["set"]
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return _decl_cache.get("set") or DeclarationSet()
    data = payload.get("data") if isinstance(payload, dict) else None
    parsed = parse_declarations(data if isinstance(data, dict) else {})
    _decl_cache["mtime"] = mtime
    _decl_cache["set"] = parsed
    return parsed


def _chain_cost(world: str, level: int, start, goal,
                declarations: Optional[DeclarationSet] = None) -> Optional[float]:
    """同一层声明图上两点间的最短代价；不连通返回 None。

    只沿该层的声明走（``same`` 零权、``adjacent`` 一层一步），不跨层、
    不跨父级做传递闭包。
    """
    if start == goal:
        return 0.0
    decls = declarations or get_declarations()
    graph = decls.graph.get((world, level))
    if not graph or start not in graph:
        return None
    best = {start: 0.0}
    heap = [(0.0, start)]
    while heap:
        cost, node = heapq.heappop(heap)
        if node == goal:
            return cost
        if cost > best.get(node, float("inf")):
            continue
        for neighbor, step in graph.get(node, ()):
            total = cost + step
            if total < best.get(neighbor, float("inf")):
                best[neighbor] = total
                heapq.heappush(heap, (total, neighbor))
    return None


def _same_rep(world: str, level: int, path,
              declarations: Optional[DeclarationSet] = None):
    """同址组代表路径；该路径未参与生效的同址声明返回 None。"""
    decls = declarations or get_declarations()
    return (decls.groups.get((world, level)) or {}).get(tuple(path))


def _same_joined(declarations: DeclarationSet, world: str, level: int,
                 left, right) -> bool:
    """两个同级路径是否已声明为同一处。"""
    group = declarations.groups.get((world, level))
    if not group:
        return False
    rep_left = group.get(tuple(left))
    return rep_left is not None and rep_left == group.get(tuple(right))


def declaration_hints(text: str,
                      declarations: Optional[DeclarationSet] = None) -> List[str]:
    """某地址在注册表里被声明的横向关系（界面小字用；不进提示词）。

    三态并区分来源：``同一处`` 是本条 ``same`` 声明、``邻近`` 是本条或对方
    的 ``adjacent`` 声明；粗层声明只到该层，更细的格子按未声明算，所以单独
    起一行说明。一条声明都没有时给「未声明」，免得作者以为写进地址就通了。
    """
    addr = parse_full(text)
    if addr is None or not addr.world:
        return []
    path = tuple(p for p in (addr.world,) + addr.regions if p)
    level = len(path) - 2
    if level < 0:
        return []
    decls = declarations if declarations is not None else get_declarations()
    lines: List[str] = []
    seen = set()
    for link in decls.by_node.get(path, ()):
        seen.add((link.kind, frozenset((path, link.dst))))
        if link.kind == LINK_SAME:
            if link.active:
                lines.append(f"同一处：{path_text(link.dst)}（注册表声明）")
            elif link.status == LINK_PENDING:
                lines.append(f"同址待确认：{path_text(link.dst)}（对方未反向声明）")
            else:
                lines.append(f"同址未生效：{path_text(link.dst)}（父级未声明相邻）")
        elif link.active:
            lines.append(f"邻近：{path_text(link.dst)}（注册表声明）")
    for link in decls.links:
        if link.dst != path or link.src == path or not link.active:
            continue
        if (link.kind, frozenset((path, link.src))) in seen:   # 双方都写了的同一对
            continue
        kind_text = "同一处" if link.kind == LINK_SAME else "邻近"
        lines.append(f"{kind_text}：{path_text(link.src)}（对方声明）")
    for upper in range(level - 1, -1, -1):
        ancestor = path[:upper + 2]
        for link in decls.by_node.get(ancestor, ()):
            if link.kind != LINK_ADJACENT or not link.active:
                continue
            lines.append(f"邻近（经 {path_text(ancestor)} ~ {path_text(link.dst)}）："
                         "只到该层，更细的格子仍按未声明算")
    if not lines:
        lines.append("未声明：与同一上级下的其他地域不视为相邻"
                     "（距离按上一级的一半估远）")
    return lines


# ==================== 关系代数：配对 / 距离的单一事实来源 ====================

#: 任一地址无法解析
REL_INVALID = "invalid"
#: 不在同一维度，距离不可达
REL_WORLD_MISMATCH = "world_mismatch"
#: 地域序列完全一致
REL_SAME = "same"
#: 查询方更粗：查询方的作用域包含目标
REL_CONTAINS = "contains"
#: 查询方更细：查询方落在目标的作用域内
REL_INSIDE = "inside"
#: 同维度，但在某一级地域分叉
REL_DIVERGENT = "divergent"


@dataclass
class AddressRelation:
    """``relate`` 的判定结果：空间关系、距离区间与私有名约束一次算清。

    消费端（地址规划、描述配对、副本准入）从这里取关系结果，不再各自
    组合 ``touches`` / ``covers`` / ``distance_*`` 原语。
    """

    kind: str                                # REL_* 之一
    diverge_level: int                       # 首个分歧级（0=一级…2=三级）；无分歧为 -1
    interval: Optional[Tuple[float, float]]  # 距离区间（米）；不可达为 None
    chunk_ok: bool                           # 私有名约束是否互相满足
    lcp_depth: int                           # 最长公共前缀深度（维度计 1；跨维度为 0）

    def same_branch(self) -> bool:
        """地域序列是否同址或互相包含（不含私有名约束）。"""
        return self.kind in (REL_SAME, REL_INSIDE, REL_CONTAINS)

    def pairable(self) -> bool:
        """能否配对：同址 / 互相包含，且私有名约束互相满足。"""
        return self.same_branch() and self.chunk_ok


def _deepest_level(addr: Addr) -> int:
    """地址最深一级地域的层序（0=一级…2=三级）；纯维度返回 -1。"""
    return sum(1 for region in addr.regions if region) - 1


def _width_at(addr: Addr, level: int) -> float:
    if addr.scale is None or not (0 <= level < 3):
        return 0.0
    return addr.scale[level]


def _undeclared_estimate(a: Addr, b: Addr, level: int) -> Tuple[float, float]:
    """没有任何声明可依时的估远值：``½ × 上一级单元边长``。

    "同父兄弟推不出相邻"：编号不含方位，两块同父格子可能挨着，也可能在父级
    两头，所以这里给的是估远，不是真的量过。一级分歧的上一级是维度、尚无
    申报规模，沿用双方该级边长均值。
    """
    if level > 0:
        parent = (_width_at(a, level - 1) + _width_at(b, level - 1)) / 2.0
        if parent > 0:
            return (parent / 2.0, parent / 2.0)
    estimate = (_width_at(a, level) + _width_at(b, level)) / 2.0
    return (estimate, estimate)


def _divergent_interval(a: Addr, b: Addr, level: int,
                        declarations: DeclarationSet) -> Tuple[float, float]:
    """分歧级距离：声明图给出准确值，粗层声明只给区间，无声明给估远。"""
    world = a.world
    deepest_a, deepest_b = _deepest_level(a), _deepest_level(b)
    finest = min(deepest_a, deepest_b)
    for candidate_level in range(finest, level - 1, -1):
        left = (world,) + a.regions[:candidate_level + 1]
        right = (world,) + b.regions[:candidate_level + 1]
        cost = _chain_cost(world, candidate_level, left, right, declarations)
        if cost is None:
            continue
        if candidate_level == finest and deepest_a == deepest_b:
            # 两侧精度正好停在这一级：声明链算的就是这两块地
            return (cost, cost)
        # 粗层声明 + 细层查询：知道"通"，但格子内部落在哪不清楚
        return (0.0, max(_width_at(a, candidate_level),
                         _width_at(b, candidate_level)))
    return _undeclared_estimate(a, b, level)


def _textual_lcp_depth(a: Addr, b: Addr) -> int:
    """逐字相同的地域前缀深度（维度计 1）；不看声明。"""
    depth = 1
    for level in range(3):
        sa, sb = a.regions[level], b.regions[level]
        if sa and sb and sa == sb:
            depth += 1
        else:
            break
    return depth


def relate(a_text: str, b_text: str) -> AddressRelation:
    """一次算清两个地址的关系。

    ``a_text`` 是查询方（通常是角色位置），``b_text`` 是目标（地标 / 方案
    地址）。距离口径：

    - 目标包含查询方（INSIDE）→ ``(0, 0)``，目标区域内的距离按 0 计；
    - 查询方包含目标（CONTAINS）→ ``(0, 查询方最小单元边长)``，
      因为位置只精确到该单元；纯维度位置用目标在该级的边长兜底；
    - 地域序列不同但已声明同一处（``same``）→ 视作同址，距离 ``(0, 0)``；
    - 分歧（DIVERGENT）→ 见 ``_divergent_interval``：声明链给准确值，只有
      粗层声明给 ``(0, 该级边长)``，无声明给 ``½ × 上一级边长``。
    """
    a = parse_full(a_text)
    b = parse_full(b_text)
    if a is None or b is None:
        return AddressRelation(REL_INVALID, -1, None, False, 0)
    chunk_ok = _chunk_requirement_ok(a, b) and _chunk_requirement_ok(b, a)
    if not a.world or a.world != b.world:
        return AddressRelation(REL_WORLD_MISMATCH, -1, None, chunk_ok, 0)
    declarations = get_declarations()
    deepest_a, deepest_b = _deepest_level(a), _deepest_level(b)
    if deepest_a >= 0 and deepest_a == deepest_b:
        # 两个地址正好停在同一级且被声明为同一处 → 同址（可配对、距离 0）
        left = (a.world,) + a.regions[:deepest_a + 1]
        right = (b.world,) + b.regions[:deepest_b + 1]
        if _same_joined(declarations, a.world, deepest_a, left, right):
            return AddressRelation(REL_SAME, -1, (0.0, 0.0), chunk_ok,
                                   _textual_lcp_depth(a, b))
    lcp = 1   # 维度一致即公共前缀第 1 级
    for level in range(3):
        sa, sb = a.regions[level], b.regions[level]
        if sa and sb:
            if sa == sb:
                lcp += 1
                continue
            left = (a.world,) + a.regions[:level + 1]
            right = (b.world,) + b.regions[:level + 1]
            if _same_joined(declarations, a.world, level, left, right):
                lcp += 1     # 声明为同一处：当作同一个节点继续往下比
                continue
            interval = _divergent_interval(a, b, level, declarations)
            return AddressRelation(REL_DIVERGENT, level, interval,
                                   chunk_ok, lcp)
        if sa and not sb:
            return AddressRelation(REL_INSIDE, level, (0.0, 0.0), chunk_ok, lcp)
        if not sa and sb:
            width = cell_width_m(a_text)
            if width <= 0 and b.scale:
                width = b.scale[level]
            return AddressRelation(REL_CONTAINS, level,
                                   (0.0, max(0.0, width)), chunk_ok, lcp)
    return AddressRelation(REL_SAME, -1, (0.0, 0.0), chunk_ok, lcp)


def chunk_compatible(a_text: str, b_text: str) -> bool:
    """检查双方声明的私有名约束是否互相满足。"""
    return relate(a_text, b_text).chunk_ok


def scale_compatible(a_text: str, b_text: str) -> bool:
    """兼容旧名：现为私有名约束检查（规模一致性由地址树保证）。"""
    return chunk_compatible(a_text, b_text)


def touches(a_text: str, b_text: str) -> bool:
    """两个地址在地域 id 上是否同一或互相包含（不校验约束）。"""
    return relate(a_text, b_text).same_branch()


def covers(a_text: str, b_text: str) -> bool:
    """a 的作用域是否覆盖 b（a 是 b 的同一地址或祖先）。

    与 ``touches`` 的对称包含不同：描述风格必须覆盖事件地址，而不是反过来。
    """
    rel = relate(a_text, b_text)
    return rel.chunk_ok and rel.kind in (REL_SAME, REL_CONTAINS)


def can_pair(a_text: str, b_text: str) -> bool:
    """两个地址能否配对：地域序列同址 / 互相包含，且私有名约束互相满足。"""
    return relate(a_text, b_text).pairable()


def distance_interval_m(a_text: str, b_text: str):
    """返回 ``(最短, 最长)`` 距离（米）；不可达返回 None。

    语义详见 ``relate``（本函数是其 ``interval`` 字段的薄封装）。
    """
    return relate(a_text, b_text).interval


def distance_m(a_text: str, b_text: str) -> Optional[float]:
    """返回距离区间下界（米）；不可达返回 None。

    旧调用方沿用这个值；需要定位精度时用 ``distance_interval_m``。
    """
    interval = distance_interval_m(a_text, b_text)
    return None if interval is None else interval[0]


def distance_max_m(a_text: str, b_text: str) -> Optional[float]:
    """返回距离区间上界（米）；不可达返回 None。"""
    interval = distance_interval_m(a_text, b_text)
    return None if interval is None else interval[1]


def distance_uncertain(a_text: str, b_text: str) -> bool:
    """两个地址的距离是否因定位精度而存在区间。"""
    interval = distance_interval_m(a_text, b_text)
    return bool(interval is not None and interval[0] < interval[1])


def canonical_key(text: str, base=None):
    """地址的规范化键（规模按数值归一、同址声明归到组代表）；非法/空返回 None。

    同一处被声明为 ``same`` 的两块地（如 ``A-1`` 与 ``B-2``）得到同一个键，
    档案按它归并，避免同一处到访被重复计数。只有地址正好停在同址声明所在
    级才归并：它下面的子格仍是各自的地点。
    """
    addr = parse_address(text, base)
    if addr is None:
        return None
    scale = tuple(float(x) for x in (addr.scale or (0.0, 0.0, 0.0)))
    chunk = addr.chunk if addr.has_mark and addr.chunk not in ("", "*") else ""
    regions = addr.regions
    level = _deepest_level(addr)
    if level >= 0:
        path = (addr.world,) + regions[:level + 1]
        representative = _same_rep(addr.world, level, path)
        if representative is not None and representative != path:
            regions = tuple(representative[1:]) + ("", "", "")
            regions = regions[:3]
    return (addr.world, regions, scale, chunk)


def reachable(position_text: str, landmark_full_text: str, height: float) -> bool:
    """地标是否在角色 10 倍身高可达范围内。"""
    if not landmark_full_text:
        return True
    if not position_text:
        return True
    d = distance_m(position_text, landmark_full_text)
    if d is None:
        return False
    return d < 10.0 * height


# ==================== 组合与重建 ====================

def compose(world: str, large: str = "", medium: str = "", small: str = "") -> str:
    """仅拼接地域 id 段（不带前缀）。"""
    if not world:
        return ""
    parts = [world]
    for seg in (large, medium, small):
        seg = (seg or "").strip()
        if seg:
            parts.append(seg)
    return "-".join(parts)


def _join_addr_text(addr: Addr) -> str:
    prefix = addr.prefix_text()
    ids = addr.ids_text()
    return f"{prefix}{ids}" if prefix else ids


def compose_address_ex(style_reg: str, landmark_addr: str):
    """组合风格注册地址与地标地址为完整地标地址。

    返回 ``(地址文本, 错误文本)``。空错误表示成功。组合规则：

    - 地标为空 → 继承风格注册地址；
    - 地标可写相对后缀（如 ``East-3``），也可写完整地址；
    - 维度不同、地域分支分叉、层级超过三级、私有名冲突 → 报错，不拼接；
    - 规模取更细一方；私有名取先声明的一方（风格在前）。
    """
    style_reg = (style_reg or "").strip()
    landmark_addr = (landmark_addr or "").strip()
    if not style_reg and not landmark_addr:
        return "", ""

    s = parse_full(style_reg)
    if s is None or not s.world:
        if style_reg:
            return "", "风格注册地址无法解析"
        if not landmark_addr:
            return "", ""
        l = parse_full(landmark_addr)
        if l is None:
            return "", "地标地址无法解析"
        return _join_addr_text(l), ""

    if not landmark_addr:
        return _join_addr_text(s), ""

    l = parse_address(landmark_addr, base=s)
    if l is None:
        _, err = parse_address_ex(landmark_addr, base=s)
        return "", err or "地标地址无法解析"
    if l.world != s.world:
        return "", "地标地址与风格注册地址不在同一维度"

    s_parts = [p for p in (s.world,) + s.regions if p]
    l_parts = [p for p in (l.world,) + l.regions if p]

    common = 0
    n = min(len(s_parts), len(l_parts))
    while common < n and s_parts[common] == l_parts[common]:
        common += 1
    if common < n:
        return "", "地标地址不在风格注册地址之内"

    combined = s_parts + l_parts[common:]
    if len(combined) > MAX_PARTS:
        return "", "地址层级超过三级"

    s_chunk = s.chunk if s.has_mark and s.chunk not in ("", "*") else ""
    l_chunk = l.chunk if l.has_mark and l.chunk not in ("", "*") else ""
    if s_chunk and l_chunk and s_chunk != l_chunk:
        return "", "私有名冲突"

    # 规模：更细的一方（通常为地标）有绝对规模则覆写风格的
    if l.scale_raw and len(l_parts) > len(s_parts):
        merged_scale, merged_scale_raw = l.scale, l.scale_raw
    elif s.scale_raw:
        merged_scale, merged_scale_raw = s.scale, s.scale_raw
    elif l.scale_raw:
        merged_scale, merged_scale_raw = l.scale, l.scale_raw
    else:
        merged_scale, merged_scale_raw = (0.0, 0.0, 0.0), ""

    if s.has_mark:
        merged_chunk, merged_mark = s.chunk, True
    elif l.has_mark:
        merged_chunk, merged_mark = l.chunk, True
    else:
        merged_chunk, merged_mark = "", False

    merged = Addr(
        world=combined[0],
        regions=(combined[1] if len(combined) > 1 else "",
                 combined[2] if len(combined) > 2 else "",
                 combined[3] if len(combined) > 3 else ""),
        scale=merged_scale,
        scale_raw=merged_scale_raw,
        chunk=merged_chunk,
        has_mark=merged_mark
    )
    return _join_addr_text(merged), ""


def resolve_full_address_ex(style_reg: str, landmark_addr: str):
    """``compose_address_ex`` 的显式别名。"""
    return compose_address_ex(style_reg, landmark_addr)


def resolve_full_address(style_reg: str, landmark_addr: str) -> str:
    """组合地址；失败返回空串（错误详情用 ``resolve_full_address_ex``）。"""
    return compose_address_ex(style_reg, landmark_addr)[0]


def jitter_address_cell(full_addr_text: str, cells=None, rng=None) -> str:
    """把位置抖到同一父级下的另一个**已申领**单元。

    ``cells`` 是申领表里同父级候选地址的原文（同类：维度、前两级地域、
    私有名都一致，末级编号各不相同）。结果整条采纳候选——编号、绝对规模、
    私有名都来自那条申领记录，不在申领集之外凭空造出编号：否则落点会跑到
    注册树里不存在的片区，之后的可达 / 距离判定全部建立在一个假地址上。
    没有候选（或地址不含三级地域）时原样返回。
    """
    import random as _random
    rng = rng or _random
    addr = parse_full(full_addr_text)
    if addr is None or not addr.regions[2]:
        return full_addr_text
    parent = (addr.world, addr.regions[0], addr.regions[1])
    chunk = addr.chunk if addr.has_mark and addr.chunk not in ("", "*") else ""
    pool = []
    for text in cells or ():
        other = parse_full(text)
        if other is None or not other.regions[2]:
            continue
        if (other.world, other.regions[0], other.regions[1]) != parent:
            continue
        other_chunk = (other.chunk if other.has_mark and other.chunk not in ("", "*")
                       else "")
        if other_chunk != chunk or other.regions[2] == addr.regions[2]:
            continue
        pool.append(text)
    return rng.choice(pool) if pool else full_addr_text


# ==================== 校验与展示 ====================

def validate_segment(seg: str, level: str) -> Optional[str]:
    seg = (seg or "").strip()
    if not seg:
        return None
    if not _REGION_RE.match(seg):
        return f"{LEVEL_LABELS[level]}段应为字母/数字/下划线"
    return None


def validate_address_text(text: str) -> Optional[str]:
    if not (text or "").strip():
        return None
    if parse_full(text) is not None:
        return None
    return _describe_invalid(text)


def _describe_invalid(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    if s.count("@") > 1 or s.count("!") > 1:
        return "地址中最多允许一个 @ 与一个 !"
    at = s.find("@")
    if at >= 0:
        pre = s[:at]
        if pre:
            items = [t.strip() for t in pre.split("_") if t.strip()]
            if len(items) != 3:
                return "绝对规模应为 3 个数字（如 1e5_5e3_1e2）"
            for it in items:
                if not _SCALE_ITEM_RE.match(it):
                    return f"规模值 {it} 格式不对"
        else:
            return "绝对规模不能为空"
        rest = s[at+1:]
        bang = rest.find("!")
        chunk = rest[:bang] if bang >= 0 else ""
        if chunk not in ("", "*") and not _CHUNK_RE.match(chunk):
            return "私有名只能为字母/数字/下划线"
    else:
        # 没有 @ 但包含 '-' 是不允许的（缺少规模）
        if "-" in s:
            return "包含地域段时必须提供绝对规模（...@...）"
        if not _WORLD_RE.match(s):
            return "维度段应为字母/数字/下划线"
    parts = split_address(s)
    if not parts:
        return "缺少维度"
    if not _WORLD_RE.match(parts[0]):
        return "维度段无效"
    for seg in parts[1:]:
        if not _REGION_RE.match(seg):
            return f"地域段 '{seg}' 应为字母/数字/下划线"
    return "地址格式不正确"


def _fmt_size_m(v: float) -> str:
    if v >= 1000:
        return f"{v / 1000:.4g} 千米"
    return f"{v:.3g} 米"


# ---- 地址可读性：用注册表的 description 把地域 id 还原成自然语言 ----

_desc_cache: Dict[str, object] = {"mtime": None, "map": {}}


def _collect_descriptions(node: dict, ids: Tuple[str, ...], out: dict) -> None:
    """沿注册表树递归收集 ``id 路径 -> description``。"""
    desc = str(node.get("description") or "").strip()
    if desc:
        out[ids] = desc
    regions = node.get("regions")
    if isinstance(regions, dict):
        for rid, child in regions.items():
            if isinstance(child, dict):
                _collect_descriptions(child, ids + (str(rid),), out)


def _load_region_descriptions() -> Dict[Tuple[str, ...], str]:
    """从注册地址注册表缓存读 ``(维度, 一级, 二级, 三级)前缀 -> 描述``。

    缓存缺失 / 损坏 / 旧扁平格式解析不出时返回空映射，调用方回退显示地域 id。
    按文件 mtime 做进程内缓存：提示词每次决策都会格式化地址，不能每次读盘。
    """
    path = os.path.join(data_dir(), _REGISTRY_CACHE_REL)
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return {}
    cached = _desc_cache.get("map") or {}
    if _desc_cache.get("mtime") == mtime:
        return cached
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return cached
    data = payload.get("data") if isinstance(payload, dict) else None
    result: Dict[Tuple[str, ...], str] = {}
    worlds = data.get("worlds") if isinstance(data, dict) else None
    if isinstance(worlds, dict):
        for world, node in worlds.items():
            if isinstance(node, dict):
                _collect_descriptions(node, (str(world),), result)
    else:
        # 兼容旧扁平格式：{"addresses": [{address, description}, ...]}
        raw = data.get("addresses") if isinstance(data, dict) else None
        if isinstance(raw, list):
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                desc = str(entry.get("description") or "").strip()
                addr = parse_full(str(entry.get("address") or ""))
                if desc and addr is not None:
                    result[tuple(p for p in (addr.world,) + addr.regions if p)] = desc
    _desc_cache["mtime"] = mtime
    _desc_cache["map"] = result
    return result


def _described_parts(ids, descriptions=None) -> List[str]:
    """地域 id 序列 → 描述片段列表：有描述用描述，没有就回退 id。"""
    descs = _load_region_descriptions() if descriptions is None else descriptions
    parts: List[str] = []
    path: List[str] = []
    for seg in ids:
        if not seg:
            break
        path.append(str(seg))
        parts.append(descs.get(tuple(path)) or str(seg))
    return parts


def _describe_segments(addr: Addr, descriptions=None) -> List[str]:
    return _described_parts((addr.world,) + addr.regions, descriptions)


def format_region_ids(ids, descriptions=None) -> str:
    """地域 id 序列 → 可读路径：有描述用描述，没有就回退 id。

    供只有 id 元组、拿不到完整地址串的场景使用（空间偏好的常活动
    地带、档案的当前地址显示）。与 ``format_addr`` 共用注册表
    描述源，但不带定位精度。
    """
    return " · ".join(_described_parts(ids, descriptions))


def format_addr(text: str, descriptions=None) -> str:
    """可读地址：地域路径用注册表描述（无则回退 id），附定位精度。

    各级以 `` · `` 连接，精度以 ``（定位精度：约 X范围内）`` 附在末尾。
    私有名是内部约束变量，不是地点信息，不进可读文本。
    纯维度地址无精度段；无法解析时原样返回文本。
    """
    addr = parse_full(text)
    if addr is None:
        return (text or "").strip()
    out = " · ".join(_describe_segments(addr, descriptions))
    width = cell_width_m(text)
    if width > 0:
        out += f"（定位精度：约 {_fmt_size_m(width)}范围内）"
    return out


def describe_scale(full_addr_text: str) -> str:
    w = cell_width_m(full_addr_text)
    return _fmt_size_m(w) if w > 0 else "无单元"