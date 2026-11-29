'''导入真实检验数据 CSV（命令行）。

用法：
    python scripts/import_inspections.py --file ../../data/samples/inspection_sample.csv --dry-run
    python scripts/import_inspections.py --file real.csv --report report.json
'''
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.db.session import SessionLocal, init_db
from app.services.ingest_inspections import import_inspection_csv


def main() -> int:
    '''命令行入口。'''
    parser = argparse.ArgumentParser(description='导入真实检验数据 CSV')
    parser.add_argument('--file', required=True, help='CSV 文件路径')
    parser.add_argument('--dry-run', action='store_true', help='只出报告不写库')
    parser.add_argument('--report', default='', help='把导入报告写到指定 JSON 文件')
    parser.add_argument('--update-existing', action='store_true', help='批次已存在时追加检验项')
    args = parser.parse_args()

    init_db()
    with SessionLocal() as db:
        try:
            report = import_inspection_csv(
                db,
                Path(args.file),
                dry_run=args.dry_run,
                update_existing=args.update_existing,
                source='import',
            )
        except ValueError as exc:
            print(f'导入失败：{exc}', file=sys.stderr)
            return 1

    data = report.to_dict()
    print(json.dumps(data, ensure_ascii=False, indent=2))
    if args.report:
        Path(args.report).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8'
        )
        print(f'报告已写入 {args.report}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
