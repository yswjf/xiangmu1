'''真实检验数据导入通道。

职责：把企业自己的检验记录 CSV 映射成系统内部字段，清洗脏数据，
并给出一份可审计的导入报告（哪些行导入了、哪些行被隔离、为什么）。
'''
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import Inspection, InspectionItem

logger = get_logger(__name__)

#: 用户表头别名 -> 内部字段（内部字段名本身也在表里）
COLUMN_ALIASES: dict[str, str] = {
    'code': 'code', '检验单号': 'code', '单号': 'code', '批次单号': 'code',
    'inspection_no': 'code', 'lot_no': 'code',
    'batch_no': 'batch_no', '批次号': 'batch_no', '生产批次': 'batch_no', 'lot': 'batch_no',
    'product': 'product', '产品名称': 'product', '零件名称': 'product', '产品': 'product',
    'product_no': 'product_no', '零件号': 'product_no', '图号': 'product_no',
    '物料编码': 'product_no', 'material_no': 'product_no',
    'line': 'line', '产线': 'line', '线别': 'line', '生产线': 'line', 'work_center': 'line',
    'quantity': 'quantity', '生产数量': 'quantity', '批量': 'quantity', '数量': 'quantity', 'qty': 'quantity',
    'operator': 'operator', '检验员': 'operator', '操作者': 'operator', '作业员': 'operator',
    'characteristic': 'characteristic', '检验特性': 'characteristic', '特性': 'characteristic',
    '检验项目': 'characteristic', '特性名称': 'characteristic', 'item': 'characteristic',
    'nominal': 'nominal', '名义值': 'nominal', '公称尺寸': 'nominal', '基本尺寸': 'nominal',
    'tol_lower': 'tol_lower', '下限': 'tol_lower', '下公差': 'tol_lower', 'lsl': 'tol_lower',
    '下限尺寸': 'tol_lower', 'lower_limit': 'tol_lower',
    'tol_upper': 'tol_upper', '上限': 'tol_upper', '上公差': 'tol_upper', 'usl': 'tol_upper',
    '上限尺寸': 'tol_upper', 'upper_limit': 'tol_upper',
    'tolerance': 'tolerance', '公差': 'tolerance', '偏差': 'tolerance',
    'measured': 'measured', '实测值': 'measured', '测量值': 'measured', '实测': 'measured',
    '读数': 'measured', 'value': 'measured',
    'unit': 'unit', '单位': 'unit',
    'defect_type': 'defect_type', '缺陷类型': 'defect_type', '不良类型': 'defect_type',
    'defect_level': 'defect_level', '缺陷等级': 'defect_level', '严重度': 'defect_level',
    'note': 'note', '备注': 'note', '说明': 'note',
}

#: 单位归一
UNIT_ALIASES = {
    'um': 'μm', 'μm': 'μm', 'µm': 'μm', 'micron': 'μm',
    'mm': 'mm', '毫米': 'mm', 'millimeter': 'mm',
    'cm': 'cm', 'cm2': 'cm²', 'cm3': 'cm³', '°c': '℃', 'c': '℃', '摄氏度': '℃',
    'hrc': 'HRC', 'ra': 'μm', 'kg': 'kg', 'g': 'g',
}

#: 整数字千分位（如 50,026）
THOUSAND_SEP_RE = re.compile(r'^\d{1,3}(,\d{3})+(\.\d+)?$')


@dataclass
class ImportReport:
    '''导入报告。'''

    total_rows: int = 0
    imported_batches: int = 0
    updated_batches: int = 0
    imported_items: int = 0
    skipped_rows: int = 0
    issues: list[dict[str, Any]] = field(default_factory=list)
    batch_codes: list[str] = field(default_factory=list)
    severity_counts: dict[str, int] = field(default_factory=dict)

    def add_issue(self, row: int, column: str, value: str, reason: str, severity: str = 'warn') -> None:
        '''记录一条问题。'''
        self.issues.append({
            'row': row,
            'column': column,
            'value': value,
            'reason': reason,
            'severity': severity,
        })

    def to_dict(self) -> dict[str, Any]:
        '''转成可 JSON 序列化的字典。'''
        return {
            'total_rows': self.total_rows,
            'imported_batches': self.imported_batches,
            'updated_batches': self.updated_batches,
            'imported_items': self.imported_items,
            'skipped_rows': self.skipped_rows,
            'issues': self.issues,
            'batch_codes': self.batch_codes,
            'severity_counts': self.severity_counts,
            'issue_summary': {
                'error': sum(1 for i in self.issues if i['severity'] == 'error'),
                'warn': sum(1 for i in self.issues if i['severity'] == 'warn'),
            },
        }


