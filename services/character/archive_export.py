"""角色档案导出：把角色文件夹内容打包成单文件 HTML 维基式档案。

图片以内嵌 data URI 封装，脚本与样式均写在同一文件内，可被任意浏览器
直接打开；亮/暗双主题可平滑切换，并支持在尺寸 / 报告 / 通讯中搜索定位。
视觉要点：固定高度顶栏（滚动进度条 + 滚动高亮 + 按身高分级变色的角色名）、
磨砂质感背景、低对比卡片、wiki 式紧凑尺寸表（解锁情报以悬浮弹窗展示）、
按身高对数分级的分析色组、wiki 式连贯简介栏、按修改时间排序的形象图墙与
灯箱、双栏报告阅读器（左侧时间索引、右侧正文）、旅居履历表、以化名呈现的
通讯节选。

档案的设定内作者是 GtsWiki：只写它确实记下来的东西。副本正文、逐句对白与副本报告
不进档案，副本期间主世界的连带变化也一概不提；唯一例外是「相关创作」——重要结局的
AI 结局文本经化名后作为她留下的创作呈现，不作为事件记录。
"""

import base64
import datetime
import hashlib
import html
import math
import os
import string
from dataclasses import dataclass

from core.address_model import parse_full as _parse_addr, cell_width_m as _addr_cell_width, \
    format_addr as _format_addr, format_region_ids as _format_region_ids
from core.logic import ALL_PART_NAMES, format_size
from core.models import CharacterSnapshot
from core.resource_ref import Ref
from paths import data_dir as _default_data_dir, template_dir
from persistence.account_repo import AccountRepo
from persistence.chat_repo import ChatRepo
from persistence.json_store import BACKUP_SUFFIX, load_json_with_backup
from persistence.settings_repo import SettingsRepo
from services.character.profile_text import describe_rhythm, describe_spatial
from services.character.spatial import build_spatial_profile
from services.profile import identity_index
from persistence.report_layout import read_layout
from services.exploration.report_text import display_lines


# -----------------------------------------------------------------
# 数据收集
# -----------------------------------------------------------------

def _char_dir(state: CharacterSnapshot, root: str) -> str:
    return os.path.join(root, "archives", state.giantess_id)


def _list_dir(path: str, exts) -> list:
    if not os.path.isdir(path):
        return []
    files = [os.path.join(path, f) for f in os.listdir(path)
             if f.lower().endswith(exts)]
    return sorted(files)


def _list_images(path: str) -> list:
    """列出图片文件，按修改时间从新到旧排序。"""
    if not os.path.isdir(path):
        return []
    files = [os.path.join(path, f) for f in os.listdir(path)
             if f.lower().endswith(tuple(_MIME_BY_EXT))]
    files.sort(key=lambda p: (os.path.getmtime(p) if os.path.exists(p) else 0),
               reverse=True)
    return files


def _fmt_mtime(path: str) -> str:
    """文件的修改时间，形如 2026-08-30 12:00；失败返回空串。"""
    try:
        ts = os.path.getmtime(path)
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return ""


_MIME_BY_EXT = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".bmp": "image/bmp",
}


def _load_image_part(path: str) -> tuple:
    """读取图片原始字节，返回 (字节, MIME类型, 文件名)；失败返回 None。"""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as f:
            raw = f.read()
        ext = os.path.splitext(path)[1].lower()
        mime = _MIME_BY_EXT.get(ext, "application/octet-stream")
        return raw, mime, os.path.basename(path)
    except Exception as e:
        print(f"[ArchiveExport] 图片读取失败 {path}: {e}")
        return None


