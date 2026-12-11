"""昵称配比统计（兼容入口）：转发到 nickname_report.py buckets。

三个昵称工具已合并；本文件保留命令名与原有参数，因为正式文档引用了这个命令：
``docs/tone.md`` §6、designs 组的资源页、``docs/resources/README.md``。
实现与口径全在 :mod:`nickname_report`，本文件不含任何判定逻辑。

用法（与合并前一致）::

    python developer_tools/nickname_buckets.py                  # 按调性（默认）
    python developer_tools/nickname_buckets.py --by effort      # 按用心度
    python developer_tools/nickname_buckets.py --by family      # 按族（素材来源）
    python developer_tools/nickname_buckets.py --top 30         # 族列表多列几行
    python developer_tools/nickname_buckets.py --targets "疏冷=120,自持=260"
    python developer_tools/nickname_buckets.py --targets 120,260,150,220,250 --check
    python developer_tools/nickname_buckets.py --json
    python developer_tools/nickname_buckets.py --appellation    # 附称呼池报告

口径与配额规则见 ``docs/tone.md`` §2–§4；输出同样可由
``python developer_tools/nickname_report.py buckets ...`` 直接得到。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nickname_report import main as _report_main  # noqa: E402


if __name__ == "__main__":
    _report_main(["buckets"] + sys.argv[1:])
