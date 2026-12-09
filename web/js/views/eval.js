/**
 * views/eval.js —— 评测看板
 * 接口：/eval/run（POST）、/eval/runs（GET）、/eval/runs/{id}（GET）、/eval/cases（GET）
 * 功能：触发评测、展示指标卡片（Recall@k / Hit Rate / MRR / 关键词覆盖率 / 平均耗时）、
 *       明细表（每条用例的命中情况、召回文档、生成答案片段）、历史评测运行列表。
 */
import { get, post } from '../api.js';
import {
  el, clear, toast, dataTable, emptyState, skeleton,
  badge, fmtNum, fmtDateTime, truncate,
} from '../ui.js';

/**
 * 从指标字典中按候选键名取值
 * @param {object} metrics 指标字典
 * @param {string[]} keys 候选键
 * @param {*} fallback 默认值
 */
function pickMetric(metrics, keys, fallback = null) {
  if (!metrics || typeof metrics !== 'object') return fallback;
  for (const key of keys) {
    if (metrics[key] !== undefined && metrics[key] !== null) return metrics[key];
  }
  return fallback;
}

/** 把 0~1 的比例统一为百分比展示 */
function pctText(value) {
  // null / undefined 表示该指标本次不适用（未测量），显示 '-' 而不是 0%
  if (value === null || value === undefined || value === '') return '-';
  const n = Number(value);
  if (!Number.isFinite(n)) return '-';
  return `${(n <= 1 ? n * 100 : n).toFixed(1)}%`;
}

/**
 * 渲染评测看板视图
 * @param {HTMLElement} container 视图容器
 */
