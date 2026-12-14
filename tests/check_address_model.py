# -*- coding: utf-8 -*-
"""地址模型自检：解析、相对地址、严格组合、距离区间与覆盖关系。

用法：``python tests/check_address_model.py``
只覆盖纯逻辑，不建窗口、不联网。
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_report_path = os.path.join(tempfile.mkdtemp(prefix="address_model_"), "report.txt")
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


from core.address_model import (  # noqa: E402
    REL_CONTAINS, REL_DIVERGENT, REL_INSIDE, REL_INVALID, REL_SAME,
    REL_WORLD_MISMATCH, canonical_key, compose_address_ex, covers,
    distance_interval_m, distance_m, distance_uncertain, format_addr,
    parse_address, parse_address_ex, parse_full, relate,
    resolve_full_address, resolve_full_address_ex, set_adjacency_declarations,
)

# 横向声明默认清空：断言与本机注册表缓存解耦
set_adjacency_declarations({})

# ---------------- 1. 解析 ----------------
_ABS = "1e4_1e3_1e2@RW-CN1-East-3"
_addr = parse_full(_ABS)
check("完整地址可解析",
      _addr is not None and _addr.world == "RW"
      and _addr.regions == ("CN1", "East", "3"))
check("parse_full 不接受相对地址", parse_full("East-3") is None)

_rel = parse_address("East-3", "1e4_1e3_1e2@RW-CN1")
check("相对地址在 base 下追加剩余级",
      _rel is not None and _rel.regions == ("CN1", "East", "3")
      and _rel.relative is True)
check("单段相对地址在 base 下作为一级地域",
      parse_address("East", "1e4_1e3_1e2@RW-CN1").regions == ("CN1", "East", ""))
check("相对地址无 base 时拒绝", parse_address("East-3") is None)
check("相对地址无 base 时有明确诊断",
      "基准" in parse_address_ex("East-3")[1])
check("纯维度 base 无规模时相对地址拒绝",
      parse_address("East-3", "RW") is None
      and "规模" in parse_address_ex("East-3", "RW")[1])

check("漏写 @ 的完整地域段不被误当相对后缀",
      parse_address("RW-CN1", "1e4_1e3_1e2@RW") is None)
check("纯维度可解析",
      parse_full("RW") is not None and parse_full("RW").world == "RW")

# ---------------- 2. 严格组合 ----------------
_ok, _err = resolve_full_address_ex("1e4_1e3_1e2@RW-CN1", "East-3")
_ok_addr = parse_full(_ok)
check("相对后缀组合成功",
      not _err and _ok_addr is not None
      and _ok_addr.regions == ("CN1", "East", "3"))

_ok2, _err2 = resolve_full_address_ex(
    "1e4_1e3_1e2@RW-CN1", "1e4_1e3_1e2@RW-CN1-East-3")
check("完整地址同前缀组合成功", not _err2 and parse_full(_ok2) is not None)

check("风格地址为空时继承地标完整地址",
      parse_full(resolve_full_address("", _ABS)) is not None)
check("风格注册地址写坏时报错",
      resolve_full_address_ex("坏风格", _ABS)[0] == "")
check("纯维度风格不能组合相对后缀",
      resolve_full_address_ex("RW", "East-3")[0] == "")
check("风格地址为空时相对地址不可用",
      resolve_full_address("", "East-3") == "")
check("地标地址为空时继承风格地址",
      parse_full(resolve_full_address("1e4_1e3_1e2@RW-CN1", "")) is not None)

_cross = resolve_full_address_ex("1e4_1e3_1e2@RW-CN1",
                                 "1e4_1e3_1e2@TH-X")
check("跨维度组合报错", _cross[0] == "" and "维度" in _cross[1])
check("跨维度不再产出 RW-TH-X", "TH-X" not in _cross[0])

_diverge = resolve_full_address_ex("1e4_1e3_1e2@RW-CN1",
                                   "1e4_1e3_1e2@RW-CN2")
check("分支分叉组合报错", _diverge[0] == "" and "之内" in _diverge[1])

_deep = resolve_full_address_ex("1e4_1e3_1e2@RW-CN1", "East-3-4")
check("相对后缀导致层级过深时报错",
      _deep[0] == "" and "三级" in _deep[1])

_chunk = resolve_full_address_ex("1e4_1e3_1e2@A!RW-CN1",
                                 "1e4_1e3_1e2@B!RW-CN1-East")
check("私有名冲突报错", _chunk[0] == "" and "私有名" in _chunk[1])

_chunk_ok, _chunk_err = resolve_full_address_ex("1e4_1e3_1e2@A!RW-CN1", "East-1")
_chunk_addr = parse_full(_chunk_ok)
check("私有名按风格优先继承",
      not _chunk_err and _chunk_addr is not None and _chunk_addr.chunk == "A")

_scale_ok, _ = resolve_full_address_ex(
    "1e4_1e3_1e2@RW-CN1", "2e4_2e3_2e2@RW-CN1-East")
_scale_addr = parse_full(_scale_ok) if _scale_ok else None
check("更细一方的绝对规模胜出",
      _scale_addr is not None and _scale_addr.scale[0] == 20000.0)

# ---------------- 3. 距离区间 ----------------
check("同址距离为 0",
      distance_interval_m("1e4_1e3_1e2@RW-A-B-1",
                          "1e4_1e3_1e2@RW-A-B-1") == (0.0, 0.0))
_interval = distance_interval_m("1e5_1e3_1e2@RW-A",
                                "1e5_1e3_1e2@RW-A-B")
check("位置比目标粗时距离有上界",
      _interval is not None and _interval[0] == 0.0 and _interval[1] == 1e5)
check("纯维度位置用目标分歧级边长兜底",
      distance_interval_m("RW", "1e5_1e3_1e2@RW-A-B-C") == (0.0, 1e5))
check("位置比目标细时目标区域按 0 计",
      distance_interval_m("1e5_1e3_1e2@RW-A-B",
                          "1e5_1e3_1e2@RW-A") == (0.0, 0.0))
check("同父兄弟未声明时按上一级边长的一半估远",
      distance_interval_m("1e4_1e3_1e2@RW-A-B-1",
                          "1e4_1e3_1e2@RW-A-B-2") == (500.0, 500.0))
check("跨维度距离未知",
      distance_interval_m("1e4_1e3_1e2@RW-A",
                          "1e4_1e3_1e2@TH-A") is None)
check("distance_m 保持区间下界",
      distance_m("1e5_1e3_1e2@RW-A", "1e5_1e3_1e2@RW-A-B") == 0.0)
check("distance_uncertain 识别粗定位",
      distance_uncertain("1e5_1e3_1e2@RW-A", "1e5_1e3_1e2@RW-A-B")
      and not distance_uncertain("1e5_1e3_1e2@RW-A-B",
                                 "1e5_1e3_1e2@RW-A"))

# ---------------- 4. 覆盖关系与规范键 ----------------
check("粗作用域覆盖细地址",
      covers("1e4_1e3_1e2@RW", "1e4_1e3_1e2@RW-A-B"))
check("细作用域不覆盖粗地址",
      not covers("1e4_1e3_1e2@RW-A-B", "1e4_1e3_1e2@RW-A"))
check("同址覆盖", covers("1e4_1e3_1e2@RW-A", "1e4_1e3_1e2@RW-A"))
check("跨维度不覆盖",
      not covers("1e4_1e3_1e2@RW-A", "1e4_1e3_1e2@TH-A"))
check("规范键归一化规模写法",
      canonical_key("1e4_1e3_1e2@RW-A")
      == canonical_key("10000_1000_100@RW-A"))
check("相对地址规范键等价于完整地址",
      canonical_key("A-B", "1e4_1e3_1e2@RW")
      == canonical_key("1e4_1e3_1e2@RW-A-B"))
check("非法地址规范键为空", canonical_key("坏地址") is None)

# ---------------- 5. 关系代数（配对/距离的统一入口） ----------------
_rel = relate("1e4_1e3_1e2@RW-A", "1e4_1e3_1e2@RW-A-B-1")
check("relate 查询方更粗为 contains 且带区间上界",
      _rel.kind == REL_CONTAINS and _rel.interval == (0.0, 1e4)
      and _rel.lcp_depth == 2 and _rel.chunk_ok)
_rel_in = relate("1e4_1e3_1e2@RW-A-B", "1e4_1e3_1e2@RW-A")
check("relate 查询方更细为 inside 且目标区域按 0 计",
      _rel_in.kind == REL_INSIDE and _rel_in.interval == (0.0, 0.0))
check("relate 同址为 same",
      relate("1e4_1e3_1e2@RW-A-B", "1e4_1e3_1e2@RW-A-B").kind == REL_SAME)
_rel_div = relate("1e4_1e3_1e2@RW-A-B-1", "1e4_1e3_1e2@RW-A-B-2")
check("relate 分歧级给出层级与未声明估计",
      _rel_div.kind == REL_DIVERGENT and _rel_div.diverge_level == 2
      and _rel_div.interval == (500.0, 500.0) and _rel_div.lcp_depth == 3)
check("relate 私有名冲突 chunk_ok 为 False",
      not relate("1e4_1e3_1e2@A!RW-A", "1e4_1e3_1e2@B!RW-A").chunk_ok)
check("relate 带私有名对未声明方不兼容",
      not relate("1e4_1e3_1e2@A!RW-A", "1e4_1e3_1e2@RW-A").chunk_ok)
check("relate 相同私有名兼容",
      relate("1e4_1e3_1e2@A!RW-A", "1e4_1e3_1e2@A!RW-A-B").chunk_ok)
check("relate 跨维度 world_mismatch 且不可达",
      relate("1e4_1e3_1e2@RW-A", "1e4_1e3_1e2@TH-A").kind == REL_WORLD_MISMATCH
      and relate("1e4_1e3_1e2@RW-A", "1e4_1e3_1e2@TH-A").interval is None)
check("relate 坏地址 invalid",
      relate("坏地址", "RW").kind == REL_INVALID)

# ---------------- 6. 地址可读描述 ----------------
from core.address_model import format_region_ids  # noqa: E402

_no_desc = {}   # 注入空描述表，令断言与本机注册表缓存解耦
_addr_text = format_addr("1e4_1e3_1e2@RW-CN1", _no_desc)
check("可读地址无构造标签、保留定位精度",
      "一级地域" not in _addr_text and "维度" not in _addr_text
      and "RW" in _addr_text and "CN1" in _addr_text and "定位精度" in _addr_text
      and " · " in _addr_text)
_addr_full = format_addr("1e4_1e3_1e2@RW-CN1-East-3", _no_desc)
check("三级地址逐级列出、无级别标签",
      all(s in _addr_full for s in ("RW", "CN1", "East", "3"))
      and "一级地域" not in _addr_full and "二级地域" not in _addr_full)

_desc = {("RW",): "一般现实世界", ("RW", "CN1"): "中国腹地"}
_addr_desc = format_addr("1e4_1e3_1e2@RW-CN1", _desc)
check("有描述时用描述替代地域 id、无构造标签",
      "一般现实世界" in _addr_desc and "中国腹地" in _addr_desc
      and "CN1" not in _addr_desc and "地域规模" not in _addr_desc)

_pure_world = format_addr("RW", _no_desc)
check("纯维度地址无精度段",
      "RW" in _pure_world and "定位精度" not in _pure_world)
check("坏地址回退原文", format_addr("坏地址") == "坏地址")
check("可读地址不带私有名",
      "私有名" not in format_addr("1e3_5e2_1e2@pd!RW-CN1", _desc))

_ids_desc = {("RW",): "一般现实世界", ("RW", "CN1"): "中国腹地"}
_path_desc = format_region_ids(("RW", "CN1", "Shanghai"), _ids_desc)
check("地域 id 路径逐级用描述、无描述回退 id",
      _path_desc == "一般现实世界 · 中国腹地 · Shanghai", _path_desc)
check("地域 id 路径无描述时保留 id",
      format_region_ids(("RW", "CN1"), _no_desc) == "RW · CN1")

# ---------------- 7. 位置抖动只在申领集内 ----------------
from core.address_model import jitter_address_cell  # noqa: E402

_pos = "2e6_7e4_1e3@RW-CN1-Shanghai-pd"
# 同父级：pd 1 km / qp 5 km，规模各自来自申领记录；另有一条跨父级、一条纯维度
_claimed = [
    "2e6_7e4_1e3@RW-CN1-Shanghai-pd",
    "2e6_7e4_5e3@RW-CN1-Shanghai-qp",
    "2e6_3e5_1e5@RW-CN1-Hubei-wh",
    "RW",
]
_seen = {jitter_address_cell(_pos, _claimed) for _ in range(200)}
check("抖动结果必在申领集内（同父级只申领了 qp）",
      _seen == {"2e6_7e4_5e3@RW-CN1-Shanghai-qp"}, _seen)
check("抖动只换末级编号，父级与私有名不动",
      all(parse_full(t).regions[:2] == ("CN1", "Shanghai")
          and parse_full(t).chunk == "" for t in _seen))
check("无同级候选时原样返回",
      jitter_address_cell(_pos, [_claimed[0], _claimed[2]]) == _pos)
check("未给候选时不凭空造编号",
      jitter_address_cell("2e6_7e4_1e3@RW-CN1-Shanghai-1") == "2e6_7e4_1e3@RW-CN1-Shanghai-1")
check("跨私有名的候选不入池",
      jitter_address_cell("2e6_7e4_1e3@A!RW-CN1-Shanghai-pd",
                          ["2e6_7e4_5e3@B!RW-CN1-Shanghai-qp"])
      == "2e6_7e4_1e3@A!RW-CN1-Shanghai-pd")
check("同私有名的候选可采纳",
      parse_full(jitter_address_cell("2e6_7e4_1e3@A!RW-CN1-Shanghai-pd",
                                     ["2e6_7e4_5e3@A!RW-CN1-Shanghai-qp"])).chunk == "A")
check("末级不是三级地域时不抖动",
      jitter_address_cell("2e6_3e5_1e5@RW-CN1-Hubei",
                          ["2e6_3e5_1e5@RW-CN1-Zhejiang"]) == "2e6_3e5_1e5@RW-CN1-Hubei")
check("非法地址原样返回", jitter_address_cell("坏地址", _claimed) == "坏地址")

# ---------------- 8. 邻接 / 同址声明 ----------------
from core.address_model import declaration_hints, parse_declarations  # noqa: E402

_DECL_TREE = {
    "version": 2,
    "worlds": {
        "RW": {"description": "一般现实世界", "regions": {
            "CN1": {
                "scale": ["2e6", "3e5", "5e4"],
                "links": [{"kind": "adjacent", "to": "CN2"}],
                "regions": {
                    "A": {
                        "scale": ["3e5", "1e5"],
                        "links": [{"kind": "adjacent", "to": "CN2-C"}],
                        "regions": {
                            "1": {"links": [{"kind": "same", "to": "CN2-C-7"}]},
                            "2": {"links": [{"kind": "same", "to": "CN2-C-8"}]},
                        },
                    },
                    "B": {"scale": ["3e5", "1e5"], "regions": {"1": {}}},
                },
            },
            "CN2": {
                "scale": ["2e6", "3e5", "5e4"],
                "links": [{"kind": "adjacent", "to": "CN1"},
                          {"kind": "adjacent", "to": "CN3"}],
                "regions": {
                    "C": {
                        "scale": ["3e5", "1e5"],
                        "links": [{"kind": "adjacent", "to": "CN1-A"}],
                        "regions": {
                            "7": {"links": [{"kind": "same", "to": "CN1-A-1"}]},
                            "8": {},
                        },
                    },
                    "D": {
                        "scale": ["3e5", "2e5"],
                        "regions": {"9": {"links": [{"kind": "same",
                                                     "to": "CN1-A-1"}]}},
                    },
                },
            },
            "CN3": {
                "scale": ["2e6", "3e5", "5e4"],
                "links": [{"kind": "adjacent", "to": "CN2"}],
                "regions": {
                    "E": {"scale": ["3e5", "1e5"],
                          "regions": {"3": {"links": [{"kind": "same",
                                                       "to": "CN1-A-1"}]}}},
                },
            },
        }},
        "TH": {"description": "东方Project", "regions": {
            "X": {"scale": ["1e5", "1e4", "1e3"]},
            "Y": {"scale": ["1e5", "1e4", "1e3"]},
        }},
    },
}

_decls = parse_declarations(_DECL_TREE)
set_adjacency_declarations(_decls)
_S = "2e6_3e5_5e4@"

check("接壤声明两头都算通",
      distance_interval_m(_S + "RW-CN1", _S + "RW-CN2") == (2e6, 2e6)
      and distance_interval_m(_S + "RW-CN2", _S + "RW-CN1") == (2e6, 2e6))
check("两跳声明链按每步边长均值求和",
      distance_interval_m(_S + "RW-CN1", _S + "RW-CN3") == (4e6, 4e6))
check("未连通的同层声明不传递",
      distance_interval_m(_S + "RW-CN1-B", _S + "RW-CN3-E") != (0.0, 0.0))

check("双方都声明的同址判为 same 且距离 0",
      relate(_S + "RW-CN1-A-1", _S + "RW-CN2-C-7").kind == REL_SAME
      and distance_interval_m(_S + "RW-CN1-A-1", _S + "RW-CN2-C-7") == (0.0, 0.0))
check("同址可配对、覆盖双向成立",
      covers(_S + "RW-CN1-A-1", _S + "RW-CN2-C-7")
      and covers(_S + "RW-CN2-C-7", _S + "RW-CN1-A-1"))
check("同址合并进规范化键",
      canonical_key(_S + "RW-CN1-A-1") == canonical_key(_S + "RW-CN2-C-7")
      and canonical_key(_S + "RW-CN1-A-1") != canonical_key(_S + "RW-CN1-A-2"))
check("单方面同址只算待确认",
      relate(_S + "RW-CN1-A-2", _S + "RW-CN2-C-8").kind != REL_SAME
      and any("待确认" in issue for issue in _decls.issues))
check("只有父级相邻时细查询给区间上界",
      distance_interval_m(_S + "RW-CN1-A-2", _S + "RW-CN2-C-8") == (0.0, 3e5))
check("同址要求同级同边长，不等则忽略",
      any("同边长" in issue and "CN2-D-9" in issue for issue in _decls.issues)
      and relate(_S + "RW-CN1-A-1", _S + "RW-CN2-D-9").kind != REL_SAME)
check("父级未声明相邻的同址悬空不生效",
      any("父级未声明" in issue and "CN3-E-3" in issue for issue in _decls.issues)
      and relate(_S + "RW-CN1-A-1", _S + "RW-CN3-E-3").kind != REL_SAME)
check("声明只改距离不改配对资格",
      not relate(_S + "RW-CN1", _S + "RW-CN2").pairable())
check("完全未声明的维度沿用双方该级边长均值",
      distance_interval_m("1e5_1e4_1e3@TH-X", "1e5_1e4_1e3@TH-Y") == (1e5, 1e5))
check("旧扁平格式没有声明也不报错",
      parse_declarations({"version": 1, "addresses": [
          {"address": "1e4_1e3_1e2@RW-A"}]}).issues == [])

_hints_same = declaration_hints(_S + "RW-CN1-A-1")
check("界面提示区分同一处与来源",
      any("同一处：RW-CN2-C-7" in line for line in _hints_same))
check("界面提示去重双方各写一条的相邻声明",
      declaration_hints(_S + "RW-CN1") == ["邻近：RW-CN2（注册表声明）"],
      declaration_hints(_S + "RW-CN1"))
check("界面提示粗层声明只到该层",
      any("只到该层" in line for line in declaration_hints(_S + "RW-CN1-B-1")))
check("无声明时提示未声明",
      declaration_hints("1e5_1e4_1e3@TH-X") == [
          "未声明：与同一上级下的其他地域不视为相邻（距离按上一级的一半估远）"])

set_adjacency_declarations({})   # 收尾：不让后续断言继承本段声明

# ---------------- 结论 ----------------
_log.flush()
sys.stdout = sys.__stdout__
sys.stderr = sys.__stderr__
if failures:
    print(f"[check_address_model] FAILED {len(failures)}/{total}: {failures}")
else:
    print(f"[check_address_model] PASSED {total}/{total}")
print(f"[check_address_model] report: {_report_path}")
sys.exit(1 if failures else 0)
