'''高仿真检验数据生成器。

用途：为演示与评测提供规模足够、且带有真实工艺特征的数据集。
- 五类工艺特征：稳定受控、刀具磨损漂移、突发偏移、周期性波动、来料问题批量不良
- 关键尺寸按 9 点法输出多个测点，使控制图与过程能力可计算
- 不良类型与严重度严格按 HB-001 的分级规则生成
- 用法：python data/generate_dataset.py --batches 15 --seed 20260101
'''
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

#: 检验特性定义：名称、名义值、下限、上限、单位、缺陷码、每批测点数、量具分辨率
CHARACTERISTICS: dict[str, dict] = {
    '外径 φ50 h7': {'nominal': 50.0, 'lower': 50.000, 'upper': 50.025, 'unit': 'mm',
                     'defect': 'DIM-01', 'points': 9, 'gauge': 0.001},
    '总长 120±0.10': {'nominal': 120.0, 'lower': 119.900, 'upper': 120.100, 'unit': 'mm',
                      'defect': 'DIM-01', 'points': 9, 'gauge': 0.001},
    '台阶长 35': {'nominal': 35.0, 'lower': 34.950, 'upper': 35.050, 'unit': 'mm',
                  'defect': 'DIM-01', 'points': 5, 'gauge': 0.001},
    '圆跳动': {'nominal': 0.0, 'lower': 0.0, 'upper': 0.050, 'unit': 'mm',
               'defect': 'DIM-02', 'points': 5, 'gauge': 0.001},
    '外圆 Ra': {'nominal': 1.6, 'lower': 0.0, 'upper': 1.6, 'unit': 'μm',
                'defect': 'FIN-01', 'points': 5, 'gauge': 0.1},
    '端面毛刺高度': {'nominal': 0.0, 'lower': 0.0, 'upper': 0.050, 'unit': 'mm',
                     'defect': 'SUR-03', 'points': 5, 'gauge': 0.001},
    '孔径 φ25 H7': {'nominal': 25.0, 'lower': 25.000, 'upper': 25.021, 'unit': 'mm',
                    'defect': 'DIM-01', 'points': 9, 'gauge': 0.001},
    '硬度 HRC': {'nominal': 58.0, 'lower': 56.0, 'upper': 62.0, 'unit': 'HRC',
                 'defect': 'MAT-04', 'points': 5, 'gauge': 1},
}

#: 产品族：每个产品覆盖若干检验特性
PRODUCTS: list[dict] = [
    {'name': '传动轴', 'no': 'SH-2038-R2', 'line': 'CNC-01', 'quantity': 200,
     'chars': ['外径 φ50 h7', '总长 120±0.10', '台阶长 35', '圆跳动', '外圆 Ra', '端面毛刺高度']},
    {'name': '法兰盘', 'no': 'FL-100-A3', 'line': 'CNC-02', 'quantity': 240,
     'chars': ['孔径 φ25 H7', '外径 φ50 h7', '圆跳动', '端面毛刺高度', '外圆 Ra']},
    {'name': '齿轮', 'no': 'GR-5520', 'line': 'CNC-03', 'quantity': 260,
     'chars': ['外径 φ50 h7', '总长 120±0.10', '台阶长 35', '硬度 HRC', '外圆 Ra']},
]

#: 五类工艺特征
SCENARIOS: list[dict] = [
    {'id': 'stable', 'name': '稳定受控', 'desc': '过程受控，CPK 充足，不应触发预警'},
    {'id': 'wear_drift', 'name': '刀具磨损漂移', 'desc': '均值随批次单调漂移，末段越过上限'},
    {'id': 'sudden_shift', 'name': '突发偏移', 'desc': '某一批均值阶跃跳变后回稳'},
    {'id': 'cyclic', 'name': '周期性波动', 'desc': '均值按正弦周期波动'},
    {'id': 'material_issue', 'name': '来料问题', 'desc': '连续多批同一特性整批超差'},
]

CSV_COLUMNS = ['code', 'product', 'product_no', 'line', 'batch_no', 'quantity', 'operator',
                'characteristic', 'nominal', 'tol_lower', 'tol_upper', 'measured', 'unit',
                'defect_type', 'defect_level', 'note']


def classify_defect(spec: dict, measured: float) -> tuple[str, str]:
    '''按 HB-001 的分级规则判定缺陷类型与严重度。

    :param spec: 特性定义
    :param measured: 实测值
    :return: (缺陷代码, 严重度)
    '''
    lower = float(spec['lower'])
    upper = float(spec['upper'])
    band = upper - lower
    defect = spec['defect']
    if lower <= measured <= upper:
        return '', ''
    if defect == 'DIM-01':
        exceed = upper - measured if measured > upper else measured - lower
        level = 'MA' if exceed <= band * 0.10 else 'CR'
    elif defect == 'DIM-02':
        level = 'MA' if (measured - upper) <= 0.02 else 'CR'
    elif defect == 'FIN-01':
        ratio = (measured - upper) / upper if upper else 0.0
        level = 'MI' if ratio <= 0.25 else 'MA'
    elif defect == 'SUR-03':
        level = 'MA'
    else:
        level = 'MA'
    return defect, level


def _quantize(value: float, step: float) -> float:
    '''按量具分辨率量化读数。'''
    if step <= 0:
        return round(value, 4)
    return round(round(value / step) * step, 4)