def normalize_header(name: str) -> str:
    '''把表头归一化后映射到内部字段名。

    :param name: 原始表头
    :return: 内部字段名，无法识别时返回空串
    '''
    key = (name or '').strip().lstrip('﻿').replace(' ', '').replace('　', '').lower()
    if key in COLUMN_ALIASES:
        return COLUMN_ALIASES[key]
    for alias, field_name in COLUMN_ALIASES.items():
        if alias.lower() == key:
            return field_name
    return ''


def _to_float(value: str) -> float | None:
    '''把字符串转成浮点数，无法解析返回 None。'''
    text = (value or '').strip().replace(' ', '')
    if not text:
        return None
    if THOUSAND_SEP_RE.match(text):
        text = text.replace(',', '')
    try:
        return float(text)
    except ValueError:
        return None


def _normalize_unit(value: str) -> str:
    '''单位归一。'''
    key = (value or '').strip()
    if not key:
        return 'mm'
    return UNIT_ALIASES.get(key.lower(), key)


def _derive_limits(row: dict[str, Any]) -> tuple[float | None, float | None]:
    '''从名义值与公差推导上下限。

    :param row: 行数据
    :return: (下限, 上限)
    '''
    lower = row.get('tol_lower')
    upper = row.get('tol_upper')
    if lower is not None and upper is not None:
        return lower, upper
    nominal = row.get('nominal')
    tolerance = row.get('tolerance')
    if nominal is None or tolerance is None:
        return lower, upper
    text = str(tolerance).strip()
    if text.startswith('±') or text.startswith('+-'):
        half = _to_float(text[1:].lstrip('±+- '))
        if half is not None:
            return nominal - half, nominal + half
    if '/' in text:
        left, _, right = text.partition('/')
        low = _to_float(left)
        high = _to_float(right)
        if low is not None and high is not None:
            # 形如 +0.03/-0.01 时，左边是上偏差、右边是下偏差
            if left.strip().startswith('+'):
                return nominal + high, nominal + low
            return nominal + low, nominal + high
    return lower, upper


def _is_suspect(row: dict[str, Any], lower: float | None, upper: float | None) -> str:
    '''判断实测值是否离谱（与规格相差过大）。

    :param row: 行数据
    :param lower: 下限
    :param upper: 上限
    :return: 离谱原因，正常时返回空串
    '''
    measured = row.get('measured')
    if measured is None or lower is None or upper is None:
        return ''
    band = upper - lower
    if band <= 0:
        return ''
    if abs(measured - (lower + upper) / 2) > band * 10:
        return '实测值与规格相差超过 10 倍公差带，疑似录入错误'
    return ''


