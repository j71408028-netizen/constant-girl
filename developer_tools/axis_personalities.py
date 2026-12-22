# -*- coding: utf-8 -*-
"""三轴默认性格影子表（2.x，供 evolution_dump.py 后续接入）。

本表由 ``StateService.axis_params_from_personality`` 对旧性格表机械迁移而来
（见 .workbuddy/next-version/axis/axis-model-design.md §7），再经人工微调。
它不进 ``data/``，不改 ``Personality`` 的字段，也不影响现行两轴路径；
只作为三轴模型影子验证的性格数据源。

字段（设计稿 §4.1）：
- baseline=(接触, 示人, 俯视)：每轴 [0.5,4.5] 或 None（作者未定，闲置不回落）。
  机械迁移取 接触=示人=旧 init_intrusion、俯视=旧 init_destruction；旧值 0 → None。
- r_in：入射反馈增益（原 sensitivity）。
- r_out：出射反馈增益（原 -gravity，符号已翻转）。
- sigma：特质锚定（原个性强度 / skip_base_prob），属浅层日常性格，
  决定归性回落速率与既有服务读取；不进入 ``AxisParams``。
- gamma：行动点第三驱动强度（新增，机械迁移固定 0；标定后可开）。
- explore_depth：探索深度（带符号）。正值=探索中趋向高坐标（越探越深入），
  负值=趋向低坐标（越探越抽离），0=无方向偏好。载体是 RHC 螺旋场的轴向
  分量 alpha_a（沿三轴对角轴），按角色写入 RhcParams.alpha_a 常驻生效。
  这是影子实验赋值，非游戏字段，取值参考角色语义（扩张/抽离倾向）。

微调提示：gamma / baseline / explore_depth 是待标定项；r_in / r_out 的
符号口径已改，不要直接照抄旧敏感/重力手感。改完直接运行本文件可打印当前表。

``to_axis_params(row)`` 把一行转成 ``core.axis_model.AxisParams``（sigma 归
浅层日常性格，不入内核），供模拟循环使用。

逐行读写接口：``get_row(name)`` 读一行副本；``save_row(name, **changes)`` 只改写
该行在源码里的 ``dict(...)`` 片段（其余文本原样保留，写前校验、写后重解析），
预留给后续逐行编辑/面板，不接命令行。
"""

import ast
import json
import math
import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):  # pragma: no cover - 老解释器 / 特殊管道
    pass

from core import axis_model as am  # noqa: E402


AXIS_PRESETS = {
    # ---------- 默认性格表（data/packs/materials/default/personalities.csv）----------
    "温柔": dict(baseline=(1.0, 1.0, 0.6), r_in=-0.2, r_out=-0.5, sigma=3.0,
                 gamma=0.0, explore_depth=0.0, note="友善而控制距离，偶尔开小玩笑"),
    "圣洁": dict(baseline=(0.6, 1.0, 0.6), r_in=0.0, r_out=-0.3, sigma=2.0,
                 gamma=0.0, explore_depth=-0.20, note="悲悯与敬畏，文明缝隙中立足"),
    "适应": dict(baseline=(None, 1.0, 1.0), r_in=1.0, r_out=0.0, sigma=2.0,
                 gamma=0.0, explore_depth=0.0, note="随波逐流，接受万物皆可踩踏"),
    "疏离": dict(baseline=(1.4, 1.3, 2.0), r_in=0.0, r_out=0.0, sigma=2.0,
                 gamma=0.0, explore_depth=-0.15, note="尺度断层，精准无视一切"),
    "迷糊": dict(baseline=(2.5, 2.0, 1.5), r_in=1.0, r_out=-0.5, sigma=2.0,
                 gamma=0.0, explore_depth=0.0, note="迟钝巨响，无意识碾压"),
    "纯真": dict(baseline=(3.0, 2.5, 1.5), r_in=0.5, r_out=-1.5, sigma=3.0,
                 gamma=0.0, explore_depth=0.0, note="孩子气、黏糊、缺乏善恶观"),
    "冷漠": dict(baseline=(2.0, 1.6, 2.2), r_in=0.0, r_out=0.0, sigma=3.0,
                 gamma=0.0, explore_depth=0.0, note="众生平等的毁灭，行走的天灾"),
    "自信": dict(baseline=(2.0, 2.0, 2.0), r_in=0.5, r_out=-0.5, sigma=3.0,
                 gamma=0.0, explore_depth=0.0, note="开朗融入背景，对破坏无感"),
    "不解": dict(baseline=(2.5, 2.5, 2.5), r_in=0.0, r_out=0.5, sigma=3.0,
                 gamma=0.0, explore_depth=0.0, note="理智与混乱之间的徘徊者"),
    "好奇": dict(baseline=(2.5, 2.0, 2.5), r_in=1.5, r_out=-1.0, sigma=2.0,
                 gamma=0.0, explore_depth=0.25, note="膨胀的探索欲，寻找新鲜感"),
    "狂妄": dict(baseline=(3.0, 2.0, 3.5), r_in=1, r_out=-0.5, sigma=3.0,
                 gamma=0.0, explore_depth=0.25, note="以伟岸嘲笑秩序，视众生草芥"),
    "支配": dict(baseline=(3.0, 3.0, 3.0), r_in=0.5, r_out=-1.0, sigma=3.0,
                 gamma=0.0, explore_depth=0.35, note="侵略意志与掌控感，刻意凌驾"),
    "沉溺": dict(baseline=(3.5, 3.5, 2.0), r_in=-1.5, r_out=0.5, sigma=4.0,
                 gamma=0.0, explore_depth=0.20, note="扭曲怜爱与窒息索求，毁灭性包覆"),
    "悲观": dict(baseline=(3.5, 1.5, 1.5), r_in=-1.0, r_out=1.0, sigma=3.0,
                 gamma=0.0, explore_depth=-0.20, note="不敢直视受害者却无法停止毁灭"),
    "游戏": dict(baseline=(3.5, None, 2.5), r_in=0.0, r_out=-1.0, sigma=2.0,
                 gamma=0.0, explore_depth=0.0, note="无目的恶意，随心所欲的破坏"),
}


