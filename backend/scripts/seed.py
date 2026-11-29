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
    # 固定创建一个「质量案例库」，用于不合格品闭环沉淀的知识条目
    case_kb = db.scalar(select(KnowledgeBase).where(KnowledgeBase.name == '质量案例库'))
    if case_kb is None:
        case_kb = KnowledgeBase(
            name='质量案例库',
            description='由已关闭的不合格品单沉淀而成的真实处置案例',
            domain='质量管理',
        )
        db.add(case_kb)
        db.commit()
        db.refresh(case_kb)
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
        doc_no = meta.get('doc_no') or entry.get('doc_no') or ''
        # 幂等：同一知识库里同编号的文档已存在则跳过，避免重复导入挤占检索结果
        if doc_no:
            existed = db.scalar(
                select(Document).where(
                    Document.kb_id == kb.id, Document.doc_no == doc_no
                )
            )
            if existed is not None:
                logger.info('文档已存在，跳过：%s（%s）', doc_no, existed.title)
                continue
        document = Document(
            kb_id=kb.id,
            title=meta.get('title') or entry.get('title') or path.stem,
            filename=path.name,
            source_type='markdown',
            doc_no=doc_no,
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
    incoming = {(case.get('question') or '').strip() for case in cases}
    exists = {case.question for case in db.scalars(select(EvalCase)).all()}
    count = 0
    # 清理不再出现在评测集里的旧用例，保证集合与文件一致
    for stale in db.scalars(select(EvalCase)).all():
        if stale.question not in incoming:
            db.delete(stale)
    for case in cases:
        question = (case.get('question') or '').strip()
        if not question:
            continue
        if question in exists:
            # 幂等更新：已有用例刷新字段（新增的期望子问题、关键词等）
            stale = db.scalar(select(EvalCase).where(EvalCase.question == question))
            if stale is not None:
                stale.expected_answer = case.get('expected_answer') or ''
                stale.expected_keywords = case.get('expected_keywords') or []
                stale.expected_doc_ids = case.get('expected_doc_ids') or []
                stale.expected_kb_ids = case.get('expected_kb_ids') or []
                stale.category = case.get('category') or '通用'
                stale.answer_type = case.get('answer_type') or 'factoid'
                stale.must_include = case.get('must_include') or []
                stale.expected_subquestions = case.get('expected_subquestions') or []
                stale.turns = case.get('turns') or []
            continue
        db.add(
            EvalCase(
                question=question,
                expected_answer=case.get('expected_answer') or '',
                expected_keywords=case.get('expected_keywords') or [],
                expected_doc_ids=case.get('expected_doc_ids') or [],
                expected_kb_ids=case.get('expected_kb_ids') or [],
                category=case.get('category') or '通用',
                answer_type=case.get('answer_type') or 'factoid',
                must_include=case.get('must_include') or [],
                expected_subquestions=case.get('expected_subquestions') or [],
                turns=case.get('turns') or [],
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


def seed_ncrs(db) -> int:
    '''导入演示用不合格品单（覆盖草稿、评审中、已关闭三种状态）。

    :param db: 数据库会话
    :return: 导入的单据数
    '''
    from app.db.models import NCR
    from app.services.quality.ncr import create_ncr, transition_ncr

    if db.scalar(select(NCR).limit(1)) is not None:
        logger.info('已存在不合格品单，跳过')
        return 0

    # 关联真实的检验批次与不合格项，让影响范围分析有真实数据支撑
    inspection = None
    ng_item = None
    for candidate in db.scalars(select(Inspection).order_by(Inspection.created_at)).all():
        for item in candidate.items:
            if str(item.judgment or '').lower() == 'ng':
                inspection = candidate
                ng_item = item
                break
        if inspection is not None:
            break

    link = {}
    if inspection is not None and ng_item is not None:
        link = {
            'inspection_id': inspection.id,
            'line': inspection.line or '',
            'batch_no': inspection.batch_no or '',
            'product': inspection.product or '',
            'product_no': inspection.product_no or '',
            'characteristic': ng_item.characteristic or '',
            'quantity': inspection.quantity or 0,
            'ng_quantity': 1,
        }

    samples = [
        {
            'title': '传动轴外径超差 0.001mm',
            'product': '传动轴',
            'product_no': 'SH-2038-R2',
            'line': 'CNC-01',
            'batch_no': 'B20261120-A',
            'quantity': 200,
            'ng_quantity': 3,
            'severity': 'MA',
            'defect_type': 'DIM-01',
            'characteristic': '外径 φ50 h7',
            'phenomenon': '终检发现外径最大实测 50.026mm，超出 USL 50.025mm 共 0.001mm，判定 NG。',
            **link,
        },
        {
            'title': '端面毛刺未清除',
            'product': '法兰盘',
            'product_no': 'FL-100-A3',
            'line': 'CNC-02',
            'batch_no': 'B20261121-B',
            'quantity': 120,
            'ng_quantity': 5,
            'severity': 'MI',
            'defect_type': 'MAT-01',
            'characteristic': '端面毛刺',
            'phenomenon': '抽检 5 件端面毛刺高度 0.06mm，超过 0.05mm 判定上限。',
            'inspection_id': '',
        },
        {
            'title': '表面碰伤导致客户投诉',
            'product': '齿轮',
            'product_no': 'GR-5520',
            'line': 'CNC-03',
            'batch_no': 'B20261110-C',
            'quantity': 300,
            'ng_quantity': 2,
            'severity': 'MA',
            'defect_type': 'SUR-02',
            'characteristic': '齿面',
            'phenomenon': '客户来料投诉 2 件齿面存在碰伤划痕，深度 0.03mm。',
            'inspection_id': '',
        },
    ]

    created = 0
    for payload in samples:
        ncr = create_ncr(db, payload, actor='seed', actor_role='engineer')
        created += 1
        if ncr.title.startswith('端面毛刺'):
            transition_ncr(db, ncr.id, 'submit', note='提交评审', actor='seed', actor_role='engineer')
            transition_ncr(db, ncr.id, 'isolate', note='隔离 5 件并标识', actor='seed', actor_role='engineer')
            transition_ncr(db, ncr.id, 'start_review', note='质量部评审', actor='seed', actor_role='quality_manager')
        elif ncr.title.startswith('表面碰伤'):
            transition_ncr(db, ncr.id, 'submit', note='客户投诉开单', actor='seed', actor_role='engineer')
            transition_ncr(db, ncr.id, 'isolate', note='隔离同批次 2 件', actor='seed', actor_role='engineer')
            transition_ncr(db, ncr.id, 'start_review', note='组织评审', actor='seed', actor_role='quality_manager')
            transition_ncr(
                db,
                ncr.id,
                'decide',
                note='返修并 100% 复检',
                actor='seed',
                actor_role='quality_manager',
                extra={'disposition': 'repair', 'root_cause': '转运过程磕碰，工装防护缺失'},
            )
            transition_ncr(db, ncr.id, 'start_verification', note='返修完成，进入验证', actor='seed', actor_role='engineer')
            transition_ncr(db, ncr.id, 'close', note='复检合格，关闭', actor='seed', actor_role='quality_manager')

    logger.info('已导入不合格品单 %s 张', created)
    return created


def seed_alerts(db) -> int:
    """按统计规则扫描检验数据生成质量预警。

    :param db: 数据库会话
    :return: 新增告警数
    """
    from app.services.quality.alert_service import scan_alerts

    result = scan_alerts(db, lookback_days=3650)
    logger.info('已生成质量预警 %s 条', result.get('created', 0))
    return int(result.get('created', 0))


def run_eval(db) -> None:
    '''执行一次 RAG 评测并打印指标。

    :param db: 数据库会话
    '''
    from app.services.evaluation import run_evaluation, save_eval_run

    result = run_evaluation(db, chains=('legacy', 'agent'))
    run = save_eval_run(db, '命令行评测', result)
    metrics = result.get('metrics', {})
    print('评测指标（主链路 agent）：')
    for key, value in metrics.items():
        print(f'  {key}: {value}')

    by_chain = result.get('metrics_by_chain') or {}
    if len(by_chain) > 1:
        print('\n新旧链路对照：')
        keys = ('hit_at_k', 'recall', 'mrr', 'key_fact_recall',
                'subquestion_coverage', 'numeric_groundedness', 'citation_coverage')
        header = '指标'.ljust(24) + ''.join(name.ljust(14) for name in by_chain)
        print(header)
        for key in keys:
            row = key.ljust(24)
            for name in by_chain:
                row += str(by_chain[name].get(key, '-')).ljust(14)
            print(row)

    gates = result.get('gates') or []
    if gates:
        print('\n回归门禁：')
        for gate in gates:
            status = 'PASS' if gate.get('passed') else ('SKIP' if gate.get('passed') is None else 'FAIL')
            note = f"（{gate.get('note')}）" if gate.get('note') else ''
            print(f"  [{status}] {gate.get('gate')} {gate.get('metric')}: "
                  f"{gate.get('value')} {gate.get('cmp')} {gate.get('threshold')} {note}")
    print(f'\n运行记录 ID：{run.id}')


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
    parser.add_argument('--ncr', action='store_true', help='仅导入不合格品单')
    parser.add_argument('--alerts', action='store_true', help='仅扫描并生成质量预警')
    parser.add_argument('--eval-run', action='store_true', help='执行一次 RAG 评测')
    args = parser.parse_args()

    if not any([args.all, args.kb, args.inspections, args.eval, args.ncr, args.alerts, args.eval_run]):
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
        if args.all or args.ncr:
            seed_ncrs(db)
        if args.all or args.alerts:
            seed_alerts(db)
        if args.eval_run:
            run_eval(db)
    return 0


if __name__ == '__main__':
    sys.exit(main())
