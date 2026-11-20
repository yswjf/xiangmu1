'''初始化演示数据：管理员账号、知识库文档、评测用例、检验批次。

用法：
    python scripts/seed.py --all
    python scripts/seed.py --kb
    python scripts/seed.py --inspections
    python scripts/seed.py --eval
    python scripts/seed.py --eval-run
'''
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.core.logging import get_logger, setup_logging
from app.core.security import hash_password
from app.db.models import Document, EvalCase, Inspection, InspectionItem, KnowledgeBase, User
from app.db.session import SessionLocal, init_db

logger = get_logger(__name__)

FRONT_MATTER_RE = re.compile(r'^---\s*\n(.*?)\n---\s*\n', re.S)


def data_root() -> Path:
    '''定位数据目录：优先使用配置的 data_dir，其次回退到仓库 data 目录。'''
    candidates = [Path(settings.data_dir), Path(__file__).resolve().parents[2] / 'data']
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[-1]


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    '''解析 YAML front-matter，返回 (元数据, 正文)。

    :param text: 原始文本
    :return: 元数据字典与正文
    '''
    match = FRONT_MATTER_RE.match(text)
    if not match:
        return {}, text
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ':' not in line or line.strip().startswith('#'):
            continue
        key, _, value = line.partition(':')
        meta[key.strip()] = value.strip().strip('"\'')
    return meta, text[match.end() :]


def ensure_admin(db) -> None:
    '''创建默认管理员账号。'''
    username = settings.bootstrap_admin_username
    exists = db.scalar(select(User).where(User.username == username))
    if exists:
        logger.info('管理员账号 %s 已存在，跳过', username)
        return
    user = User(
        username=username,
        password_hash=hash_password(settings.bootstrap_admin_password),
        role='admin',
        full_name='系统管理员',
    )
    db.add(user)
    db.commit()
    logger.info('已创建管理员账号 %s', username)


def resolve_doc_path(root: Path, file_name: str) -> Path | None:
    '''定位知识库文件，兼容多种路径写法。

    :param root: 知识库根目录
    :param file_name: 索引中记录的文件名
    :return: 命中的文件路径，都不存在时返回 None
    '''
    raw = Path(file_name)
    candidates = [
        root / raw,
        root.parent / raw,
        root / raw.name,
        Path(settings.data_dir) / raw,
        Path(settings.data_dir).parent / raw,
    ]
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


def seed_knowledge_base(db) -> int:
    '''导入知识库文档并建立向量索引。

    :param db: 数据库会话
    :return: 导入的文档数量
    '''
    from app.services.ingest import ingest_document

    root = data_root() / 'knowledge_base'
    index_file = root / 'index.json'
    if not index_file.exists():
        logger.warning('未找到知识库索引文件 %s，跳过', index_file)
        return 0

    entries = json.loads(index_file.read_text(encoding='utf-8'))
    kb_cache: dict[str, KnowledgeBase] = {}
    count = 0
    for entry in entries:
        kb_name = entry.get('kb') or '默认知识库'
        kb = kb_cache.get(kb_name)
        if kb is None:
            kb = db.scalar(select(KnowledgeBase).where(KnowledgeBase.name == kb_name))
            if kb is None:
                kb = KnowledgeBase(
                    name=kb_name,
                    description=f'{kb_name}（随项目分发的示例规范与作业指引）',
                    domain=entry.get('domain') or '机加工',
                )
                db.add(kb)
                db.flush()
            kb_cache[kb_name] = kb

        path = resolve_doc_path(root, entry['file'])
        if path is None:
            logger.warning('知识库文件缺失：%s', entry.get('file'))
            continue
        raw = path.read_text(encoding='utf-8')
        meta, body = parse_front_matter(raw)
        document = Document(
            kb_id=kb.id,
            title=meta.get('title') or entry.get('title') or path.stem,
            filename=path.name,
            source_type='markdown',
            doc_no=meta.get('doc_no') or entry.get('doc_no') or '',
            version=meta.get('version') or entry.get('version') or '',
            status='pending',
            raw_text=body,
        )
        db.add(document)
        db.commit()
        db.refresh(document)
        try:
            chunks = ingest_document(db, document.id)
            logger.info('已导入文档 %s（%s 个分块）', document.title, chunks)
            count += 1
        except Exception as exc:  # noqa: BLE001
            logger.error('文档导入失败 %s：%s', document.title, exc)
    return count