def table_names():
    """默认性格表的名字（顺序沿用表定义）。"""
    return list(AXIS_PRESETS)


_ROW_FIELDS = ("baseline", "r_in", "r_out", "sigma", "gamma",
               "explore_depth", "note")
_TABLE_PATH = Path(__file__).resolve()


def get_row(name: str):
    """逐行读取：返回影子表一行的副本；不存在时返回 None。"""
    row = AXIS_PRESETS.get(name)
    return dict(row) if isinstance(row, dict) else None


def _row_values(row: dict) -> dict:
    return {
        "baseline": tuple(row["baseline"]),
        "r_in": row["r_in"],
        "r_out": row["r_out"],
        "sigma": row["sigma"],
        "gamma": row.get("gamma", 0.0),
        "explore_depth": row.get("explore_depth", 0.0),
        "note": row.get("note", "") or "",
    }


def _is_real_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _validate_row(name: str, row: dict) -> None:
    base = row["baseline"]
    if not isinstance(base, (tuple, list)) or len(base) != am.AXIS_COUNT:
        raise ValueError(f"{name}: baseline 须为 {am.AXIS_COUNT} 元组")
    for value in base:
        if value is not None and not _is_real_number(value):
            raise ValueError(f"{name}: baseline 只接受数值或 None，得到 {value!r}")
    for field in ("r_in", "r_out", "sigma", "gamma", "explore_depth"):
        if not _is_real_number(row[field]):
            raise ValueError(f"{name}: {field} 须为有限数值，得到 {row[field]!r}")
    if not isinstance(row["note"], str):
        raise ValueError(f"{name}: note 须为字符串，得到 {row['note']!r}")


def _number_text(value) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return repr(float(value))


def _entry_value_text(row: dict, indent: str, newline: str) -> str:
    base = ", ".join("None" if value is None else _number_text(value)
                     for value in row["baseline"])
    first = (f"dict(baseline=({base}), r_in={_number_text(row['r_in'])}, "
             f"r_out={_number_text(row['r_out'])}, "
             f"sigma={_number_text(row['sigma'])},")
    second = (f"gamma={_number_text(row['gamma'])}, "
              f"explore_depth={_number_text(row['explore_depth'])}, "
              f"note={json.dumps(row['note'], ensure_ascii=False)})")
    return first + newline + indent + second


def _presets_dict_node(tree):
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name)
                        and target.id == "AXIS_PRESETS"
                        for target in node.targets)
                and isinstance(node.value, ast.Dict)):
            return node.value
    raise RuntimeError("axis_personalities.py 中未找到 AXIS_PRESETS 字典")


def _char_col(line: str, byte_col: int) -> int:
    return len(line.encode("utf-8")[:byte_col].decode("utf-8"))


def _source_index(lines: list, offsets: list, lineno: int, byte_col: int) -> int:
    return offsets[lineno - 1] + _char_col(lines[lineno - 1], byte_col)


def _parse_rows(source: str) -> tuple:
    """解析源码中的 AXIS_PRESETS 字面量为 ({name: row}, dict AST 节点)。"""
    tree = ast.parse(source)
    dict_node = _presets_dict_node(tree)
    rows = {}
    for key_node, value_node in zip(dict_node.keys, dict_node.values):
        if not isinstance(key_node, ast.Constant):
            raise RuntimeError("AXIS_PRESETS 含非字面量键，拒绝改写")
        rows[key_node.value] = eval(
            compile(ast.Expression(value_node), "<row>", "eval"),
            {"dict": dict})
    return rows, dict_node