def import_inspection_csv(
    db: Session,
    file_path: str | Path,
    *,
    mapping: dict[str, str] | None = None,
    dry_run: bool = False,
    update_existing: bool = False,
    source: str = 'import',
) -> ImportReport:
    '''导入检验数据 CSV。

    :param db: 数据库会话
    :param file_path: CSV 文件路径
    :param mapping: 额外的表头映射（用户列名 -> 内部字段）
    :param dry_run: 只出报告不落库
    :param update_existing: 批次已存在时是否追加检验项，默认跳过
    :param source: 数据来源标记
    :return: 导入报告
    :raises ValueError: 文件不存在或缺少必要列
    '''
    from app.services.quality.spc import judge_item

    path = Path(file_path)
    if not path.exists():
        raise ValueError(f'文件不存在：{path}')

    extra = {k: v for k, v in (mapping or {}).items()}
    report = ImportReport()
    rows_by_code: dict[str, list[dict[str, Any]]] = {}

    with path.open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        headers = reader.fieldnames or []
        column_map: dict[str, str] = {}
        for header in headers:
            field_name = normalize_header(header)
            if not field_name and header in extra:
                field_name = extra[header]
            if field_name:
                column_map[header] = field_name
        if 'characteristic' not in column_map.values():
            raise ValueError('CSV 缺少必要列：检验特性')
        if 'measured' not in column_map.values():
            raise ValueError('CSV 缺少必要列：实测值')

        for index, raw_row in enumerate(reader, start=2):
            report.total_rows += 1
            row: dict[str, Any] = {}
            for header, value in raw_row.items():
                field_name = column_map.get(header or '')
                if not field_name:
                    continue
                row[field_name] = value

            characteristic = (row.get('characteristic') or '').strip()
            if not characteristic:
                report.skipped_rows += 1
                report.add_issue(index, 'characteristic', '', '检验特性为空，该行被跳过', 'error')
                continue

            measured_raw = (row.get('measured') or '').strip()
            measured = _to_float(measured_raw)
            if measured is None and measured_raw:
                report.add_issue(index, 'measured', measured_raw, '实测值不是数字，已置空并标记为待判定', 'error')
            nominal = _to_float(row.get('nominal') or '')
            tolerance = _to_float(row.get('tolerance') or '') if row.get('tolerance') else None
            if row.get('tolerance') and tolerance is None:
                tolerance = None
            row['nominal'] = nominal
            row['tolerance'] = tolerance
            row['measured'] = measured
            row['tol_lower'] = _to_float(row.get('tol_lower') or '')
            row['tol_upper'] = _to_float(row.get('tol_upper') or '')
            lower, upper = _derive_limits(row)
            if lower is not None and upper is not None and lower > upper:
                report.add_issue(index, 'tol_lower', str(lower), '下限大于上限，已自动交换', 'error')
                lower, upper = upper, lower
            row['tol_lower'] = lower
            row['tol_upper'] = upper

            suspect = _is_suspect(row, lower, upper)
            if suspect:
                report.skipped_rows += 1
                report.add_issue(index, 'measured', str(measured), suspect, 'error')
                continue

            code = (row.get('code') or '').strip()
            if not code:
                code = f"IMP-{(row.get('batch_no') or row.get('line') or 'X')}-{index:05d}"
                report.add_issue(index, 'code', '', f'检验单号为空，已合成 {code}', 'warn')

            judgment = judge_item(measured, nominal, lower, upper)
            level = (row.get('defect_level') or '').strip()
            if level:
                report.severity_counts[level] = report.severity_counts.get(level, 0) + 1
            row['_judgment'] = judgment
            row['_ordinal'] = len(rows_by_code.get(code, []))
            rows_by_code.setdefault(code, []).append(row)

    from sqlalchemy import select

    for code, items in rows_by_code.items():
        existing = db.scalar(select(Inspection).where(Inspection.code == code))
        if existing is not None:
            reason = '检验单号已存在，已跳过' if not update_existing else '检验单号已存在，追加检验项'
            report.add_issue(0, 'code', code, reason, 'warn')
            if not update_existing or dry_run:
                continue
            inspection = existing
            report.updated_batches += 1
        else:
            head = items[0]
            inspection = Inspection(
                code=code,
                product=(head.get('product') or '').strip(),
                product_no=(head.get('product_no') or '').strip(),
                line=(head.get('line') or '').strip(),
                batch_no=(head.get('batch_no') or '').strip(),
                quantity=int(_to_float(head.get('quantity') or '') or 0),
                operator=(head.get('operator') or '').strip(),
                source=source,
                note='真实数据导入',
            )
            db.add(inspection)
            db.flush()
            report.imported_batches += 1

        for row in items:
            db.add(
                InspectionItem(
                    inspection_id=inspection.id,
                    ordinal=int(row['_ordinal']),
                    characteristic=(row.get('characteristic') or '').strip(),
                    nominal=row.get('nominal'),
                    tol_lower=row.get('tol_lower'),
                    tol_upper=row.get('tol_upper'),
                    measured=row.get('measured'),
                    unit=_normalize_unit(row.get('unit') or ''),
                    judgment=row['_judgment'],
                    defect_type=(row.get('defect_type') or '').strip(),
                    defect_level=(row.get('defect_level') or '').strip(),
                    note=(row.get('note') or '').strip(),
                )
            )
            report.imported_items += 1
        report.batch_codes.append(code)

    if not dry_run:
        db.commit()
    logger.info(
        '检验数据导入完成：批次 %s，行 %s，问题 %s',
        report.imported_batches, report.imported_items, len(report.issues),
    )
    return report
