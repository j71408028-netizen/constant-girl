# -*- coding: utf-8 -*-
"""按两级视图可视化地址注册表：上一级作框，下一级作节点，并聚焦风格注册地址。

用法（在仓库根目录执行，python 用系统解释器）：
    python developer_tools/address_registry_preview.py --check
    python developer_tools/address_registry_preview.py --check --depth 3 --registry data/user/registry_linked_draft.json
    python developer_tools/address_registry_preview.py --registry data/user/registry_linked_draft.json --style chinese_mix
    python developer_tools/address_registry_preview.py --depth 3 --center RW-CN1-Shanghai --registry data/user/registry_linked_draft.json
    python developer_tools/address_registry_preview.py --reset-layout

一次只看两级：--depth 2（默认）= 一级地域作彩色框、二级地域作节点；
--depth 3 = 二级地域作框、三级地域作节点；--depth 1 = 一级地域作节点、无框。
维度 RW 始终不作为节点，也不画父子连线——归属由框表达，画布上只留节点级
的横向声明，避免四级同屏时连线糊成一片。侧栏单选框可随时切换层级。

--depth 2 / 3 不要求画全貌，只画「邻域」：以一个框为中心，沿该层**生效**
声明图走最多两步（adjacent 与 same 都算一步，same 零权，与距离计算同口径），
可达的框及其子节点才进画布；--depth 1 节点少，仍画全图。侧栏「邻域中心」
可切换中心框，--center 可在命令行指定（写 id 路径，如 RW-CN1-Shanghai）。

蓝线 = adjacent，绿线 = same，暗红 = 未生效声明；非焦点连线会淡化。
节点与框都可拖动，坐标按地址共享中心点：同一地址作节点、作框时读写同一份中心坐标，
框按自身宽度 / 高度反算左上角，所以切换层级后视觉中心不变，框内子对象随之重排。
坐标按规范中心保存，各视图按缩放比 1 / 3 / 9 放大，深层视图给框留足空间。
节点与框都保存到 developer_tools/_out/address_registry_preview/layout.json
（_format=4：points 为规范中心、sizes 为用户调过的框宽高），下次启动恢复；
也可直接编辑该 JSON 把节点摆到真实地理对应的位置。旧版坐标会自动迁移。

--check 不建窗，打印节点 / 声明 / 风格注册统计与同址组；默认打开 imgui 节点
编辑器窗口。只读 data/，不联网，不改注册表。前置：imgui-bundle（已在
requirements.txt）；GUI 需显示器，--check 不需要。中文标签优先用系统字体。
"""

from __future__ import annotations

import argparse
import colorsys
import json
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.address_model import (  # noqa: E402
    LINK_ADJACENT, LINK_SAME, declaration_hints, parse_declarations, path_text,
)
from services.worlds.address_registry import (  # noqa: E402
    CACHE_PATH, ids_of, parse_entries_ex,
)

ADDR_SUFFIX = ".addr.json"
_WORLD_RE = re.compile(r"^[A-Za-z0-9_]{1,48}$")
_REGION_RE = re.compile(r"^[A-Za-z0-9_]{1,16}$")
_LEVEL_LABELS = ("维度", "一级地域", "二级地域", "三级地域")
_OUT = ROOT / "developer_tools" / "_out" / "address_registry_preview"

_C_ADJ = (0.25, 0.60, 1.00, 1.0)
_C_SAME = (0.28, 0.88, 0.48, 1.0)
_C_BAD = (0.85, 0.28, 0.28, 1.0)
_C_NODE_FOCUS = (0.42, 0.34, 0.14, 1.0)
_C_NODE_CHILD = (0.28, 0.27, 0.20, 1.0)
_C_FRAME_BORDER = (0.55, 0.58, 0.62, 1.0)
_C_DIM = 0.32  # 非焦点连线淡化的 alpha
_LINK_WIDTH = 3.0  # 声明连线的绘制宽度
_NODE_SIZE = (240.0, 165.0)  # 节点实测外框尺寸，用于中心对齐
_NODE_ROW_GAP = 16.0  # 框内节点行间距
_FRAME_WIDTH = 320.0  # 框宽，留出节点宽度与左右边距
# 视图缩放比：地址越深层，作框时占的地方越大，坐标相应放大以留出容纳空间
_VIEW_SCALE = {1: 1.0, 2: 3.0, 3: 9.0}


@dataclass
class NodeView:
    """注册表树里的一个申领节点（维度只用于构建，不进画布）。"""
    path: tuple[str, ...]
    parent: tuple[str, ...] | None
    level: int                       # 0=维度，1=一级，2=二级，3=三级
    description: str
    owner: str
    claimed_at: str
    widths: tuple[float, float, float]
    links: list[dict]

    @property
    def label(self) -> str:
        return path_text(self.path)


@dataclass
class EdgeView:
    """一条横向声明；树边不进画布，归属由框表达。"""
    key: tuple
    src: tuple[str, ...]
    dst: tuple[str, ...]
    kind: str
    status: str = ""

    @property
    def level(self) -> int:
        """声明所在地域级：0=一级、1=二级、2=三级。"""
        return len(self.src) - 2