def save_row(name: str, *, create: bool = False, path=None, **changes) -> dict:
    """逐行写回影子表（预留编辑入口）：只改这一行的源码片段。

    未给 ``path`` 时写本模块并同步更新内存里的 ``AXIS_PRESETS``；只允许
    ``_ROW_FIELDS`` 中的字段。写前校验字段类型，写后重新解析校验所有行，
    校验不通过则不动文件。行不存在时需显式 ``create=True``。
    """
    unknown = [key for key in changes if key not in _ROW_FIELDS]
    if unknown:
        raise ValueError("未知字段：" + "、".join(unknown))
    target_path = Path(path) if path is not None else _TABLE_PATH
    raw = target_path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    rows, dict_node = _parse_rows(raw)
    if name in rows:
        if create:
            raise ValueError(f"影子表中已有角色：{name}")
        base_row = _row_values(rows[name])
    else:
        if not create:
            raise KeyError(f"影子表中没有角色：{name}")
        base_row = {"baseline": None, "r_in": 0.0, "r_out": 0.0, "sigma": 3.0,
                    "gamma": 0.0, "explore_depth": 0.0, "note": ""}
    merged = dict(base_row)
    merged.update(changes)
    new_row = _row_values(merged)
    _validate_row(name, new_row)

    source = raw
    lines = source.splitlines(keepends=True)
    offsets, pos = [], 0
    for line in lines:
        offsets.append(pos)
        pos += len(line)

    value_node = None
    for key_node, node in zip(dict_node.keys, dict_node.values):
        if isinstance(key_node, ast.Constant) and key_node.value == name:
            value_node = node
            break
    if value_node is not None:
        start = _source_index(lines, offsets, value_node.lineno,
                              value_node.col_offset)
        end = _source_index(lines, offsets, value_node.end_lineno,
                            value_node.end_col_offset)
        value_col = _char_col(lines[value_node.lineno - 1],
                              value_node.col_offset)
        indent = " " * (value_col + 7)
        text = _entry_value_text(new_row, indent, newline)
        updated = source[:start] + text + source[end:]
    else:
        brace = _source_index(lines, offsets, dict_node.end_lineno,
                              dict_node.end_col_offset) - 1
        line_start = source.rfind("\n", 0, brace) + 1
        key_text = json.dumps(name, ensure_ascii=False)
        value_col = 4 + len(key_text) + 2
        indent = " " * (value_col + 7)
        value_text = _entry_value_text(new_row, indent, newline)
        entry = f"    {key_text}: {value_text},{newline}"
        updated = source[:line_start] + entry + source[line_start:]

    try:
        updated_rows, _ = _parse_rows(updated)
    except (SyntaxError, RuntimeError, ValueError) as exc:
        raise RuntimeError(f"写回校验失败（语法或结构异常）：{exc}") from exc
    expected = dict(rows)
    expected[name] = new_row
    if updated_rows != expected:
        raise RuntimeError("写回校验失败：解析结果与预期不一致")
    target_path.write_bytes(updated.encode("utf-8"))
    if target_path.resolve() == _TABLE_PATH:
        AXIS_PRESETS[name] = new_row
    return dict(new_row)


def to_axis_params(row: dict, rhc=None) -> am.AxisParams:
    """把表里的一行转成 core.axis_model.AxisParams。

    传入 ``rhc`` 时把角色的 ``explore_depth`` 写入其 ``alpha_a``（探索深度
    的载体）；不传则保持 RHC 默认关闭。
    """
    if rhc is not None:
        rhc = replace(rhc, alpha_a=float(row.get("explore_depth", 0.0)))
    return am.AxisParams(
        baseline=tuple(row["baseline"]),
        inbound_feedback_gain=float(row["r_in"]),
        outbound_feedback_gain=float(row["r_out"]),
        action_point_strength=float(row["gamma"]),
        rhc=rhc if rhc is not None else am.RhcParams(),
    )


def format_row(key: str, row: dict) -> str:
    base = tuple("未定" if v is None else f"{v:g}" for v in row["baseline"])
    depth = float(row.get("explore_depth", 0.0))
    return (f"{key:<20} 基线=({base[0]:>4},{base[1]:>4},{base[2]:>4})  "
            f"r_in={row['r_in']:>4}  r_out={row['r_out']:>4}  "
            f"sigma={row['sigma']:>3}  gamma={row['gamma']:g}  "
            f"探索深度={depth:+.2f}")


if __name__ == "__main__":
    print("默认性格表：")
    for name in table_names():
        print("  " + format_row(name, AXIS_PRESETS[name]))
