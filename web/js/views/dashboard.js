/**
 * views/dashboard.js —— 仪表盘
 * 数据来源：GET /dashboard/overview
 * 展示：KPI 卡片（知识库/文档/分块/检验批次/合格率/NG 数）、
 *       不良类型 Top（横向条形图）、批次合格率趋势（折线图）、检验特性 CPK 概览。
 */
import { get } from '../api.js';
import {
  el, clear, toast, dataTable, emptyState, loadingCard, skeleton,
  fmtNum, fmtPct, fmtDateTime, badge, progressBar, cpkKind, toPercent,
} from '../ui.js';
import { hBarChart, lineChart, PALETTE } from '../charts.js';

/* ------------------------------------------------------------------ */
/* 数据归一化                                                          */
/* ------------------------------------------------------------------ */

/**
 * 从对象中依次尝试多个候选键名取值
 * @param {object} obj 源对象
 * @param {string[]} keys 候选键（按优先级）
 * @param {*} fallback 默认值
 */
function pick(obj, keys, fallback = undefined) {
  if (!obj || typeof obj !== 'object') return fallback;
  for (const key of keys) {
    if (obj[key] !== undefined && obj[key] !== null) return obj[key];
  }
  return fallback;
}

/** 把可能是数组或对象映射的数据统一成 [{label, value, raw}] */
function toPairs(data, labelKeys, valueKeys) {
  if (!data) return [];
  let list = data;
  if (!Array.isArray(list)) {
    if (typeof list === 'object') {
      // 形如 { "尺寸超差": 12 } 的映射
      list = Object.entries(list).map(([k, v]) => ({ [labelKeys[0]]: k, [valueKeys[0]]: v }));
    } else return [];
  }
  return list.map((item) => {
    if (Array.isArray(item)) return { label: String(item[0]), value: Number(item[1]) || 0 };
    const label = pick(item, labelKeys, '');
    const value = pick(item, valueKeys, 0);
    return { label: String(label ?? ''), value: Number(value) || 0, raw: item };
  });
}

/** 归一化 overview 响应，形成前端统一使用的结构 */
function normalizeOverview(data) {
  const ov = data && typeof data === 'object' ? data : {};
  const count = (v) => (Array.isArray(v) ? v.length : Number(v) || 0);

  const defectPairs = toPairs(
    pick(ov, ['defect_types', 'defect_top', 'top_defects', 'defects', 'ng_types'], []),
    ['name', 'type', 'defect_type', 'label'],
    ['count', 'value', 'quantity', 'num'],
  ).sort((a, b) => b.value - a.value);

  const trendRaw = pick(ov, ['batch_trend', 'trend', 'pass_rate_trend', 'batch_pass_rate', 'quality_trend'], []);
  const trendPairs = toPairs(trendRaw, ['batch_no', 'code', 'label', 'batch', 'name'], ['pass_rate', 'rate', 'yield', 'value']);
  const trend = trendPairs.map((p) => ({ ...p, rate: toPercent(p.value) }));

  const cpkRaw = pick(ov, ['characteristics', 'cpk_overview', 'cpk', 'cpk_list', 'spc_characteristics'], []);
  const cpkList = (Array.isArray(cpkRaw) ? cpkRaw : []).map((c) => ({
    characteristic: String(pick(c, ['characteristic', 'name', 'label'], '—')),
    unit: String(pick(c, ['unit'], '')),
    cpk: pick(c, ['cpk'], null),
    cp: pick(c, ['cp'], null),
    mean: pick(c, ['mean'], null),
    std: pick(c, ['std'], null),
  }));

  return {
    kbCount: count(pick(ov, ['knowledge_bases', 'kb_count', 'knowledge_base_count'], 0)),
    docCount: count(pick(ov, ['documents', 'doc_count', 'document_count'], 0)),
    chunkCount: count(pick(ov, ['chunks', 'chunk_count', 'total_chunks'], 0)),
    inspectionCount: count(pick(ov, ['inspections', 'inspection_count', 'batch_count', 'batches', 'total_inspections'], 0)),
    passRate: pick(ov, ['pass_rate', 'passRate', 'yield_rate', 'overall_pass_rate'], null),
    ngCount: count(pick(ov, ['ng', 'ng_count', 'ng_total', 'ng_items', 'defect_count', 'total_ng'], 0)),
    defectPairs,
    trend,
    cpkList,
    updatedAt: pick(ov, ['updated_at', 'generated_at'], null),
  };
}