export async function render(container) {
  clear(container);

  let runs = [];
  let cases = [];

  /* ---------------- 页面头 ---------------- */
  const runBtn = el('button', { class: 'btn btn-sm btn-primary', type: 'button' }, '运行评测');
  container.appendChild(el('div', { class: 'page-head' }, [
    el('div', {}, [
      el('div', { class: 'page-title', text: '评测看板' }),
      el('div', { class: 'page-sub', text: '对检索增强问答链路做端到端评测，跟踪 Recall@k / Hit Rate / MRR 等指标' }),
    ]),
    el('div', { class: 'page-actions' }, [runBtn]),
  ]));

  /* ---------------- 指标卡片区 ---------------- */
  const metricsBox = el('div', { class: 'kpi-grid', style: { marginBottom: '16px' } });
  const byTypeBox = el('div');
  const detailCard = el('div', { class: 'card' });
  const historyCard = el('div', { class: 'card', style: { marginTop: '16px' } });

  container.appendChild(el('div', { class: 'stack' }, [
    metricsBox,
    byTypeBox,
    detailCard,
    historyCard,
  ]));

  /* ---------------- 指标渲染 ---------------- */

  /**
   * 渲染指标卡片
   * @param {object} metrics 指标字典
   */
  function renderMetrics(metrics, byType, gates, metricsByChain) {
    clear(metricsBox);
    clear(byTypeBox);
    const recall = pickMetric(metrics, ['recall_at_k', 'recall@k', 'recall', 'recall_at_5', 'recall_at_10']);
    const hitRate = pickMetric(metrics, ['hit_at_k', 'hit_rate', 'hitRate', 'hit', 'accuracy']);
    const mrr = pickMetric(metrics, ['mrr', 'MRR', 'mean_reciprocal_rank']);
    const coverage = pickMetric(metrics, ['keyword_coverage', 'keywordCoverage', 'coverage', 'keyword_hit_rate']);
    const faithfulness = pickMetric(metrics, ['faithfulness', 'faithful_rate', 'citation_valid_rate']);
    const citationCoverage = pickMetric(metrics, ['citation_coverage', 'citationCoverage']);
    const latency = pickMetric(metrics, ['avg_latency_ms', 'avg_elapsed_ms', 'avg_latency', 'latency_ms', 'avg_duration_ms']);
    const keyFactRecall = pickMetric(metrics, ['key_fact_recall', 'keyFactRecall', 'fact_recall']);
    const subquestionCoverage = pickMetric(metrics, ['subquestion_coverage', 'subquestionCoverage']);
    const total = pickMetric(metrics, ['total', 'count', 'cases', 'total_cases']);

    const cards = [
      { label: 'Recall@k', value: pctText(recall), kind: 'info', foot: '期望文档被召回比例' },
      { label: 'Hit Rate', value: pctText(hitRate), kind: 'ok', foot: '至少命中一条的用例比例' },
      { label: 'MRR', value: fmtNum(mrr, 3), kind: '', foot: '倒数排名平均' },
      { label: '关键词覆盖率', value: pctText(coverage), kind: 'warn', foot: '期望关键词被回答覆盖比例' },
      { label: '引用标注有效率', value: pctText(faithfulness), kind: 'ok', foot: '回答用 [Sn] 标注了检索片段' },
      { label: '引用编号有效率', value: pctText(citationCoverage), kind: '', foot: '回答中的引用编号指向真实召回' },
      { label: '要点召回率', value: pctText(keyFactRecall), kind: 'info', foot: '答案侧：期望要点是否出现' },
      { label: '子问题覆盖率', value: pctText(subquestionCoverage), kind: 'ok', foot: '答案侧：每个子问题都被作答' },
      { label: '平均耗时', value: latency === null ? '-' : `${fmtNum(latency, 0)} ms`, kind: '', foot: '单条用例端到端' },
    ];
    cards.forEach((c) => {
      metricsBox.appendChild(el('div', { class: `kpi ${c.kind}`.trim() }, [
        el('div', { class: 'kpi-label', text: c.label }),
        el('div', { class: 'kpi-value', text: c.value }),
        el('div', { class: 'kpi-foot', text: c.foot }),
      ]));
    });
    if (total !== null) {
      metricsBox.appendChild(el('div', { class: 'kpi' }, [
        el('div', { class: 'kpi-label', text: '评测用例数' }),
        el('div', { class: 'kpi-value', text: String(total) }),
        el('div', { class: 'kpi-foot', text: '本次参与评测的用例' }),
      ]));
    }
    const byTypeTable = renderByType(byType);
    if (byTypeTable) byTypeBox.appendChild(byTypeTable);
    const gatesBox = renderGates(gates);
    if (gatesBox) byTypeBox.appendChild(gatesBox);
    const compareBox = renderChainCompare(metricsByChain);
    if (compareBox) byTypeBox.appendChild(compareBox);
  }

  /**
   * 渲染按问法分组的指标表
   * @param {object} byType 分组指标
   * @returns {HTMLElement|null} 表格节点
   */
  function renderByType(byType) {
    if (!byType || typeof byType !== 'object' || !Object.keys(byType).length) return null;
    const LABELS = {
      factoid: '事实型',
      colloquial: '口语型',
      multi_part: '多部件型',
      boundary: '边界型',
      followup: '多轮追问型',
    };
    const KINDS = {
      factoid: 'muted',
      colloquial: 'info',
      multi_part: 'primary',
      boundary: 'warn',
      followup: 'purple',
    };
    const rows = Object.entries(byType).map(([type, item]) => ({
      type,
      count: item.count || 0,
      hit: item.hit_at_k,
      recall: item.recall,
      mrr: item.mrr,
      fact: item.key_fact_recall,
    }));
    return el('div', { class: 'card', style: { marginTop: '16px' } }, [
      el('div', { class: 'card-head' }, [
        el('div', { class: 'card-title', text: '按问法分组' }),
        el('div', { class: 'muted', style: { fontSize: '12px' }, text: '看口语型、多轮型是否明显弱于事实型' }),
      ]),
      el('div', { class: 'card-body' }, [
        dataTable({
          columns: [
            { key: 'type', title: '问法', render: (row) => badge(LABELS[row.type] || row.type, KINDS[row.type] || 'muted') },
            { key: 'count', title: '条数', align: 'right', render: (row) => String(row.count) },
            { key: 'hit', title: 'Hit@K', align: 'right', render: (row) => pctText(row.hit) },
            { key: 'recall', title: 'Recall', align: 'right', render: (row) => pctText(row.recall) },
            { key: 'mrr', title: 'MRR', align: 'right', render: (row) => fmtNum(row.mrr, 3) },
            { key: 'fact', title: '要点召回率', align: 'right', render: (row) => pctText(row.fact) },
          ],
          rows,
          empty: '暂无分组数据',
        }),
      ]),
    ]);
  }

  /**
   * 渲染回归门禁结果
   * @param {Array} gates 门禁列表
   * @returns {HTMLElement|null} 节点
   */
  function renderGates(gates) {
    if (!Array.isArray(gates) || !gates.length) return null;
    const rows = gates.map((gate) => {
      const passed = gate.passed;
      const kind = passed === true ? 'ok' : (passed === null ? 'muted' : 'danger');
      const label = passed === true ? 'PASS' : (passed === null ? 'SKIP' : 'FAIL');
      return el('div', { class: 'spc-row' }, [
        badge(label, kind),
        el('span', { class: 'cap-label', text: gate.gate || '' }),
        el('span', { class: 'cap-value', text: `${gate.metric || ''} = ${gate.value ?? '-'}（要求 ${gate.cmp || ''} ${gate.threshold ?? '-'}）` }),
        el('span', { class: 'cap-value', text: gate.note || gate.desc || '' }),
      ]);
    });
    const failed = gates.filter((g) => g.passed === false).length;
    return el('div', { class: 'card', style: { marginTop: '16px' } }, [
      el('div', { class: 'card-head' }, [
        el('div', { class: 'card-title', text: '回归门禁' }),
        el('div', { class: 'muted', style: { fontSize: '12px' }, text: failed ? `有 ${failed} 条未通过` : '全部通过' }),
      ]),
      el('div', { class: 'card-body' }, rows),
    ]);
  }

  /**
   * 渲染新旧链路对照表
   * @param {object} metricsByChain 各链路指标
   * @returns {HTMLElement|null} 节点
   */
  function renderChainCompare(metricsByChain) {
    if (!metricsByChain || typeof metricsByChain !== 'object') return null;
    const names = Object.keys(metricsByChain);
    if (names.length < 2) return null;
    const KEYS = [
      ['hit_at_k', 'Hit@K'], ['recall', 'Recall'], ['mrr', 'MRR'],
      ['key_fact_recall', '要点召回率'], ['subquestion_coverage', '子问题覆盖率'],
      ['numeric_groundedness', '数值接地性'], ['citation_coverage', '引用有效率'],
    ];
    const rows = KEYS.map(([key, label]) => {
      const row = { label };
      names.forEach((name) => { row[name] = metricsByChain[name] ? metricsByChain[name][key] : null; });
      return row;
    });
    return el('div', { class: 'card', style: { marginTop: '16px' } }, [
      el('div', { class: 'card-head' }, [
        el('div', { class: 'card-title', text: '新旧链路对照' }),
        el('div', { class: 'muted', style: { fontSize: '12px' }, text: 'legacy 原始单轮检索问答 vs agent 智能体' }),
      ]),
      el('div', { class: 'card-body' }, [
        dataTable({
          columns: [
            { key: 'label', title: '指标' },
            ...names.map((name) => ({
              key: name,
              title: name === 'legacy' ? '原始链路' : '智能体',
              align: 'right',
              render: (row) => (row[name] === null || row[name] === undefined ? '-' : fmtNum(row[name], 3)),
            })),
          ],
          rows,
          empty: '暂无对照数据',
        }),
      ]),
    ]);
  }

  /* ---------------- 明细渲染 ---------------- */

  /**
   * 渲染评测明细表
   * @param {Array} details 明细数组
   */
  function renderDetails(details) {
    clear(detailCard);
    detailCard.appendChild(el('div', { class: 'card-head' }, [
      el('div', { class: 'card-title', text: `评测明细（${details.length}）` }),
    ]));

    if (!details.length) {
      detailCard.appendChild(el('div', { class: 'card-body' }, emptyState('暂无评测明细', '点击右上角「运行评测」生成')));
      return;
    }

    const table = dataTable({
      columns: [
        {
          key: 'question',
          title: '评测问题',
          render: (r) => {
            const box = el('div');
            box.appendChild(el('div', { class: 'ellipsis', style: { maxWidth: '320px' }, text: r.question || '-' }));
            if (r.category) box.appendChild(el('div', { class: 'tag-inline', text: r.category }));
            return box;
          },
        },
        {
          key: 'hit',
          title: '命中',
          align: 'center',
          render: (r) => {
            const hit = r.hit ?? r.hit_flag ?? r.is_hit ?? r.success;
            if (hit === true) return badge('命中', 'ok');
            if (hit === false) return badge('未命中', 'danger');
            return badge('-', 'muted');
          },
        },
        {
          key: 'recalled',
          title: '召回文档',
          render: (r) => {
            const docs = r.recalled_docs || r.recall_docs || r.retrieved_docs || r.documents || [];
            if (Array.isArray(docs) && docs.length) {
              return el('div', {}, docs.slice(0, 4).map((d) => el('div', { class: 'tag-inline', text: typeof d === 'string' ? d : (d.title || d.doc_title || d.id || '-') })));
            }
            return el('span', { class: 'muted', text: '-' });
          },
        },
        {
          key: 'answer',
          title: '生成答案片段',
          render: (r) => el('div', { class: 'tag-inline', style: { maxWidth: '380px' }, text: truncate(r.answer || r.generated_answer || r.response || '', 120) }),
        },
        {
          key: 'keywords',
          title: '关键词',
          render: (r) => {
            const kws = r.expected_keywords || r.keywords || [];
            const hitKw = r.hit_keywords || r.matched_keywords || [];
            if (!Array.isArray(kws) || !kws.length) return el('span', { class: 'muted', text: '-' });
            return el('div', { class: 'row', style: { gap: '4px' } }, kws.slice(0, 6).map((k) => {
              const hitSet = new Set((hitKw || []).map(String));
              return badge(k, hitSet.size && hitSet.has(String(k)) ? 'ok' : 'muted');
            }));
          },
        },
        {
          key: 'latency',
          title: '耗时',
          align: 'right',
          render: (r) => {
            const v = r.elapsed_ms ?? r.latency_ms ?? r.duration_ms;
            return el('span', { class: 'mono', text: v === undefined || v === null ? '-' : `${Math.round(Number(v))} ms` });
          },
        },
      ],
      rows: details,
      empty: '暂无评测明细',
    });
    detailCard.appendChild(el('div', { class: 'card-body tight' }, table));
  }

  /* ---------------- 历史运行 ---------------- */

  /** 载入历史评测运行 */
  async function loadRuns() {
    clear(historyCard);
    historyCard.appendChild(el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '历史评测运行' })));
    historyCard.appendChild(el('div', { class: 'card-body' }, skeleton(4)));
    try {
      runs = (await get('/eval/runs')) || [];
      clear(historyCard);
      historyCard.appendChild(el('div', { class: 'card-head' }, [
        el('div', { class: 'card-title', text: `历史评测运行（${runs.length}）` }),
      ]));
      const table = dataTable({
        columns: [
          { key: 'name', title: '运行名称', render: (r) => r.name || r.id },
          { key: 'created_at', title: '时间', render: (r) => fmtDateTime(r.created_at), className: 'dim' },
          {
            key: 'metrics',
            title: 'Recall@k',
            align: 'right',
            render: (r) => pctText(pickMetric(r.metrics, ['recall_at_k', 'recall@k', 'recall'], null)),
          },
          {
            key: 'hit_rate',
            title: 'Hit Rate',
            align: 'right',
            render: (r) => pctText(pickMetric(r.metrics, ['hit_at_k', 'hit_rate', 'hitRate', 'hit'], null)),
          },
          {
            key: 'mrr',
            title: 'MRR',
            align: 'right',
            render: (r) => fmtNum(pickMetric(r.metrics, ['mrr', 'MRR'], null), 3),
          },
          {
            key: 'ops',
            title: '操作',
            align: 'right',
            render: (r) => {
              const btn = el('button', { class: 'btn btn-sm btn-ghost', type: 'button' }, '查看');
              btn.addEventListener('click', () => showRun(r));
              return btn;
            },
          },
        ],
        rows: runs,
        empty: '暂无历史评测运行',
      });
      historyCard.appendChild(el('div', { class: 'card-body tight' }, table));
    } catch (err) {
      clear(historyCard);
      historyCard.appendChild(el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '历史评测运行' })));
      historyCard.appendChild(el('div', { class: 'card-body' }, emptyState('历史记录加载失败', err?.message)));
    }
  }

  /** 查看某次历史运行的详情 */
  async function showRun(run) {
    try {
      const full = await get(`/eval/runs/${run.id}`);
      renderMetrics(full.metrics || {}, full.by_type || {}, full.gates || [], full.metrics_by_chain || {});
      renderDetails(full.details || []);
      toast(`已载入评测运行「${full.name || full.id}」`, 'ok');
    } catch (err) {
      toast(err?.message || '加载失败', 'error');
    }
  }

  /* ---------------- 触发评测 ---------------- */

  runBtn.addEventListener('click', async () => {
    runBtn.disabled = true;
    runBtn.textContent = '评测运行中…';
    clear(metricsBox);
    metricsBox.appendChild(el('div', { class: 'card', style: { gridColumn: '1 / -1' } }, el('div', { class: 'card-body' }, skeleton(2))));
    detailCard.appendChild(el('div', { class: 'card-body' }, skeleton(4)));
    try {
      const result = await post('/eval/run', { limit: 20 });
      renderMetrics(result?.metrics || {}, result?.by_type || {}, result?.gates || [], result?.metrics_by_chain || {});
      renderDetails(result?.details || []);
      toast('评测完成', 'ok');
      await loadRuns();
    } catch (err) {
      clear(metricsBox);
      metricsBox.appendChild(el('div', { class: 'card', style: { gridColumn: '1 / -1' } }, el('div', { class: 'card-body' }, emptyState('评测失败', err?.message))));
      toast(err?.message || '评测失败', 'error');
    } finally {
      runBtn.disabled = false;
      runBtn.textContent = '运行评测';
    }
  });

  /* ---------------- 初始化 ---------------- */
  try { cases = (await get('/eval/cases')) || []; } catch (err) { cases = []; }

  renderMetrics({});
  renderDetails([]);
  await loadRuns();

  if (cases.length) {
    const hint = el('div', { class: 'info-note', style: { marginBottom: '12px' }, text: `当前评测用例库共 ${cases.length} 条，点击「运行评测」开始。` });
    metricsBox.parentElement.insertBefore(hint, metricsBox);
  }
}