def _offset_for(scenario: str, index: int, total: int, band: float, rng: random.Random) -> float:
    '''按工艺特征给出该批次的均值偏移。'''
    if scenario == 'stable':
        return 0.0
    if scenario == 'wear_drift':
        return band * 0.75 * (index / max(1, total - 1))
    if scenario == 'sudden_shift':
        return band * 0.45 if index == total // 2 else 0.0
    if scenario == 'cyclic':
        return band * 0.30 * math.sin(2 * math.pi * index / 6.0)
    if scenario == 'material_issue':
        return band * 0.60 if index >= total - 3 else 0.0
    return 0.0


def generate_batches(batches: int, seed: int) -> list[dict]:
    '''生成检验批次。

    :param batches: 批次数
    :param seed: 随机种子
    :return: 批次列表，每项含 code、scenario 与 rows
    '''
    # 按场景分块，同一块内使用同一产品：跨批规则（CPK 聚合、连续超差、
    # 合格率突降）都要求同一特性在连续批次上可比。
    block_size = max(2, batches // 5)
    blocks = [('stable', block_size), ('wear_drift', block_size), ('sudden_shift', block_size),
              ('cyclic', block_size), ('material_issue', block_size)]
    plan: list[str] = []
    block_index = 0
    while len(plan) < batches:
        scenario, size = blocks[block_index % len(blocks)]
        plan.extend([scenario] * size)
        block_index += 1
    plan = plan[:batches]

    start = date(2026, 3, 2)
    result: list[dict] = []
    for index in range(batches):
        rng = random.Random(f'{seed}:{index}')
        product = PRODUCTS[(index // max(1, block_size)) % len(PRODUCTS)]
        scenario = plan[index]
        code = f'QC-{start + timedelta(days=index):%y%m%d}-{(index % len(PRODUCTS)) + 1:02d}'
        batch_no = f'B{start + timedelta(days=index):%Y%m%d}-{chr(65 + index % 6)}'
        operator = f'OP{118 + (index % 4) * 17}'
        rows: list[dict] = []
        for char_index, char_name in enumerate(product['chars']):
            spec = CHARACTERISTICS[char_name]
            band = float(spec['upper']) - float(spec['lower'])
            offset = _offset_for(scenario, index, batches, band, rng)
            # 稳定度：稳定受控时 CPK 约 1.5，越界时离散度放大
            sigma = band / 9.0 if scenario != 'material_issue' else band / 3.0
            points = int(spec['points'])
            # 过程中心取公差带中值：名义值常在公差带边界（如 φ50 h7 的名义值即下限、
            # 毛刺与粗糙度是单边特性），以名义值为中心会让约一半读数落到规格外。
            center = (float(spec['lower']) + float(spec['upper'])) / 2.0
            for point in range(points):
                noise = rng.gauss(0.0, sigma)
                raw = center + offset + noise
                if scenario in {'stable', 'cyclic'}:
                    # 受控与周期波动场景保持在规格内（波动幅度已在 offset 里体现）
                    raw = min(max(raw, float(spec['lower'])), float(spec['upper']))
                measured = _quantize(raw, float(spec['gauge']))
                defect, level = classify_defect(spec, measured)
                rows.append(
                    {
                        'code': code,
                        'product': product['name'],
                        'product_no': product['no'],
                        'line': product['line'],
                        'batch_no': batch_no,
                        'quantity': product['quantity'],
                        'operator': operator,
                        'characteristic': char_name,
                        'nominal': spec['nominal'],
                        'tol_lower': spec['lower'],
                        'tol_upper': spec['upper'],
                        'measured': measured,
                        'unit': spec['unit'],
                        'defect_type': defect,
                        'defect_level': level,
                        'note': f'{points}点法 第{point + 1}点' if points >= 9 else f'{points}点抽检 第{point + 1}点',
                    }
                )
        result.append({'code': code, 'scenario': scenario, 'product': product['name'], 'rows': rows})
    return result


def write_csv(batches: list[dict], path: Path) -> int:
    '''写出检验数据 CSV。

    :param batches: 批次列表
    :param path: 输出路径
    :return: 数据行数
    '''
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for batch in batches:
            for row in batch['rows']:
                writer.writerow(row)
                count += 1
    return count


def write_scenarios(path: Path, seed: int, batches: int) -> None:
    '''写出场景说明文件。'''
    payload = {
        'seed': seed,
        'batches': batches,
        'scenarios': SCENARIOS,
        'characteristics': {
            name: {k: v for k, v in spec.items() if k in ('nominal', 'lower', 'upper', 'unit', 'defect', 'points')}
            for name, spec in CHARACTERISTICS.items()
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')


def main() -> int:
    '''命令行入口。'''
    parser = argparse.ArgumentParser(description='生成高仿真检验数据')
    parser.add_argument('--batches', type=int, default=15)
    parser.add_argument('--seed', type=int, default=20260101)
    parser.add_argument('--out', default=str(Path(__file__).parent / 'samples' / 'inspection_sample.csv'))
    parser.add_argument('--scenarios-out', default=str(Path(__file__).parent / 'samples' / 'process_scenarios.json'))
    args = parser.parse_args()

    batches = generate_batches(args.batches, args.seed)
    rows = write_csv(batches, Path(args.out))
    write_scenarios(Path(args.scenarios_out), args.seed, args.batches)

    ng = sum(1 for b in batches for r in b['rows'] if r['defect_type'])
    print(f'已生成 {len(batches)} 个批次 / {rows} 行检验数据，其中不合格 {ng} 行（{ng / max(1, rows) * 100:.1f}%）')
    for batch in batches:
        bad = sum(1 for r in batch['rows'] if r['defect_type'])
        print(f'  {batch["code"]}  场景={batch["scenario"]:<14} 不合格 {bad} 行')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