def _data_uri(raw: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _build_guide_block(state: CharacterSnapshot) -> str:
    """应对指南块：当前地址（含定位精度提示）+ 影响范围 + 参考数据警告。

    缺少在场者、影响范围、撤离或明确结局依据时，影响范围显示「未计算」，
    不把旧介入度/破坏性或三轴投影当成疏散与无秩序推算的输入。
    """
    pos = (state.position or "").strip()
    addr = _parse_addr(pos) if pos else None
    if addr is not None:
        loc_text = _format_region_ids((addr.world,) + addr.regions)
        cell = _addr_cell_width(pos)
        loc_html = (f"<span class='guide-addr' title=\"{_esc(_format_addr(pos))}\">"
                    f"{_esc(loc_text)}</span>")
    else:
        loc_html = (f"<span class='guide-addr'>"
                    f"{_esc(pos) if pos else '（尚未记录位置）'}</span>")
        cell = 0.0

    try:
        height = float(state.height or 0)
    except (TypeError, ValueError):
        height = 0.0
    # 定位不精确警告直接拼接在地址行后
    if height > 0 and cell > height * 100:
        loc_html += " <span class='guide-imprecise'>⚠ 当前定位可能不精确</span>"

    range_html = "未计算（缺少在场者、影响范围与撤离依据）"

    return (
        "<div class='ana-guide'>"
        "<div class='guide-title'>应对参考</div>"
        f"<div class='guide-row'><span class='guide-k'>当前地址</span>{loc_html}</div>"
        "<div class='guide-row'><span class='guide-k'>影响范围</span>"
        f"<span class='guide-v'>{range_html}</span></div>"
        "<div class='guide-warn'>"
        "⚠ 影响范围尚无结算依据，请以官方防灾指导为准。"
        "</div></div>"
    )


def _build_profile_para(state: CharacterSnapshot) -> str:
    """简介栏的作息与活动范围段：档案派生层的可读结论，wiki 式连贯
    文本（无样本不渲染）。文本来自 profile_text 的行为包钩子，默认
    实现每行以句号收尾，逐行转义后连缀成一段。

    作息取自离线恢复记录，对读者同样是观测结果，因此不加"模型推测"之类的
    出处说明——档案只呈现记录本身。
    """
    rhythm_text = describe_rhythm(state.evolution)
    spatial_text = describe_spatial(build_spatial_profile(state),
                                    state.position)
    lines = [line for line in (rhythm_text, spatial_text) if line]
    if not lines:
        return ""
    body = "".join(_esc(line) for line in "\n".join(lines).splitlines())
    return "<p class='bio-p'>" + body + "</p>"


# -----------------------------------------------------------------
# 报告文本渲染（与报告面板的行分类规则一致）
# -----------------------------------------------------------------

def _strike_span(text: str) -> str:
    """把 [STRIKE]..[/STRIKE] 转成 <del>，其余转义。"""
    parts = []
    pos = 0
    while True:
        start = text.find("[STRIKE]", pos)
        if start == -1:
            if text[pos:]:
                parts.append(html.escape(text[pos:]))
            break
        if text[pos:start]:
            parts.append(html.escape(text[pos:start]))
        end = text.find("[/STRIKE]", start + 8)
        if end == -1:
            parts.append('<del>' + html.escape(text[start + 8:]) + '</del>')
            break
        parts.append('<del>' + html.escape(text[start + 8:end]) + '</del>')
        pos = end + 9
    return "".join(parts)


def _durability_text(d) -> str:
    """把耐久值（1.0 为完好，<0.5 残破，可为负）转为展示文案。"""
    try:
        dv = float(d)
    except (TypeError, ValueError):
        dv = 1.0
    pct = max(0.0, min(1.0, dv)) * 100
    if dv <= 0:
        state = "已损毁"
    elif dv < 0.5:
        state = "残破"
    elif dv < 1.0:
        state = "受损"
    else:
        state = "完好"
    return f"当前耐久 {pct:.0f}%（{state}）"


def _landmark_popup_info(lm_dur: dict, lm_addr: dict = None) -> dict:
    """把耐久表与地址表整理为 显示名 -> 悬浮文案 的映射。

    键是地标的声明身份（``Ref`` 文本，``landmarks:风格/名称``），与地址无关——
    改地址不清零耐久。同一显示名在多处出现时合并进同一个链接的弹窗，
    每条一行"位于 地址 + 耐久"。
    """
    lm_addr = lm_addr or {}
    lines_by_name = {}
    for key in sorted(lm_dur):
        ref = Ref.parse(key)
        name = ref.name if ref is not None else key
        if key in lm_addr:
            lines_by_name.setdefault(name, []).append(
                f"位于 {_format_addr(lm_addr[key])}\n{_durability_text(lm_dur[key])}")
        else:
            lines_by_name.setdefault(name, []).append(_durability_text(lm_dur[key]))
    return {name: "\n".join(lines) for name, lines in lines_by_name.items()}


def _link_landmarks(html_str: str, lm_info: dict) -> str:
    """把报告文本中的独特地标名替换为可点击链接（悬浮显示地址与当前耐久）。

    长名优先替换，避免短名是长名子串时被提前截断。
    """
    for name in sorted(lm_info, key=len, reverse=True):
        esc_name = html.escape(name)
        if esc_name not in html_str:
            continue
        link = (f"<span class='lm-link' data-lm-info=\""
                f"{_esc(lm_info[name])}\">{esc_name}</span>")
        html_str = html_str.replace(esc_name, link)
    return html_str


def _render_report_text(text, lm_info: dict = None, show_casualties=True) -> str:
    """结构化行与旧报告使用相同的 HTML 样式。"""
    out = []
    styles = {"separator": "sep", "casualty_sep": "casualty-sep"}
    for line in display_lines(text, show_casualties):
        cls = styles.get(line.kind, line.kind)
        out.append(f"<span class='ln-{cls}'>{_strike_span(line.text)}</span>")
    html_str = "\n".join(out)
    if lm_info:
        html_str = _link_landmarks(html_str, lm_info)
    return html_str


# -----------------------------------------------------------------
# HTML 组装
# -----------------------------------------------------------------

def _esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


def _build_infobox(state: CharacterSnapshot, img_srcs: list, latest_date: str) -> str:
    rows = []
    if state.nick:
        rows.append(("昵称", _esc(state.nick)))
    rows.append(("身高", _esc(format_size(state.height))))
    if state.birthday:
        rows.append(("生日", _esc(state.birthday)))
    rows.append(("创建时间", _esc(str(state.created_at)[:19].replace("T", " "))))
    rows.append(("更新时间", _esc(str(state.updated_at)[:19].replace("T", " "))))

    rows_html = "".join(
        f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
    tags = " ".join(f"<span class='tag'>{_esc(t)}</span>" for t in (state.selected_tags or []))
    avatar_html = ""
    if img_srcs:
        date_html = (f"<div class='infobox-image-date'>🕑 {_esc(latest_date)}</div>"
                     if latest_date else "")
        avatar_html = (f"<div class='infobox-image'><img src='{img_srcs[0]}' alt='{_esc(state.name)}'>"
                       f"{date_html}</div>")
    tags_html = f"<div class='infobox-tags'>{tags}</div>" if tags else ""
    return (
        f"{avatar_html}"
        f"<div class='infobox-caption'>{_esc(state.name)}</div>"
        f"{tags_html}"
        f"<table class='infobox-table'>{rows_html}</table>"
    )


def _build_analysis_section(state: CharacterSnapshot) -> str:
    """状态与应对：观测等级与三轴总体、当前地址与影响范围说明。

    只展示观测等级与三轴总体高/低；缺少在场者、影响范围、撤离或明确结局
    依据时，伤亡与影响范围一律显示「未计算」，不把接触当介入、俯视当破坏，
    也不由档案或报告互相推导新后果。
    """
    from core.logic import get_size_category, size_level_text
    from services.news import overall_axis_band
    level = size_level_text(get_size_category(state.height) or "")
    band = overall_axis_band(state.axis_coordinates)
    band_text = "高" if band == "high" else "低" if band == "low" else "未计算"
    metrics_html = (
        "<div class='stat-item'><div class='stat-line'>"
        f"<span class='stat-name'>观测等级</span>"
        f"<span class='stat-val'>{_esc(level or '未知')}</span></div>"
        "<div class='stat-read'>由身高分档，不推断伤亡</div></div>"
        "<div class='stat-item'><div class='stat-line'>"
        "<span class='stat-name'>三轴总体</span>"
        f"<span class='stat-val'>{_esc(band_text)}档</span></div>"
        "<div class='stat-read'>接触、示人、俯视的总体高低，不代替介入或破坏</div></div>"
    )
    return (
        "<div class='ana-grid'>"
        "<div class='ana-left'><div class='ana-stats'>"
        f"{metrics_html}</div></div>"
        "<div class='ana-right'><p class='empty-hint'>"
        "伤亡与影响范围未计算（缺少在场者、影响范围与撤离依据）"
        "</p></div></div>"
        f"{_build_guide_block(state)}"
    )


def _build_sizes_section(state: CharacterSnapshot) -> str:
    """wiki 式紧凑表格：部位与尺寸一一对应；有解锁情报的部位点击弹出悬浮情报框。"""
    unlocks = state.size_unlocks or {}
    pairs = []
    for part in ALL_PART_NAMES:
        if part not in state.body_parts:
            continue
        if part != "身高" and unlocks.get(part, "") == "":
            continue
        val = state.body_parts.get(part)
        size_str = format_size(val, base_size=state.height)
        info = unlocks.get(part, "")
        note = info if info and info != "MEASURED" else ""
        pairs.append((part, size_str, note))
    if not pairs:
        return "<p class='empty-hint'>暂无已解锁的身体尺寸。</p>"
    cells = []
    for part, size_str, note in pairs:
        if note:
            name_html = (f"<button type='button' class='size-item has-note' "
                         f"data-note=\"{_esc(note)}\" title=\"查看解锁情报\">{_esc(part)}</button>")
        else:
            name_html = f"<span class='sz-plain'>{_esc(part)}</span>"
        cells.append(f"<td class='sz-name'>{name_html}</td>"
                     f"<td class='sz-val'>{_esc(size_str)}</td>")
    rows = []
    for i in range(0, len(cells), 4):
        row = cells[i:i + 4]
        row += ["<td></td><td></td>"] * ((4 - len(row)) // 2)
        rows.append("<tr>" + "".join(row) + "</tr>")
    return f"<table class='size-table'>{''.join(rows)}</table>"


def _file_caption(path: str) -> tuple:
    """从文件名提取显示标题与时间（形如 名字_报告_20260827020645.txt）。"""
    base = os.path.splitext(os.path.basename(path))[0]
    parts = base.split("_")
    date_part = ""
    if parts and parts[-1].isdigit() and len(parts[-1]) >= 14:
        d = parts.pop()
        try:
            date_part = datetime.datetime.strptime(d[:14], "%Y%m%d%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            date_part = d
    title = "_".join(parts) if parts else base
    return title, date_part


def _build_reports_section(report_files: list, show_casualties: bool,
                           lm_info: dict = None) -> str:
    """双栏报告阅读器：左侧时间索引，右侧单篇正文（切换显示，节约纵向空间）。

    `lm_info` 为独特地标 显示名 -> 悬浮文案（地址+耐久）映射，
    正文中的地标名会转为可点击链接。
    """
    if not report_files:
        return "<p class='empty-hint'>暂无报告记录。</p>"
    lm_info = lm_info or {}
    entries = []
    panes = []
    made = False
    for i, path in enumerate(report_files):
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception as e:
            print(f"[ArchiveExport] 报告读取失败 {path}: {e}")
            continue
        title, date_part = _file_caption(path)
        body = _render_report_text(read_layout(path, text) or text, lm_info, show_casualties)
        pid = f"rpt-{i}"
        act = " active" if not made else ""
        made = True
        entries.append(
            f"<button type='button' class='report-entry{act}' data-target='{pid}'>"
            f"<span class='re-date'>{_esc(date_part or '—')}</span>"
            f"<span class='re-name'>{_esc(title)}</span></button>"
        )
        panes.append(
            f"<div class='report-pane{act}' id='{pid}'>"
            f"<div class='report-text'>{body}</div></div>"
        )
    if not panes:
        return "<p class='empty-hint'>暂无报告记录。</p>"
    return (
        "<div class='report-split'>"
        f"<div class='report-rail'>{''.join(entries)}</div>"
        f"<div class='report-panes'>{''.join(panes)}</div>"
        "</div>"
    )


# -----------------------------------------------------------------
# 旅居履历
# -----------------------------------------------------------------


def _build_world_history_section(state: CharacterSnapshot) -> str:
    """旅居履历：她到过哪些世界（表格 + 尾注）；无记录返回空串。

    这栏是"她到过多个维度"的唯一可见证据——有它，副本不必被提及也能被读者
    感知；没有它，档案就是一张静态卡片。
    """
    entries = []
    for row in (state.world_history or []):
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or row.get("pack_id") or "").strip()
        if not name:
            continue
        entries.append({
            "name": name,
            "version": str(row.get("version") or "").strip(),
            "first": str(row.get("first_at") or "")[:10],
            "last": str(row.get("last_at") or "")[:10],
            "born": bool(row.get("born")),
        })
    if not entries:
        return ""
    entries.sort(key=lambda e: e["first"])
    rows = []
    for item in entries:
        born = "<span class='wt-born'>出身</span>" if item["born"] else ""
        version = f" title='版本 {_esc(item['version'])}'" if item["version"] else ""
        rows.append(
            f"<tr><td>{_esc(item['name'])}{born}</td>"
            f"<td class='wt-date'{version}>{_esc(item['first'] or '—')}</td>"
            f"<td class='wt-date'>{_esc(item['last'] or '—')}</td></tr>")
    return (
        "<table class='world-table'>"
        "<thead><tr><th>世界</th><th>首次记录</th><th>最近记录</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        "<p class='world-note'>同一世界可能被多次记录。</p>"
    )


# -----------------------------------------------------------------
# 通讯节选与化名
# -----------------------------------------------------------------

#: 每条线程收录的消息条数（多了像卷宗，少了没内容）
CHAT_EXCERPT_LIMIT = 24
#: 化名的固定前缀：读者在不同条目里能认出同一个编号，但不该认成同一个人
ALIAS_PREFIX = "K-"
#: 单字词条不参与替换：会把正文撕碎，这类失守由起名侧负责
_TERM_MIN_LENGTH = 2


def _publish_alias(account_id: str, identity_id: str) -> str:
    """化名 = ``K-`` + blake2b(账号盐 + 身份 id) 的前 2 字节，形如 ``K-3f7a``。

    确定性、不落盘、不可逆；加了本地私有盐后，拿到世界包也枚举不出档案里的
    编号对应哪个人口条目，两个玩家认领同一条目也不会撞号。
    """
    digest = hashlib.blake2b(f"{account_id}:{identity_id}".encode("utf-8"),
                             digest_size=2).hexdigest()
    return ALIAS_PREFIX + digest


def _redact_terms(index: dict, user_name: str, nicks) -> list:
    """脱敏词表（最长优先）：用户名、身份名含改名历史、身份标签、她对玩家的称呼。"""
    terms = {str(user_name or "")}
    for identity in index.values():
        terms.add(identity.label)
        terms.update(identity.former_labels or [])
        terms.update(identity.tags or [])
    terms.update(str(nick or "") for nick in (nicks or []))
    clean = {term.strip() for term in terms
             if isinstance(term, str) and len(term.strip()) >= _TERM_MIN_LENGTH}
    return sorted(clean, key=len, reverse=True)


def _redact_text(text: str, terms: list, alias: str) -> str:
    """把词表里的每个词换成当前线程的化名（名字常长在句子里，不能只换标签）。"""
    for term in terms:
        text = text.replace(term, alias)
    return text


def _scan_terms(text: str, terms: list) -> dict:
    """统计残留：返回 词 -> 次数。只用于提示，不回显上下文。"""
    return {term: text.count(term) for term in terms if term and term in text}


def _identity_file_readable(root: str) -> bool:
    """身份文件读不出来时整栏跳过：连"要替换什么"都不知道，宁缺勿漏。

    文件压根不存在不算故障——那只是还没有自定义身份，词表照样成立。
    """
    path = os.path.join(root, "user", "identities.json")
    if not os.path.exists(path) and not os.path.exists(path + BACKUP_SUFFIX):
        return True
    return load_json_with_backup(path) is not None


def _load_chat_threads(state: CharacterSnapshot, root: str) -> list:
    """该角色已落盘的通讯线程（按最近一条消息倒序），已送达的消息才收录。"""
    repo = ChatRepo(root)
    threads = []
    for identity_id in repo.thread_ids(state.giantess_id):
        chat = repo.load(state.giantess_id, identity_id)
        messages = [m for m in chat.messages
                    if (m.text or "").strip() and m.status != "queued"]
        if not messages:
            continue
        messages.sort(key=lambda m: (m.created_at or "", m.id or ""))
        threads.append({"identity_id": identity_id, "chat": chat,
                        "messages": messages})
    threads.sort(key=lambda t: t["messages"][-1].created_at or "", reverse=True)
    return threads


def _build_chats_section(threads: list, terms: list, index: dict,
                         aliases: tuple) -> tuple:
    """通讯节选：一条线程一块，块内以化名代替玩家，返回 (HTML, 消息数, 块数)。"""
    blocks = []
    shown_total = 0
    for thread, alias in zip(threads, aliases):
        messages = thread["messages"]
        shown = messages[-CHAT_EXCERPT_LIMIT:]
        identity = index.get(thread["identity_id"])
        world = (getattr(identity, "world", "") or "").strip()
        lines = []
        for message in shown:
            text = _redact_text(message.text or "", terms, alias)
            # 只有玩家一侧需要署名：另一边恒是她，逐条重复她的名字只是噪声
            who = (f"<span class='chat-who'>{_esc(alias)}</span>"
                   if message.role == "user" else "")
            lines.append(
                f"<div class='chat-line {_esc(message.role)}'>{who}"
                f"<span class='chat-text'>{_esc(text)}</span></div>")
        hidden = len(messages) - len(shown)
        more = (f"<div class='chat-more'>已节选 {hidden} 条，完整记录不公开。</div>"
                if hidden else "")
        first = str(shown[0].created_at or "")[:10]
        last = str(shown[-1].created_at or "")[:10]
        meta = ([f"记录于 {_esc(world)}"] if world else []) + [
            f"{_esc(first)} — {_esc(last)}", f"共 {len(shown)} 条"]
        blocks.append(
            "<div class='chat-thread'>"
            f"<div class='chat-head'>通讯对象<span class='ch-alias'>{_esc(alias)}</span>"
            f"<span class='chat-meta'>{' · '.join(meta)}</span></div>"
            f"<div class='chat-lines'>{''.join(lines)}</div>{more}</div>")
        shown_total += len(shown)
    return "".join(blocks), shown_total, len(blocks)


def _creation_entries(state: CharacterSnapshot) -> list:
    """从已存的结局索引取 ``(标题, 日期, 结局正文)``；正文为空的跳过。"""
    entries = []
    for record in (getattr(state, "achieved_endings", None) or []):
        if not isinstance(record, dict):
            continue
        text = str(record.get("ending_text") or "").strip()
        if not text:
            continue
        entries.append((str(record.get("name") or "").strip(),
                        str(record.get("achieved_at") or "")[:10], text))
    return entries


def _build_creations_section(entries: list, terms: list, alias: str) -> tuple:
    """相关创作：结局正文按时间列出、化名后呈现，返回 ``(HTML, 篇数)``。"""
    blocks = []
    for title, when, text in entries:
        head = (f"<span class='creation-title'>"
                f"{_esc(_redact_text(title, terms, alias))}</span>") if title else ""
        date = f"<span class='creation-date'>{_esc(when)}</span>" if when else ""
        meta = f"<div class='creation-head'>{head}{date}</div>" if (head or date) else ""
        blocks.append(
            "<article class='creation-item'>" + meta
            + f"<div class='creation-text'>{_esc(_redact_text(text, terms, alias))}</div>"
            + "</article>")
    return "".join(blocks), len(blocks)


class ArchiveResidueError(Exception):
    """替换后仍能在成品里查到原始词条：导出前需要玩家确认。

    ``hits`` 为 ``[{"section", "term", "count"}]``：只报栏目与次数，不回显上下文。
    """

    def __init__(self, hits: list):
        self.hits = hits
        super().__init__(f"仍有 {sum(h['count'] for h in hits)} 处未脱敏的名字")


def _residue_hits(doc: str, fragments: dict, terms: list) -> list:
    """成品全文扫一遍词表；命中的按栏目归因（模板里的零散命中记为「页面其他」）。"""
    total = _scan_terms(doc, terms)
    if not total:
        return []
    hits = []
    accounted = {}
    for label, fragment in fragments.items():
        for term, count in _scan_terms(fragment, terms).items():
            hits.append({"section": label, "term": term, "count": count})
            accounted[term] = accounted.get(term, 0) + count
    leftover = {term: count - accounted.get(term, 0)
                for term, count in total.items()
                if count - accounted.get(term, 0) > 0}
    if leftover:
        hits.append({"section": "页面其他",
                     "term": "、".join(sorted(leftover)),
                     "count": sum(leftover.values())})
    return hits


def _build_bio_section(state: CharacterSnapshot,
                       gallery_html: str = "", gallery_count: int = 0) -> str:
    """wiki 式人物简介栏：以连贯文本讲述个人简介、生成信息、作息与
    活动范围观察及达成的重要事件。

    末尾附「未经证实的说法」折叠卡（隐藏简介）与人物形象图，仅当有内容时渲染。
    """
    name_part = _esc(state.name)
    if state.nick:
        name_part += f"（通称「{_esc(state.nick)}」）"
    paras = []

    if state.intro_visible:
        paras.append(f"<p class='bio-p'>{_esc(state.intro_visible)}</p>")

    created = _esc(str(state.created_at)[:19].replace("T", " "))
    updated = _esc(str(state.updated_at)[:19].replace("T", " "))
    info_bits = [
        f"{name_part}的档案生成于 <span class='bio-date'>{created}</span>，"
        f"最近更新于 <span class='bio-date'>{updated}</span>。"]
    tags = [t for t in (state.selected_tags or []) if str(t).strip()]
    if tags:
        info_bits.append("角色倾向标签：" + "、".join(f"「{_esc(t)}」" for t in tags) + "。")
    info_bits.append(f"基准身高为 {_esc(format_size(state.height))}。")
    p = state.personality
    if p is not None:
        seg = f"性格表现为「{_esc(p.name)}」"
        if p.description:
            desc = _esc(p.description).rstrip("。")
            seg += f"——{desc}"
        info_bits.append(seg + "。")
    paras.append("<p class='bio-p'>" + "".join(info_bits) + "</p>")

    profile_para = _build_profile_para(state)
    if profile_para:
        paras.append(profile_para)

    # 结局只留名称与时间：结局正文是副本内部的产物，外部记录者拿不到
    endings = state.achieved_endings or []
    if endings:
        parts = [f"在已记录的探索历程中，{name_part}共达成 {len(endings)} 起重要事件："]
        for e in endings:
            ename = _esc(e.get("name", "未命名事件"))
            at = _esc(str(e.get("achieved_at", ""))[:19].replace("T", " "))
            parts.append(f"<span class='bio-date'>{at}</span>，"
                         f"达成<strong class='bio-event'>「{ename}」</strong>。")
        paras.append("<p class='bio-p'>" + "".join(parts) + "</p>")
    else:
        paras.append(
            f"<p class='bio-p'>截至最近一次更新，{name_part}尚未达成任何重要事件。</p>")

    if state.intro_hidden:
        paras.append(
            "<details class='record-card secret bio-secret'><summary>"
            "<span class='file-icon'>🔒</span>未经证实的说法</summary>"
            "<div class='intro-text bio-secret-text'>"
            "<span class='bio-secret-note'>以下内容来源不明，GtsWiki 未能核实。</span>"
            f"{_esc(state.intro_hidden)}</div></details>"
        )

    gallery_html = (gallery_html or "").strip()
    if gallery_html and "empty-hint" not in gallery_html:
        paras.append(f"<h3 class='bio-gal-title'>形象图 · 共 {gallery_count} 张</h3>"
                     f"<div class='gallery'>{gallery_html}</div>")
    return "\n".join(paras)



# -----------------------------------------------------------------
# 档案模板（框架部分）
#
# HTML 档案的静态框架——骨架、样式与脚本——分别放在 assets/templates/ 下的
# archive_template.html / .css / .js 模板文件中，导出时读取并内嵌进
# 单文件 HTML；本文件只负责用角色数据填充动态内容，不改动框架结构。
# 模板文件缺失时回退为空串，仅提示一次，避免渲染不可用。
# -----------------------------------------------------------------

_template_cache = {}
_template_missing_logged = set()


def _load_template(name: str) -> str:
    """读取 assets/templates/archive_template.{html,css,js}，带进程内缓存；失败回退空串。"""
    cached = _template_cache.get(name)
    if cached is not None:
        return cached
    text = ""
    path = os.path.join(template_dir(), f"archive_template.{name}")
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        if name not in _template_missing_logged:
            print(f"[ArchiveExport] 模板读取失败 {path}: {e}")
            _template_missing_logged.add(name)
    _template_cache[name] = text
    return text


def _archive_css() -> str:
    return _load_template("css")


def _archive_js() -> str:
    return _load_template("js")


def _archive_html() -> str:
    return _load_template("html")


def _render_template(**ctx: str) -> str:
    """把 HTML 骨架模板里的 $占位符 替换为传入的片段。

    用 string.Template 而非 str.format，因为 CSS 内含大量花括号，
    format 的 {} 语法会与之冲突；模板内使用 $name 变量引用。
    """
    return string.Template(_archive_html()).substitute(**ctx)


def _rank_tier(height) -> int:
    """按身高(米)的对数分级：0:<10m，1:<100m … 5:≥100km；用于概览/分析色组。"""
    try:
        h = float(height)
    except (TypeError, ValueError):
        return 2
    if h <= 0:
        return 0
    return min(5, max(0, int(math.log10(h))))


@dataclass
class ArchiveExportResult:
    """档案导出结果：写入路径与档案实际收录了什么（供界面提示）。

    ``aliases`` 只收本次真正发布了通讯的化名，顺序与档案里的块序一致。
    """

    path: str
    chat_messages: int = 0
    chat_threads: int = 0
    creation_count: int = 0
    aliases: tuple = ()

    def summary(self) -> str:
        """成功提示的一行摘要（不含路径，路径由调用方拼）。"""
        bits = []
        if self.chat_messages:
            if len(self.aliases) <= 3:
                who = "化名 " + "、".join(self.aliases)
            else:
                who = f"{len(self.aliases)} 位通讯对象，均以化名出现"
            bits.append(f"{self.chat_messages} 条通讯节选（{who}）")
        if self.creation_count:
            bits.append(f"{self.creation_count} 篇相关创作")
        if not bits:
            return "档案已导出。"
        return "档案已导出：含 " + "、".join(bits) + "。"


def _archive_settings(root: str) -> dict:
    """档案侧的共享设置（收录通讯、展示履历）；读不到就按默认值走。"""
    try:
        return SettingsRepo(root).load() or {}
    except Exception as e:
        print(f"[ArchiveExport] 设置读取失败，按默认值导出: {e}")
        return {}


def residue_prompt(hits: list) -> str:
    """残留命中时的确认文案：只报栏目、次数与词，不回显上下文。"""
    lines = [f"「{hit['section']}」{hit['count']} 处：{hit['term']}" for hit in hits[:8]]
    if len(hits) > 8:
        lines.append(f"……另有 {len(hits) - 8} 项")
    return ("档案里仍有你或你的身份名没有被化名替换：\n" + "\n".join(lines)
            + "\n\n仍要导出吗？")


def export_character_mhtml(state: CharacterSnapshot, file_path: str,
                           show_casualties: bool = True,
                           allow_residue: bool = False,
                           data_dir: str = None,
                           _base_uri: str = None) -> ArchiveExportResult:
    """把角色导出为单文件 HTML 档案（图片以 data URI 内嵌）。

    ``data_dir`` 为空时用产品数据目录（测试与预览工具可传临时目录）。
    收录通讯或相关创作时会按成品全文扫一遍脱敏词表，命中残留且 ``allow_residue``
    为假就抛 :class:`ArchiveResidueError`——先问玩家，再决定导出还是取消。
    ``_base_uri`` 保留以兼容旧调用，当前不再使用。
    """
    root = data_dir or _default_data_dir()
    char_dir = _char_dir(state, root)
    avatar_dir = os.path.join(char_dir, "avatar")
    report_dir = os.path.join(char_dir, "报告")

    avatar_files = _list_images(avatar_dir)
    report_files = _list_dir(report_dir, (".txt",))

    gallery_items = []
    img_entries = []  # (src, 修改时间文本)
    for path in avatar_files:
        part = _load_image_part(path)
        if not part:
            continue
        raw, mime, fname = part
        src = _data_uri(raw, mime)
        mtime_str = _fmt_mtime(path)
        img_entries.append((src, mtime_str))
        gallery_items.append(
            f"<figure><div class='img-wrap'><img src='{src}' alt='{_esc(fname)}'></div>"
            f"<figcaption>{_esc(mtime_str)}</figcaption></figure>")
    img_srcs = [e[0] for e in img_entries]
    latest_date = img_entries[0][1] if img_entries else ""
    gallery_html = ("".join(gallery_items) if gallery_items
                    else "<p class='empty-hint'>暂无形象图。</p>")

    settings = _archive_settings(root)
    bio_html = _build_bio_section(state, gallery_html, len(avatar_files))
    sizes_html = _build_sizes_section(state)
    reports_html = _build_reports_section(
        report_files, show_casualties,
        # 兼容旧构造路径：快照对象可能没有地标字段（AttributeError）
        _landmark_popup_info(getattr(state, "landmark_durability", None) or {},
                             getattr(state, "landmark_addresses", None) or {}))
    worlds_html = (_build_world_history_section(state)
                   if settings.get("world_history_enabled", True) else "")

    identities_ok = _identity_file_readable(root)
    entries = _creation_entries(state)
    use_chats = settings.get("archive_include_chats", True) and identities_ok
    use_creations = (settings.get("archive_include_creations", True)
                     and bool(entries) and identities_ok)
    chats_html, chat_messages, chat_blocks, aliases = "", 0, 0, ()
    creations_html, creation_count, terms = "", 0, []
    if use_chats or use_creations:
        # 通讯关掉时仍读线程只为取齐称呼词表，不发布任何聊天内容
        index = identity_index(root)
        threads = _load_chat_threads(state, root)
        terms = _redact_terms(index, settings.get("user_name", ""),
                              [t["chat"].user_nick for t in threads])
        account_id = AccountRepo(root).account_id()
        if use_chats:
            aliases = tuple(_publish_alias(account_id, t["identity_id"])
                            for t in threads)
            chats_html, chat_messages, chat_blocks = _build_chats_section(
                threads, terms, index, aliases)
        if use_creations:
            # 创作不归属某个线程身份：用账号级固定化名，跨导出仍可认出同一人
            creations_html, creation_count = _build_creations_section(
                entries, terms, _publish_alias(account_id, ""))

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    nav_items = [("analysis", "状态与应对"),
                 ("bio", "人物简介"), ("sizes", "物理信息")]
    if report_files:
        nav_items.append(("reports", f"测量报告（{len(report_files)}）"))
    if worlds_html:
        nav_items.append(("worlds", "旅居履历"))
    if creations_html:
        nav_items.append(("creations", f"相关创作（{creation_count}）"))
    if chats_html:
        nav_items.append(("chats", f"通讯节选（{chat_blocks}）"))
    nav_html = "".join(f"<a href='#{anchor}'>{label}</a>" for anchor, label in nav_items)

    doc = _render_template(
        page_title=_esc(state.name),
        rank_tier=_rank_tier(state.height),
        css=_archive_css(),
        js=_archive_js(),
        nav=nav_html,
        hero_name=_esc(state.name),
        infobox=_build_infobox(state, img_srcs, latest_date),
        analysis=_build_analysis_section(state),
        # “显示伤亡统计”关闭时，灾害分析栏默认隐藏（可经顶部导航再次打开）
        analysis_hidden="" if show_casualties else " sec-hidden",
        bio=bio_html,
        base_height=_esc(format_size(state.height)),
        sizes=sizes_html,
        reports=reports_html,
        worlds=worlds_html,
        worlds_hidden="" if worlds_html else " sec-hidden",
        creations=creations_html,
        creations_hidden="" if creations_html else " sec-hidden",
        chats=chats_html,
        chats_hidden="" if chats_html else " sec-hidden",
        exported_at=now_str,
    )

    if use_chats or use_creations:
        fragments = {"人物简介": bio_html, "物理信息": sizes_html,
                     "测量报告": reports_html, "旅居履历": worlds_html}
        if use_creations:
            fragments["相关创作"] = creations_html
        if use_chats:
            fragments["通讯节选"] = chats_html
        hits = _residue_hits(doc, fragments, terms)
        if hits and not allow_residue:
            raise ArchiveResidueError(hits)

    os.makedirs(os.path.dirname(os.path.abspath(file_path)) or ".", exist_ok=True)
    with open(file_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(doc)
    return ArchiveExportResult(path=file_path, chat_messages=chat_messages,
                               chat_threads=chat_blocks, aliases=aliases,
                               creation_count=creation_count)

