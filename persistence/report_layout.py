"""报告文本与可丢弃的排版索引。文本是用户可独立编辑的主文件。"""

import hashlib
import json

from core.report_document import ReportLine
from persistence.json_store import write_json_atomic, write_text_atomic


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def save_report(path, text, document):
    write_text_atomic(str(path), text, backup=False)
    if document is None:
        return
    rows = [(line.kind, len(line.prefix), len(line.text), len(line.suffix))
            for line in document.lines()]
    try:
        write_json_atomic(str(path) + ".layout.json",
                          dict(version=1, digest=_digest(text), rows=rows), backup=False)
    except OSError as exc:
        print(f"报告已保存，排版索引写入失败：{exc}")


def read_layout(path, text):
    """只在文本与索引完全匹配时恢复行类型，拒绝未知标签。"""
    try:
        with open(str(path) + ".layout.json", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict) or data.get("version") != 1 or data.get("digest") != _digest(text):
            return None
        allowed = {"title", "separator", "blank", "intro", "will", "measure", "compare",
                   "legacy_quip", "quip", "body", "casualty_sep", "casualty"}
        lines = []
        pos = 0
        for kind, prefix, size, suffix in data["rows"]:
            if kind not in allowed or not all(type(n) is int and n >= 0 for n in (prefix, size, suffix)):
                return None
            start = pos + prefix
            end = start + size
            lines.append(ReportLine(kind, text[start:end]))
            pos = end + suffix
            if pos < len(text) and text[pos] != "\n":
                return None
            pos += 1
        return lines if pos == len(text) + 1 else None
    except (OSError, KeyError, ValueError, TypeError):
        return None