@dataclass
class StyleView:
    """一个风格的注册地址伴随文件（<风格名>.addr.json）。"""
    name: str
    kind: str
    address: str
    path: tuple[str, ...]
    claimed: bool
    descendants: int


def load_registry(path: Path) -> dict:
    """支持缓存外壳与 Gist body 两种文件形态。"""
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        return payload["data"]
    if not isinstance(payload, dict):
        raise ValueError(f"注册表顶层应为 JSON 对象：{path}")
    return payload


def build_nodes(data: dict) -> dict[tuple[str, ...], NodeView]:
    """按注册表树构建节点；规模沿路径继承，与扁平化口径一致。"""
    nodes: dict[tuple[str, ...], NodeView] = {}
    worlds = data.get("worlds") if isinstance(data, dict) else None
    if not isinstance(worlds, dict):
        return nodes

    def walk(node: dict, ids: list[str], level: int,
             inherited: list[float], parent: tuple[str, ...] | None) -> None:
        node = node if isinstance(node, dict) else {}
        widths = list(inherited)
        for offset, value in enumerate(node.get("scale") or []):
            if level + offset >= 3:
                break
            try:
                width = float(value)
            except (TypeError, ValueError):
                continue
            if width > 0:
                widths[level + offset] = width
        path = tuple(ids)
        nodes[path] = NodeView(
            path=path, parent=parent, level=level,
            description=str(node.get("description") or ""),
            owner=str(node.get("owner") or ""),
            claimed_at=str(node.get("claimed_at") or ""),
            widths=tuple(widths),
            links=node.get("links") if isinstance(node.get("links"), list) else [],
        )
        regions = node.get("regions")
        if not isinstance(regions, dict):
            return
        for rid, child in regions.items():
            rid = str(rid).strip()
            if not _REGION_RE.match(rid):
                continue
            walk(child, ids + [rid], level + 1, widths, path)

    for world, wnode in worlds.items():
        world = str(world).strip()
        if not _WORLD_RE.match(world):
            continue
        wnode = wnode if isinstance(wnode, dict) else {}
        walk(wnode, [world], 0, [0.0, 0.0, 0.0], None)
    return nodes


def build_edges(decls) -> list[EdgeView]:
    """去重后的横向声明；声明本身双向，画布只画一条。"""
    edges, seen = [], set()
    for link in decls.links:
        key = ("link",) + tuple(sorted((link.src, link.dst))) + (link.kind,)
        if key in seen:
            continue
        seen.add(key)
        edges.append(EdgeView(key, link.src, link.dst,
                              link.kind, link.status))
    return edges


def is_descendant(path: tuple[str, ...], ancestor: tuple[str, ...]) -> bool:
    return len(path) > len(ancestor) and path[:len(ancestor)] == ancestor


