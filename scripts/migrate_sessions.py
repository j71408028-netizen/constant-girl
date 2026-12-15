"""角色档案副本产物归位的开发者命令行入口（回放 / 报告 → 副本记录）。

转换内核在 :mod:`services.migration_sessions`；本脚本只服务源码开发场景。

用法::

    python scripts/migrate_sessions.py                    # 预览
    python scripts/migrate_sessions.py --apply            # 落盘
    python scripts/migrate_sessions.py --report plan.md   # 另存清单
"""

import argparse
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from services.migration_sessions import (apply as apply_migration,  # noqa: E402
                                         preview, report_markdown)


def _write_report(m, applied: bool, path: str):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(report_markdown(m, applied))
    print(f"清单已写入 {path}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="副本回放 / 报告归位到「副本记录」")
    parser.add_argument("--data-dir", default=os.path.join(REPO_ROOT, "data"),
                        help="数据目录（默认仓库内 data/）")
    parser.add_argument("--apply", action="store_true", help="真正落盘（默认只预览）")
    parser.add_argument("--report", default="", help="把变更与待办写成 Markdown")
    args = parser.parse_args(argv)
    data_dir = os.path.abspath(args.data_dir)
    if not os.path.isdir(data_dir):
        raise SystemExit(f"数据目录不存在：{data_dir}")

    print(f"数据目录：{data_dir}" + ("（预览）" if not args.apply else ""))
    plan = preview(data_dir)
    if not args.apply:
        print(f"\n共 {len(plan.changes)} 处变更、{len(plan.manual)} 项需人工处理；"
              "未落盘，加 --apply 执行")
        if args.report:
            _write_report(plan, False, args.report)
        return 0

    print(f"\n共 {len(plan.changes)} 处变更，开始落盘")
    worker = apply_migration(data_dir)
    print(f"\n完成：{len(worker.changes)} 处变更；"
          f"另有 {len(worker.manual)} 项需人工处理")
    if args.report:
        _write_report(worker, True, args.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