def seed_eval_cases(db) -> int:
    '''导入 RAG 评测用例。

    :param db: 数据库会话
    :return: 导入的用例数量
    '''
    path = data_root() / 'samples' / 'eval_cases.json'
    if not path.exists():
        logger.warning('未找到评测用例文件 %s，跳过', path)
        return 0
    cases = json.loads(path.read_text(encoding='utf-8'))
    exists = {case.question for case in db.scalars(select(EvalCase)).all()}
    count = 0
    for case in cases:
        question = (case.get('question') or '').strip()
        if not question or question in exists:
            continue
        db.add(
            EvalCase(
                question=question,
                expected_answer=case.get('expected_answer') or '',
                expected_keywords=case.get('expected_keywords') or [],
                expected_doc_ids=case.get('expected_doc_ids') or [],
                expected_kb_ids=case.get('expected_kb_ids') or [],
                category=case.get('category') or '通用',
            )
        )
        count += 1
    db.commit()
    logger.info('已导入评测用例 %s 条', count)
    return count


def _to_float(value: str) -> float | None:
    '''把 CSV 字段转为浮点数，空值返回 None。'''
    try:
        text = (value or '').strip()
        return float(text) if text else None
    except ValueError:
        return None


def seed_inspections(db) -> int:
    '''导入演示检验批次。

    :param db: 数据库会话
    :return: 导入的批次数
    '''
    from app.services.quality.spc import judge_item

    path = data_root() / 'samples' / 'inspection_sample.csv'
    if not path.exists():
        logger.warning('未找到检验样例文件 %s，跳过', path)
        return 0

    grouped: dict[str, list[dict[str, str]]] = {}
    with path.open(encoding='utf-8-sig', newline='') as handle:
        for row in csv.DictReader(handle):
            code = (row.get('code') or '').strip()
            if not code:
                continue
            grouped.setdefault(code, []).append(row)

    count = 0
    for code, rows in grouped.items():
        if db.scalar(select(Inspection).where(Inspection.code == code)):
            continue
        head = rows[0]
        inspection = Inspection(
            code=code,
            product=(head.get('product') or '').strip(),
            product_no=(head.get('product_no') or '').strip(),
            line=(head.get('line') or '').strip(),
            batch_no=(head.get('batch_no') or '').strip(),
            quantity=int(_to_float(head.get('quantity')) or 0),
            operator=(head.get('operator') or '').strip(),
            source='csv',
            note='随项目分发的演示检验数据',
            created_by='seed',
        )
        db.add(inspection)
        db.flush()
        for index, row in enumerate(rows):
            lower = _to_float(row.get('tol_lower'))
            upper = _to_float(row.get('tol_upper'))
            measured = _to_float(row.get('measured'))
            judgment = judge_item(measured, _to_float(row.get('nominal')), lower, upper)
            db.add(
                InspectionItem(
                    inspection_id=inspection.id,
                    ordinal=index,
                    characteristic=(row.get('characteristic') or '').strip(),
                    nominal=_to_float(row.get('nominal')),
                    tol_lower=lower,
                    tol_upper=upper,
                    measured=measured,
                    unit=(row.get('unit') or 'mm').strip(),
                    judgment=judgment,
                    defect_type=(row.get('defect_type') or '').strip(),
                    defect_level=(row.get('defect_level') or '').strip(),
                    note=(row.get('note') or '').strip(),
                )
            )
        db.commit()
        count += 1
    logger.info('已导入检验批次 %s 个', count)
    return count


def run_eval(db) -> None:
    '''执行一次 RAG 评测并打印指标。

    :param db: 数据库会话
    '''
    from app.services.evaluation import run_evaluation, save_eval_run

    result = run_evaluation(db)
    run = save_eval_run(db, '命令行评测', result)
    metrics = result.get('metrics', {})
    print('评测指标：')
    for key, value in metrics.items():
        print(f'  {key}: {value}')
    print(f'运行记录 ID：{run.id}')


def main() -> int:
    '''命令行入口。

    :return: 退出码
    '''
    setup_logging()
    parser = argparse.ArgumentParser(description='初始化演示数据')
    parser.add_argument('--all', action='store_true', help='导入全部数据')
    parser.add_argument('--kb', action='store_true', help='仅导入知识库')
    parser.add_argument('--inspections', action='store_true', help='仅导入检验批次')
    parser.add_argument('--eval', action='store_true', help='仅导入评测用例')
    parser.add_argument('--eval-run', action='store_true', help='执行一次 RAG 评测')
    args = parser.parse_args()

    if not any([args.all, args.kb, args.inspections, args.eval, args.eval_run]):
        args.all = True

    init_db()
    with SessionLocal() as db:
        ensure_admin(db)
        if args.all or args.kb:
            seed_knowledge_base(db)
        if args.all or args.eval:
            seed_eval_cases(db)
        if args.all or args.inspections:
            seed_inspections(db)
        if args.eval_run:
            run_eval(db)
    return 0


if __name__ == '__main__':
    sys.exit(main())