/* ------------------------------------------------------------------ */
/* KPI 卡片                                                            */
/* ------------------------------------------------------------------ */

/**
 * 构造一个 KPI 卡片
 * @param {string} label 标签
 * @param {string|Node} value 数值
 * @param {string} kind 主题色 ok/warn/danger/info
 * @param {string} foot 底部说明
 */
function kpiCard(label, value, kind = '', foot = '') {
  return el('div', { class: `kpi ${kind}`.trim() }, [
    el('div', { class: 'kpi-label', text: label }),
    el('div', { class: 'kpi-value' }, [typeof value === 'string' || typeof value === 'number' ? String(value) : value]),
    foot ? el('div', { class: 'kpi-foot', text: foot }) : null,
  ]);
}

/* ------------------------------------------------------------------ */
/* 视图渲染                                                            */
/* ------------------------------------------------------------------ */

/**
 * 渲染仪表盘视图
 * @param {HTMLElement} container 视图容器
 */
export async function render(container) {
  clear(container);

  const head = el('div', { class: 'page-head' }, [
    el('div', {}, [
      el('div', { class: 'page-title', text: '质量运营总览' }),
      el('div', { class: 'page-sub', text: '知识库规模、检验批次合格率与过程能力一览' }),
    ]),
    el('div', { class: 'page-actions' }, [
      el('button', { class: 'btn btn-sm', type: 'button', onclick: () => load() }, '刷新'),
    ]),
  ]);
  container.appendChild(head);

  const kpiWrap = el('div', { class: 'kpi-grid' });
  const defectBox = el('div', { class: 'card-body' }, skeleton(4));
  const trendBox = el('div', { class: 'card-body' }, skeleton(4));

  container.appendChild(el('div', { class: 'stack' }, [
    kpiWrap,
    el('div', { class: 'grid cols-2' }, [
      el('div', { class: 'card' }, [
        el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '不良类型 Top' })),
        defectBox,
      ]),
      el('div', { class: 'card' }, [
        el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '批次合格率趋势' })),
        trendBox,
      ]),
    ]),
    el('div', { class: 'card' }, [
      el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '检验特性 CPK 概览' })),
      el('div', { class: 'card-body tight', id: 'cpk-table' }, skeleton(4)),
    ]),
  ]));

  /** 拉取并刷新数据 */
  async function load() {
    const cpkHost = container.querySelector('#cpk-table');
    cpkHost.replaceChildren(skeleton(4));
    try {
      const data = await get('/dashboard/overview');
      const ov = normalizeOverview(data);

      // KPI
      clear(kpiWrap);
      kpiWrap.appendChild(kpiCard('知识库', ov.kbCount, '', '个'));
      kpiWrap.appendChild(kpiCard('文档', ov.docCount, 'info', '篇'));
      kpiWrap.appendChild(kpiCard('分块', ov.chunkCount, '', '个检索单元'));
      kpiWrap.appendChild(kpiCard('检验批次', ov.inspectionCount, '', '批'));
      const rateKind = ov.passRate === null ? '' : (toPercent(ov.passRate) >= 95 ? 'ok' : (toPercent(ov.passRate) >= 85 ? 'warn' : 'danger'));
      kpiWrap.appendChild(kpiCard('总体合格率', ov.passRate === null ? '-' : fmtPct(ov.passRate), rateKind));
      kpiWrap.appendChild(kpiCard('NG 不合格项', ov.ngCount, ov.ngCount > 0 ? 'danger' : 'ok', '件'));

      // 不良类型 Top
      if (ov.defectPairs.length) {
        clear(defectBox);
        const chartBox = el('div', { class: 'chart-box' });
        defectBox.appendChild(chartBox);
        hBarChart(chartBox, {
          data: ov.defectPairs.slice(0, 8).map((d, i) => ({ label: d.label, value: d.value, color: PALETTE[i % PALETTE.length] })),
          valueFmt: (v) => `${v}`,
          labelWidth: 140,
        });
      } else {
        defectBox.replaceChildren(emptyState('暂无不良类型数据', '录入检验批次后此处将展示不良分布'));
      }

      // 合格率趋势
      if (ov.trend.length) {
        clear(trendBox);
        const chartBox = el('div', { class: 'chart-box' });
        trendBox.appendChild(chartBox);
        lineChart(chartBox, {
          series: [{ name: '合格率', points: ov.trend.map((t) => t.rate), color: PALETTE[0] }],
          xLabels: ov.trend.map((t) => t.label),
          yMin: 0,
          yMax: 100,
          yFmt: (v) => `${Number(v).toFixed(0)}%`,
          yUnit: '合格率',
        });
      } else {
        trendBox.replaceChildren(emptyState('暂无趋势数据', '需要多个检验批次才能形成趋势'));
      }

      // CPK 概览
      clear(cpkHost);
      if (!ov.cpkList.length) {
        cpkHost.appendChild(emptyState('暂无检验特性', '创建检验批次并录入实测值后自动计算 CPK'));
      } else {
        const table = dataTable({
          columns: [
            { key: 'characteristic', title: '检验特性', render: (r) => r.characteristic },
            { key: 'unit', title: '单位', render: (r) => r.unit || '-', align: 'center' },
            { key: 'mean', title: '均值', align: 'right', render: (r) => fmtNum(r.mean, 3) },
            { key: 'std', title: '标准差', align: 'right', render: (r) => fmtNum(r.std, 4) },
            { key: 'cp', title: 'CP', align: 'right', render: (r) => fmtNum(r.cp, 2) },
            {
              key: 'cpk',
              title: 'CPK',
              align: 'right',
              render: (r) => {
                const kind = cpkKind(r.cpk);
                const box = el('div', { class: 'row', style: { justifyContent: 'flex-end', gap: '8px' } });
                box.appendChild(progressBar(Math.min(Number(r.cpk) || 0, 2) / 2, kind));
                box.appendChild(el('span', { class: 'mono', style: { minWidth: '42px', textAlign: 'right' }, text: fmtNum(r.cpk, 2) }));
                return box;
              },
            },
            {
              key: 'level',
              title: '评价',
              align: 'center',
              render: (r) => {
                const n = Number(r.cpk);
                if (!Number.isFinite(n)) return badge('无规格', 'muted');
                if (n >= 1.33) return badge('能力充足', 'ok');
                if (n >= 1.0) return badge('勉强合格', 'warn');
                return badge('能力不足', 'danger');
              },
            },
          ],
          rows: ov.cpkList,
          empty: '暂无检验特性',
        });
        cpkHost.appendChild(table);
      }

      if (ov.updatedAt) {
        const sub = container.querySelector('.page-sub');
        if (sub) sub.textContent = `数据更新时间：${fmtDateTime(ov.updatedAt)}`;
      }
    } catch (err) {
      clear(kpiWrap);
      kpiWrap.appendChild(el('div', { class: 'card' }, emptyState('加载失败', err?.message || '请稍后重试')));
      defectBox.replaceChildren(emptyState('加载失败'));
      trendBox.replaceChildren(emptyState('加载失败'));
      cpkHost.replaceChildren(emptyState('加载失败'));
      toast(err?.message || '仪表盘数据加载失败', 'error');
    }
  }

  await load();
}