def is_related(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    """两条路径互为祖先 / 后代（含自身），用于聚焦时的引导高亮。"""
    return left[:len(right)] == right or right[:len(left)] == left


def scan_styles(data_dir: Path, nodes: dict) -> list[StyleView]:
    """扫描 data/ 下所有 *.addr.json，得到风格注册地址与申领状态。"""
    result = []
    if not data_dir.is_dir():
        return result
    for p in sorted(data_dir.rglob("*" + ADDR_SUFFIX)):
        name = p.name[:-len(ADDR_SUFFIX)]
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        address = str(payload.get("address") or "") if isinstance(payload, dict) else ""
        path = tuple(ids_of(address))
        result.append(StyleView(
            name=name,
            kind=p.parent.name,
            address=address,
            path=path,
            claimed=path in nodes,
            descendants=sum(is_descendant(n, path) for n in nodes) if path else 0,
        ))
    return result


def pick_style(styles: list[StyleView], name: str) -> StyleView | None:
    if not name:
        return None
    for style in styles:
        if style.name == name:
            return style
    raise SystemExit(f"找不到风格 '{name}'；可选："
                     + ", ".join(s.name for s in styles))


def visible_paths(nodes: dict, depth: int) -> list[tuple[str, ...]]:
    """当前视图的节点：路径长度 = 地域级 + 1（维度占一段）。"""
    return sorted(p for p in nodes if len(p) == depth + 1)


def frames_of(nodes: dict, depth: int) -> dict[tuple[str, ...], list[tuple[str, ...]]]:
    """当前视图的框：节点的直接父级；depth=1 时无框（维度不画）。"""
    if depth <= 1:
        return {}
    result = defaultdict(list)
    for path in visible_paths(nodes, depth):
        parent = nodes[path].parent
        if parent is not None and parent in nodes:
            result[parent].append(path)
    return dict(result)


def edges_for_depth(edges: list[EdgeView], depth: int) -> list[EdgeView]:
    """只保留两端都在当前节点级的声明。"""
    return [e for e in edges
            if len(e.src) == depth + 1 and len(e.dst) == depth + 1]


def ancestor_at_level(path: tuple[str, ...], level: int) -> tuple[str, ...] | None:
    """取路径在指定地域级的前缀（level=0 为一级地域，路径含维度段）。"""
    if len(path) <= level:
        return None
    return path[:level + 1]


def choose_center(path: tuple[str, ...] | None, depth: int,
                  nodes: dict) -> tuple[str, ...] | None:
    """把任意深度的路径换算成当前视图可用的框；退而取第一个框。"""
    frames = frames_of(nodes, depth)
    if not frames:
        return None
    if path in frames:
        return path
    if path and len(path) > depth:
        parent = ancestor_at_level(path, depth - 1)
        if parent in frames:
            return parent
    if path:
        candidate = next((f for f in sorted(frames)
                          if f[:len(path)] == path), None)
        if candidate:
            return candidate
    return sorted(frames)[0]


def reachable_frames(center: tuple[str, ...], frames: dict,
                     edges: list[EdgeView], depth: int,
                     hops: int = 2) -> set[tuple[str, ...]]:
    """从中心框出发，沿该层生效声明图走最多 hops 步可达的框。

    与距离计算同口径：只走 status=ok 的 adjacent / same，same 也占一步但
    零权；不跨层，也不借父级声明自动接通子级。
    """
    adjacent: dict[tuple[str, ...], set[tuple[str, ...]]] = defaultdict(set)
    for edge in edges_for_depth(edges, depth - 1):
        if edge.status != "ok" or edge.src not in frames or edge.dst not in frames:
            continue
        adjacent[edge.src].add(edge.dst)
        adjacent[edge.dst].add(edge.src)
    seen = {center} if center in frames else set()
    frontier = set(seen)
    for _ in range(hops):
        following = set()
        for frame in frontier:
            following.update(adjacent.get(frame, ()))
        following -= seen
        if not following:
            break
        seen.update(following)
        frontier = following
    return seen


def scope_for_depth(nodes: dict, edges: list[EdgeView], depth: int,
                    center: tuple[str, ...] | None
                    ) -> tuple[list[tuple[str, ...]],
                               dict[tuple[str, ...], list[tuple[str, ...]]],
                               list[EdgeView]]:
    """当前视图真正画出的节点 / 框 / 连线；一级画全，二级三级画两跳邻域。"""
    all_frames = frames_of(nodes, depth)
    if depth <= 1 or not all_frames:
        visible = visible_paths(nodes, depth)
        return visible, all_frames, edges_for_depth(edges, depth)
    center = choose_center(center, depth, nodes)
    keep = reachable_frames(center, all_frames, edges, depth)
    frames = {frame: all_frames[frame] for frame in sorted(keep)}
    visible = sorted(p for children in frames.values() for p in children)
    shown = set(visible)
    view_edges = [e for e in edges_for_depth(edges, depth)
                  if e.src in shown and e.dst in shown]
    return visible, frames, view_edges


def frame_color(index: int, active: bool = False) -> tuple[float, float, float, float]:
    """每个框一种柔和底色；黄金分割取色，相邻框不会撞色。"""
    if active:
        return (0.50, 0.38, 0.12, 0.92)
    hue = (index * 0.61803398875) % 1.0
    r, g, b = colorsys.hsv_to_rgb(hue, 0.38, 0.34)
    return (r, g, b, 0.85)


def frame_size(count: int) -> tuple[float, float]:
    row = _NODE_SIZE[1] + _NODE_ROW_GAP
    return (_FRAME_WIDTH, max(220.0, 100.0 + count * row))


def to_center(top_left: tuple[float, float],
              size: tuple[float, float]) -> tuple[float, float]:
    return (top_left[0] + size[0] / 2.0, top_left[1] + size[1] / 2.0)


def to_top_left(center: tuple[float, float],
                size: tuple[float, float]) -> tuple[float, float]:
    return (center[0] - size[0] / 2.0, center[1] - size[1] / 2.0)


def view_scale(depth: int) -> float:
    return _VIEW_SCALE.get(depth, 1.0)


def default_layout(nodes: dict, depth: int,
                   anchors: dict[str, tuple[float, float]] | None = None,
                   sizes: dict[str, tuple[float, float]] | None = None
                   ) -> dict[str, tuple[float, float]]:
    """初始布局：按视图缩放比反算规范中心坐标；锚点也是规范坐标。"""
    anchors = anchors or {}
    sizes = sizes or {}
    scale = view_scale(depth)
    layout: dict[str, tuple[float, float]] = {}

    def canonical(default_view: tuple[float, float]) -> tuple[float, float]:
        return (default_view[0] / scale, default_view[1] / scale)

    frames = frames_of(nodes, depth)
    if not frames:
        for i, path in enumerate(visible_paths(nodes, depth)):
            key = path_text(path)
            layout[key] = anchors.get(key, canonical(to_center(
                (40.0 + i * 260.0, 80.0), _NODE_SIZE)))
        return layout
    for i, (frame, children) in enumerate(sorted(frames.items())):
        fkey = path_text(frame)
        fsize = sizes.get(fkey, frame_size(len(children)))
        fcanon = anchors.get(fkey, canonical(to_center(
            (40.0 + i * 300.0, 40.0), fsize)))
        layout[fkey] = fcanon
        fx, fy = to_top_left((fcanon[0] * scale, fcanon[1] * scale), fsize)
        for row, child in enumerate(children):
            ckey = path_text(child)
            layout[ckey] = anchors.get(ckey, canonical(to_center(
                (fx + 24.0,
                 fy + 90.0 + row * (_NODE_SIZE[1] + _NODE_ROW_GAP)),
                _NODE_SIZE)))
    return layout


def read_saved_layout(path: Path) -> tuple[dict[str, tuple[float, float]],
                                           dict[str, tuple[float, float]]]:
    """读取规范中心坐标与用户调过的框尺寸。"""
    points: dict[str, tuple[float, float]] = {}
    sizes: dict[str, tuple[float, float]] = {}
    if not path.exists():
        return points, sizes
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return points, sizes
    if not isinstance(saved, dict):
        return points, sizes

    def coord(value) -> tuple[float, float] | None:
        if not isinstance(value, list) or len(value) < 2:
            return None
        try:
            return (float(value[0]), float(value[1]))
        except (TypeError, ValueError):
            return None

    fmt = saved.get("_format")
    if fmt == 4:
        for key, value in (saved.get("points") or {}).items():
            xy = coord(value)
            if isinstance(key, str) and xy is not None:
                points[key] = xy
        for key, value in (saved.get("sizes") or {}).items():
            xy = coord(value)
            if isinstance(key, str) and xy is not None and min(xy) > 1.0:
                sizes[key] = xy
        return points, sizes

    # 更早的格式都是视图中心 / 左上角，且未做缩放，按规范坐标原样迁移
    def as_center(xy: tuple[float, float]) -> tuple[float, float]:
        return xy if fmt == 3 else to_center(xy, _NODE_SIZE)

    if fmt in (2, 3):
        for key, value in saved.items():
            if key == "_format" or not isinstance(key, str):
                continue
            xy = coord(value)
            if xy is not None:
                points[key] = as_center(xy)
        return points, sizes

    # 旧前缀格式：同一地址在节点视图与框视图各存一份，优先取节点坐标
    frames, nodes = {}, {}
    for key, value in saved.items():
        if not isinstance(key, str) or not key.startswith(("n:", "g:")):
            continue
        xy = coord(value)
        if xy is None:
            continue
        (nodes if key.startswith("n:") else frames)[key[2:]] = as_center(xy)
    points.update(frames)
    points.update(nodes)
    return points, sizes


def load_layout(nodes: dict, path: Path, reset: bool,
                depth: int) -> tuple[dict[str, tuple[float, float]],
                                     dict[str, tuple[float, float]]]:
    """共享坐标：重置时只清当前视图的地址，其他视图保留。"""
    points, sizes = read_saved_layout(path)
    if reset:
        current = {path_text(p) for p in visible_paths(nodes, depth)}
        current.update(path_text(p) for p in frames_of(nodes, depth))
        points = {k: v for k, v in points.items() if k not in current}
        sizes = {k: v for k, v in sizes.items() if k not in current}
    return default_layout(nodes, depth, anchors=points, sizes=sizes), sizes


def check_report(args, registry_path: Path, nodes: dict, edges: list[EdgeView],
                 decls, entries: list, issues: list[str],
                 styles: list[StyleView], focus: StyleView | None) -> None:
    """离线打印核对信息，不依赖显示器。"""
    kinds = Counter(node.level for node in nodes.values())
    center_seed = (tuple(p for p in args.center.split("-") if p)
                   if args.center else (focus.path if focus else None))
    center = choose_center(center_seed, args.depth, nodes) if args.depth > 1 else None
    shown, shown_frames, active = scope_for_depth(nodes, edges, args.depth, center)
    all_frames = frames_of(nodes, args.depth)
    print(f"注册表: {registry_path}")
    print(f"节点 {len(nodes)}（" + " / ".join(
        f"{_LEVEL_LABELS[i]} {kinds[i]}" for i in range(4)) + "）")
    print(f"派生条目 {len(entries)}；声明 {len(decls.links)}"
          f"（生效 {sum(link.active for link in decls.links)}）；"
          f"解析问题 {len(issues)}，声明问题 {len(decls.issues)}")
    print(f"当前视图: 节点={_LEVEL_LABELS[args.depth]}，"
          f"框={_LEVEL_LABELS[args.depth - 1] if args.depth > 1 else '无'}，"
          f"可见节点 {len(shown)}，连线 {len(active)}")
    if center is not None:
        print(f"邻域视图: 中心={path_text(center)}（两跳声明链），"
              f"可见框 {len(shown_frames)}/{len(all_frames)}，"
              f"节点 {len(shown)}/"
              f"{len(visible_paths(nodes, args.depth))}")
    for issue in issues + decls.issues:
        print(f"  ! {issue}")

    if edges:
        print("横向声明（* = 当前视图可见）:")
        for edge in edges:
            arrow = "≡" if edge.kind == LINK_SAME else "~"
            flag = "" if edge.status == "ok" else f" [{edge.status}]"
            mark = "*" if edge in active else " "
            print(f" {mark} {path_text(edge.src)} {arrow} {path_text(edge.dst)}"
                  f"  {edge.kind}{flag}")
    if decls.groups:
        print("同址组:")
        for groups in decls.groups.values():
            clusters = defaultdict(list)
            for path, rep in groups.items():
                clusters[rep].append(path_text(path))
            for members in clusters.values():
                if len(members) > 1:
                    print("  " + " ≡ ".join(sorted(members)))

    print(f"风格注册（扫描 {args.data_dir}）:")
    if not styles:
        print("  （没有 *.addr.json）")
    for style in styles:
        state = "已申领" if style.claimed else "未申领"
        print(f"  {style.name} [{style.kind}] {style.address or '(空)'}"
              f" -> {state}，后代 {style.descendants}")
    if focus:
        print(f"聚焦风格: {focus.name} -> {focus.address or '(空)'}")
        entry = next((e for e in entries
                      if tuple(ids_of(e.get("address", ""))) == focus.path), None)
        if entry:
            print(f"  描述: {entry.get('description') or '(无)'}")
            print(f"  申领人: {entry.get('owner') or '(无)'}"
                  f" @{entry.get('claimed_at') or '(无)'}")
            print(f"  规模: {'_'.join(str(x) for x in entry.get('scale') or [])}")
        for hint in declaration_hints(focus.address, decls):
            print(f"  提示: {hint}")
    if args.verbose:
        print("全部可见节点:")
        for path in shown:
            node = nodes[path]
            print(f"  {node.label} | {_LEVEL_LABELS[node.level]} | "
                  f"{node.description or '(无描述)'}")


class Preview:
    """节点编辑器状态：框 / 节点 ID 按视图生成，坐标按地址共享。"""

    def __init__(self, nodes: dict, edges: list[EdgeView], decls,
                 entries: list, styles: list[StyleView], focus: StyleView | None,
                 registry_path: Path, depth: int, reset: bool,
                 center_seed: tuple[str, ...] | None = None):
        from imgui_bundle import imgui, imgui_node_editor as ed

        self.imgui = imgui
        self.ed = ed
        self.nodes = nodes
        self.edges = edges
        self.decls = decls
        self.styles = styles
        self.focus = focus
        self.registry_path = registry_path
        self.entries = entries
        self.layout_path = _OUT / "layout.json"
        self.depth = depth
        self.center = choose_center(center_seed, depth, nodes)
        self.reset_pending = reset
        self.first_frame = True
        self.selected_path: tuple[str, ...] | None = None
        self.status = ""
        self.dirty = False
        self.last_save = time.monotonic()
        self.rebuild_view()

    def rebuild_view(self) -> None:
        ed = self.ed
        self.all_frames = frames_of(self.nodes, self.depth)
        self.frame_index = {f: i for i, f in enumerate(sorted(self.all_frames))}
        self.center = choose_center(self.center, self.depth, self.nodes)
        self.visible, self.frames, self.view_edges = scope_for_depth(
            self.nodes, self.edges, self.depth, self.center)
        self.key_paths = {path_text(p): p
                          for p in list(self.visible) + list(self.frames)}
        self.scale = view_scale(self.depth)
        self.node_ids = {p: ed.NodeId.create() for p in self.visible}
        self.frame_ids = {p: ed.NodeId.create() for p in self.frames}
        self.pin_in = {p: ed.PinId.create() for p in self.visible}
        self.pin_out = {p: ed.PinId.create() for p in self.visible}
        self.link_ids = {e.key: ed.LinkId.create() for e in self.view_edges}
        self.layout, saved_sizes = load_layout(
            self.nodes, self.layout_path, self.reset_pending, self.depth)
        self.frame_sizes = {
            path_text(frame): saved_sizes.get(
                path_text(frame), frame_size(len(children)))
            for frame, children in self.frames.items()
        }
        self.frame_overhead = {}  # 节点外框比 group 内容多出的标题栏 / padding
        self.frame_measured = {}  # 首帧尺寸未稳定，第二帧才用来校准
        self.view_sizes = dict(self.frame_sizes)
        self.view_sizes.update({path_text(p): _NODE_SIZE
                                for p in self.visible})
        self.reset_pending = False
        self.last_pos = dict(self.layout)
        self.first_frame = True

    def set_depth(self, depth: int) -> None:
        if depth == self.depth:
            return
        self.save_layout()
        seed = self.selected_path or self.center
        self.depth = depth
        self.center = choose_center(seed, depth, self.nodes)
        self.selected_path = None
        self.rebuild_view()
        self.status = (f"节点={_LEVEL_LABELS[depth]}，框="
                       + (_LEVEL_LABELS[depth - 1] if depth > 1 else "无"))

    def focus_base(self) -> tuple[str, ...] | None:
        if self.selected_path:
            return self.selected_path
        if self.center:
            return self.center
        if self.focus and self.focus.path:
            return self.focus.path
        return None

    def set_center(self, frame: tuple[str, ...]) -> None:
        if frame == self.center:
            return
        self.save_layout()
        self.center = frame
        self.selected_path = None
        self.rebuild_view()
        self.status = f"邻域中心：{path_text(frame)}（两跳声明链）"

    def related(self, path: tuple[str, ...]) -> bool:
        base = self.focus_base()
        return bool(base) and is_related(path, base)

    def object_size(self, key: str) -> tuple[float, float]:
        return self.view_sizes.get(key, _NODE_SIZE)

    def save_layout(self) -> None:
        _OUT.mkdir(parents=True, exist_ok=True)
        points, sizes = read_saved_layout(self.layout_path)
        points.update({k: [float(x), float(y)]
                       for k, (x, y) in self.last_pos.items()})
        sizes.update({k: [float(w), float(h)]
                      for k, (w, h) in self.frame_sizes.items()})
        payload = {"_format": 4, "points": points, "sizes": sizes}
        self.layout_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        self.dirty = False
        self.last_save = time.monotonic()
        self.status = f"布局已保存：{len(points)} 个地址 / {len(sizes)} 个框"

    def reset_layout(self) -> None:
        fresh_sizes = {path_text(f): frame_size(len(c))
                       for f, c in self.frames.items()}
        fresh = default_layout(self.nodes, self.depth, sizes=fresh_sizes)
        self.last_pos.update(fresh)
        self.frame_sizes.update(fresh_sizes)
        self.view_sizes.update(fresh_sizes)
        for key, center in fresh.items():
            path = self.key_paths.get(key)
            if path is None:
                continue
            target = self.frame_ids if path in self.frames else self.node_ids
            if path in target:
                vx, vy = center[0] * self.scale, center[1] * self.scale
                x, y = to_top_left((vx, vy), self.object_size(key))
                self.ed.set_node_position(target[path], self.imgui.ImVec2(x, y))
            if path in self.frames:
                self.ed.set_group_size(target[path],
                                       self.imgui.ImVec2(*self.frame_sizes[key]))
        self.save_layout()
        self.status = "当前视图布局已重置"

    def _side_panel(self) -> None:
        imgui = self.imgui
        imgui.begin_child("side", imgui.ImVec2(340.0, 0.0), True)
        imgui.text("地址注册表预览")
        imgui.text_disabled(str(self.registry_path))
        imgui.separator()

        imgui.text("节点层级（上一级作框）")
        for depth in (1, 2, 3):
            frame = _LEVEL_LABELS[depth - 1] if depth > 1 else "无框"
            if imgui.radio_button(
                    f"节点={_LEVEL_LABELS[depth]} / 框={frame}",
                    self.depth == depth):
                self.set_depth(depth)
        imgui.text_disabled(f"可见节点 {len(self.visible)} / "
                            f"框 {len(self.frames)} / 连线 {len(self.view_edges)}")

        if self.depth > 1 and self.all_frames:
            imgui.spacing()
            imgui.text("邻域中心（两跳声明链）")
            imgui.text(path_text(self.center) if self.center else "（无）")
            imgui.text_disabled(f"框 {len(self.frames)}/{len(self.all_frames)}"
                                f"，只走生效的 adjacent / same")
            imgui.begin_child("centers", imgui.ImVec2(0.0, 128.0), True)
            for frame in sorted(self.all_frames):
                if imgui.selectable(path_text(frame), frame == self.center)[0]:
                    self.set_center(frame)
            imgui.end_child()
        else:
            imgui.text_disabled("一级视图显示全图，无邻域裁剪")

        imgui.spacing()
        if imgui.button("保存布局"):
            self.save_layout()
        imgui.same_line()
        if imgui.button("重置布局"):
            self.reset_layout()
        imgui.same_line()
        if imgui.button("适应视图"):
            self.ed.navigate_to_content(0.0)
        if self.status:
            imgui.text_colored((0.5, 0.9, 0.6, 1.0), self.status)
        imgui.text_disabled(f"布局文件：{self.layout_path}")

        imgui.separator()
        imgui.text("蓝=adjacent，绿=same，暗红=未生效")
        imgui.text("框底色区分上一级地域；点节点看详情")
        imgui.text_disabled("坐标跨层级共享中心点；视图缩放 1 / 3 / 9")
        imgui.text_disabled("拖框右下角可改宽高，会自动保存")
        imgui.separator()

        imgui.text("风格注册地址（点击聚焦）")
        for style in self.styles:
            label = f"{style.name} [{style.kind}] {style.address or '(空)'}"
            if imgui.selectable(label, self.focus is not None
                                and style.name == self.focus.name)[0]:
                self.focus = style
                if self.depth > 1:
                    self.center = choose_center(style.path, self.depth, self.nodes)
                    self.rebuild_view()
                self.selected_path = None
                self.status = (f"聚焦 {style.name}："
                               + ("已申领" if style.claimed else "未申领"))
        if not self.styles:
            imgui.text_disabled("（data/ 下没有 *.addr.json）")

        if self.focus:
            imgui.separator()
            imgui.text(f"风格详情：{self.focus.name}")
            imgui.text(f"地址：{self.focus.address or '(空)'}")
            imgui.text(f"状态：{'已申领' if self.focus.claimed else '未申领'}"
                       f" / 后代 {self.focus.descendants}")
            entry = next((e for e in self.entries
                          if tuple(ids_of(e.get("address", ""))) == self.focus.path),
                         None)
            if entry:
                imgui.text(f"描述：{entry.get('description') or '(无)'}")
                imgui.text(f"申领：{entry.get('owner') or '(无)'}"
                           f" @{entry.get('claimed_at') or '(无)'}")
                imgui.text("规模：" + "_".join(
                    str(x) for x in entry.get("scale") or []))
            for hint in declaration_hints(self.focus.address, self.decls):
                imgui.text_wrapped(hint)

        if self.selected_path:
            node = self.nodes.get(self.selected_path)
            if node:
                imgui.separator()
                imgui.text(f"选中：{node.label}")
                imgui.text(f"{_LEVEL_LABELS[node.level]} / "
                           f"{node.description or '(无描述)'}")
                imgui.text(f"申领：{node.owner or '(无)'}"
                           f" @{node.claimed_at or '(无)'}")
                imgui.text("单元边长（米）：" + ", ".join(
                    f"{w:g}" for w in node.widths))
                if node.links:
                    imgui.text("声明：")
                    for link in node.links:
                        imgui.bullet_text(
                            f"{link.get('kind', '?')} -> {link.get('to', '?')}")

        if self.decls.issues:
            imgui.separator()
            imgui.text("声明问题")
            for issue in self.decls.issues:
                imgui.text_wrapped("! " + issue)
        imgui.end_child()

    def _draw_graph(self) -> None:
        ed = self.ed
        imgui = self.imgui
        first = self.first_frame

        ed.begin("registry_graph", imgui.ImVec2(0.0, 0.0))

        # 上一级地域：group 当框，内部节点落在框的矩形里；拖框会带着节点走
        for frame, children in sorted(self.frames.items()):
            index = self.frame_index[frame]
            gid = self.frame_ids[frame]
            key = path_text(frame)
            width, height = self.frame_sizes.get(key, frame_size(len(children)))
            if first:
                ed.set_group_size(gid, imgui.ImVec2(width, height))
                pos = self.layout.get(key)
                if pos:
                    vx, vy = pos[0] * self.scale, pos[1] * self.scale
                    x, y = to_top_left((vx, vy), (width, height))
                    ed.set_node_position(gid, imgui.ImVec2(x, y))
            ed.push_style_color(ed.StyleColor.group_bg,
                                imgui.ImVec4(*frame_color(index, self.related(frame))))
            ed.push_style_color(ed.StyleColor.group_border,
                                imgui.ImVec4(*_C_FRAME_BORDER))
            ed.begin_node(gid)
            imgui.text(key)
            node = self.nodes.get(frame)
            if node and node.description:
                imgui.text_disabled(node.description[:28])
            ed.group(imgui.ImVec2(width, height))
            ed.end_node()
            ed.pop_style_color(2)
            current = ed.get_node_size(gid)
            # 节点外框尺寸含标题栏 / padding，且首帧未稳定；第二帧校准后再判断拖拽
            if current.x > 1.0 and current.y > 1.0:
                seen = self.frame_measured.get(key, 0)
                self.frame_measured[key] = seen + 1
                if seen == 1:
                    self.frame_overhead[key] = (current.x - width,
                                               current.y - height)
                elif seen >= 2:
                    ox, oy = self.frame_overhead.get(key, (0.0, 0.0))
                    actual = (float(current.x - ox), float(current.y - oy))
                    if abs(actual[0] - width) > 0.5 or abs(actual[1] - height) > 0.5:
                        self.frame_sizes[key] = actual
                        self.view_sizes[key] = actual
                        self.dirty = True

        # 下一级地域：只画当前节点级的节点
        for path in self.visible:
            node = self.nodes[path]
            nid = self.node_ids[path]
            pos = self.layout.get(node.label)
            if first and pos:
                vx, vy = pos[0] * self.scale, pos[1] * self.scale
                x, y = to_top_left((vx, vy), _NODE_SIZE)
                ed.set_node_position(nid, imgui.ImVec2(x, y))
            pushed = self.related(path)
            if pushed:
                color = (_C_NODE_FOCUS if self.focus_base() == path
                         else _C_NODE_CHILD)
                ed.push_style_color(ed.StyleColor.node_bg, imgui.ImVec4(*color))
            ed.begin_node(nid)
            imgui.text(node.label)
            if node.description:
                imgui.text_disabled(node.description[:28])
            imgui.text_disabled(_LEVEL_LABELS[node.level]
                                + (f" / {node.owner}" if node.owner else ""))
            ed.begin_pin(self.pin_in[path], ed.PinKind.input)
            imgui.text("i")
            ed.end_pin()
            imgui.same_line()
            ed.begin_pin(self.pin_out[path], ed.PinKind.output)
            imgui.text("o")
            ed.end_pin()
            ed.end_node()
            if pushed:
                ed.pop_style_color()

        # 只画节点级声明：跨级父子关系不画线，由框表达
        for edge in self.view_edges:
            if edge.kind == LINK_SAME:
                color = _C_SAME
            elif edge.kind == LINK_ADJACENT:
                color = _C_ADJ
            else:
                color = _C_BAD
            if edge.status != "ok":
                color = _C_BAD
            rgba = list(color)
            if self.focus_base() and not (self.related(edge.src)
                                          and self.related(edge.dst)):
                rgba[3] = _C_DIM
            ed.link(self.link_ids[edge.key], self.pin_out[edge.src],
                    self.pin_in[edge.dst], imgui.ImVec4(*rgba), _LINK_WIDTH)

        # 注册表只读：忽略画布上的新建 / 删除请求
        if ed.begin_create():
            ed.end_create()
        if ed.begin_delete():
            ed.end_delete()
        ed.end()

        selected = ed.get_selected_nodes()
        if selected:
            for path, nid in self.node_ids.items():
                if any(nid == item for item in selected):
                    self.selected_path = path
                    break
            else:
                for frame, gid in self.frame_ids.items():
                    if any(gid == item for item in selected):
                        self.selected_path = frame
                        break

        for path, nid in self.node_ids.items():
            self._track_position(self.nodes[path].label, nid)
        for frame, gid in self.frame_ids.items():
            self._track_position(path_text(frame), gid)
        if self.dirty and time.monotonic() - self.last_save > 2.0:
            self.save_layout()
        if first:
            ed.navigate_to_content(0.0)
            self.dirty = True   # 首次启动也落一份布局，便于直接改 JSON 对齐坐标
        self.first_frame = False

    def _track_position(self, key: str, node_id) -> None:
        raw = self.ed.get_node_position(node_id)
        center_view = to_center((float(raw.x), float(raw.y)),
                                self.object_size(key))
        center = (center_view[0] / self.scale, center_view[1] / self.scale)
        old = self.last_pos.get(key)
        if old is None or abs(center[0] - old[0]) > 0.5 \
                or abs(center[1] - old[1]) > 0.5:
            self.last_pos[key] = center
            self.dirty = True

    def on_frame(self) -> None:
        self._side_panel()
        self.imgui.same_line()
        self._draw_graph()


def run_gui(preview: Preview) -> None:
    from imgui_bundle import hello_imgui, immapp, imgui_node_editor as ed

    _OUT.mkdir(parents=True, exist_ok=True)

    def load_font() -> None:
        for name in ("msyh.ttc", "simhei.ttf", "msyh.ttf"):
            candidate = Path("C:/Windows/Fonts") / name
            if candidate.exists():
                try:
                    hello_imgui.load_font(str(candidate), 18.0)
                    return
                except Exception:
                    continue

    config = ed.Config()
    config.settings_file = ""  # 框尺寸 / 节点状态全由 layout.json 管，避免两套状态打架
    params = hello_imgui.RunnerParams()
    params.app_window_params.window_title = "地址注册表预览"
    params.app_window_params.window_geometry.size = (1440, 900)
    params.ini_disable = True   # 窗口设置不落盘到仓库；节点状态由 editor.ini 管
    params.callbacks.load_additional_fonts = load_font
    params.callbacks.show_gui = preview.on_frame
    immapp.run(params, immapp.AddOnsParams(with_node_editor_config=config))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="按两级视图可视化地址注册表与风格注册情况")
    parser.add_argument("--registry", help="注册表路径（缓存外壳或 Gist body）；"
                                           "默认 data/user/address_registry.json")
    parser.add_argument("--data-dir", default=str(ROOT / "data"),
                        help="扫描 *.addr.json 的目录（默认 data/）")
    parser.add_argument("--style", help="聚焦某个风格的注册地址")
    parser.add_argument("--center", help="二 / 三级视图的邻域中心框（id 路径，"
                                         "如 RW-CN1-Shanghai）；默认取 --style 的祖先框")
    parser.add_argument("--depth", type=int, choices=(1, 2, 3), default=2,
                        help="节点所在地域级：1=一级 / 2=二级（默认）/ 3=三级；"
                             "上一级作框，维度不画")
    parser.add_argument("--check", action="store_true",
                        help="只打印统计，不开窗口")
    parser.add_argument("--verbose", action="store_true",
                        help="--check 时列出全部可见节点")
    parser.add_argument("--reset-layout", action="store_true",
                        help="忽略当前视图已保存的坐标，重算默认布局")
    args = parser.parse_args()

    registry_path = (Path(args.registry).resolve() if args.registry
                     else Path(CACHE_PATH))
    data = load_registry(registry_path)
    nodes = build_nodes(data)
    entries, issues = parse_entries_ex(data)
    decls = parse_declarations(data)
    edges = build_edges(decls)
    styles = scan_styles(Path(args.data_dir).resolve(), nodes)
    focus = pick_style(styles, args.style) if args.style else None
    center_seed = (tuple(p for p in args.center.split("-") if p)
                   if args.center else (focus.path if focus else None))
    if args.center and not center_seed:
        raise SystemExit(f"--center 不是有效的 id 路径：{args.center}")

    if args.check:
        check_report(args, registry_path, nodes, edges, decls,
                     entries, issues, styles, focus)
        return

    preview = Preview(nodes, edges, decls, entries, styles, focus,
                      registry_path, args.depth, args.reset_layout, center_seed)
    run_gui(preview)


if __name__ == "__main__":
    main()
