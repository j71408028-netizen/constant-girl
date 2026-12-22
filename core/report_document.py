"""报告的只读呈现结构。事件组是播放和分页的最小单位。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ReportLine:
    kind: str
    text: str = ""
    prefix: str = ""
    suffix: str = ""

    def plain(self):
        return self.prefix + self.text + self.suffix


@dataclass(frozen=True)
class ReportGroup:
    kind: str
    part: str
    lines: tuple[ReportLine, ...]
    ticks: tuple[int, ...] = ()


@dataclass(frozen=True)
class ReportDocument:
    header: tuple[ReportLine, ...]
    groups: tuple[ReportGroup, ...]
    footer: tuple[ReportLine, ...]
    evidence: tuple[str, ...] = ()
    chronological: bool = False

    def lines(self):
        yield from self.header
        for group in self.groups:
            yield from group.lines
        yield from self.footer
