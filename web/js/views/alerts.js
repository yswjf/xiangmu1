/**
 * alerts.js —— 质量预警中心
 * 接口：/alerts 系列
 * 功能：查看统计、扫描告警、AI 解读、确认/关闭、一键转不合格品单。
 */
import { get, post, put } from '../api.js';
import {
  el, clear, toast, badge, emptyState, skeleton, fmtDateTime, fmtNum,
} from '../ui.js';
import { donutChart, hBarChart } from '../charts.js';

const LEVEL_KINDS = { critical: 'danger', warning: 'warn', info: 'info' };
const LEVEL_LABELS = { critical: '严重', warning: '警告', info: '提示' };
const RULE_LABELS = {
  cpk_below_threshold: '过程能力不足',
  pass_rate_drop: '合格率突降',
  control_violation: '控制图判异',
  defect_concentration: '不良类型集中',
  consecutive_out_of_spec: '连续批次超差',
};

export async function render(container) {
  clear(container);

  let alerts = [];
  let current = null;
  let levelFilter = '';

  const head = el('div', { class: 'page-head' }, [
    el('div', {}, [
      el('div', { class: 'page-title', text: '质量预警中心' }),
      el('div', { class: 'page-sub', text: '统计规则自动扫描检验数据，主动发现质量风险' }),
    ]),
    el('div', { class: 'page-actions' }, [
      el('button', { class: 'btn btn-sm', type: 'button', onclick: () => showRules() }, '规则说明'),
      el('button', { class: 'btn btn-sm', type: 'button', onclick: () => load() }, '刷新'),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => scan() }, '立即扫描'),
    ]),
  ]);
  container.appendChild(head);

  const filterBar = el('div', { class: 'toolbar' });
  const kpiWrap = el('div', { class: 'kpi-grid', style: { marginBottom: '16px' } });
  const listBox = el('div', { class: 'card-body tight' });
  const detailBox = el('div', { class: 'card' }, el('div', { class: 'card-body' }, skeleton(5)));
  const chartBox = el('div', { class: 'chart-box' });

  container.appendChild(filterBar);
  container.appendChild(kpiWrap);
  container.appendChild(el('div', { class: 'grid', style: { gridTemplateColumns: '360px 1fr' } }, [
    el('div', { class: 'card' }, [
      el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '告警列表' })),
      listBox,
    ]),
    detailBox,
  ]));

  /** 渲染级别筛选 */
  function renderFilter() {
    clear(filterBar);
    ['', 'critical', 'warning'].forEach((value) => {
      filterBar.appendChild(
        el('button', {
          class: `btn btn-sm ${levelFilter === value ? 'btn-primary' : 'btn-ghost'}`,
          type: 'button',
          onclick: () => {
            levelFilter = value;
            renderFilter();
            load();
          },
        }, value ? LEVEL_LABELS[value] : '全部')
      );
    });
  }

  /** 加载统计与列表 */
  async function load() {
    clear(kpiWrap);
    kpiWrap.appendChild(skeleton(4));
    try {
      const [summary, list] = await Promise.all([
        get('/alerts/summary'),
        get('/alerts', levelFilter ? { level: levelFilter } : {}),
      ]);
      alerts = list || [];
      renderKpis(summary);
      renderChart(summary);
    } catch (err) {
      toast(err?.message || '加载失败', 'error');
      alerts = [];
    }
    clear(kpiWrap);
    renderList();
  }

  function renderKpis(summary) {
    clear(kpiWrap);
    const cards = [
      ['未处理', summary.open, ''],
      ['严重告警', summary.critical, 'danger'],
      ['近 7 日新增', summary.recent_7d, 'info'],
      ['已关闭', summary.closed, 'ok'],
    ];
    cards.forEach(([label, value, kind]) => {
      kpiWrap.appendChild(
        el('div', { class: `kpi ${kind}`.trim() }, [
          el('div', { class: 'kpi-label', text: label }),
          el('div', { class: 'kpi-value', text: String(value ?? 0) }),
          el('div', { class: 'kpi-foot', text: `共 ${summary.total ?? 0} 条` }),
        ])
      );
    });
  }

  function renderChart(summary) {
    clear(chartBox);
    const byRule = summary.by_rule || [];
    if (!byRule.length) return;
    try {
      hBarChart(chartBox, {
        data: byRule.map((item) => ({ label: RULE_LABELS[item.rule] || item.rule, value: item.count })),
        valueFmt: (value) => `${value} 条`,
        labelWidth: 120,
      });
    } catch (err) {
      clear(chartBox);
    }
  }

  /** 渲染告警列表 */
  function renderList() {
    clear(listBox);
    if (!alerts.length) {
      listBox.appendChild(emptyState('暂无告警', '点击右上角「立即扫描」按统计规则扫描检验数据'));
      return;
    }
    alerts.forEach((item) => {
      listBox.appendChild(
        el('div', {
          class: `list-item ${current && current.id === item.id ? 'on' : ''}`,
          onclick: () => openDetail(item.id),
        }, [
          el('div', { class: 't' }, [
            badge(item.level_label || LEVEL_LABELS[item.level] || item.level, LEVEL_KINDS[item.level] || 'muted'),
            el('span', { text: ' ' + (RULE_LABELS[item.rule] || item.rule) }),
          ]),
          el('div', { class: 's', text: item.title }),
          el('div', { class: 's', text: `${item.inspection_code || '-'} · ${item.batch_no || '-'} · ${fmtDateTime(item.created_at)}` }),
        ])
      );
    });
  }

  /** 打开详情 */
  async function openDetail(id) {
    try {
      current = await get(`/alerts/${id}`);
    } catch (err) {
      toast(err?.message || '加载失败', 'error');
      return;
    }
    renderDetail();
    renderList();
  }

  /** 渲染详情 */
  function renderDetail() {
    clear(detailBox);
    if (!current) {
      detailBox.appendChild(el('div', { class: 'card-body' }, emptyState('选择一条告警', '左侧列表点击查看详情')));
      return;
    }
    const body = el('div', { class: 'card-body stack' });
    body.appendChild(
      el('div', { class: 'card-head' }, [
        el('div', {}, [
          el('div', { class: 'card-title', text: current.title }),
          el('div', { class: 'muted', style: { fontSize: '12px' } }, [
            badge(current.level_label || current.level, LEVEL_KINDS[current.level] || 'muted'),
            el('span', { text: ` ${RULE_LABELS[current.rule] || current.rule} · ${current.code}` }),
          ]),
        ]),
        el('div', { class: 'row' }, [
          el('button', { class: 'btn btn-sm', type: 'button', onclick: () => interpret() }, 'AI 解读'),
          current.status === 'open'
            ? el('button', { class: 'btn btn-sm', type: 'button', onclick: () => acknowledge() }, '确认')
            : null,
          current.status !== 'closed'
            ? el('button', { class: 'btn btn-sm', type: 'button', onclick: () => closeAlert() }, '关闭')
            : null,
          el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => toNcr() }, '转不合格品单'),
        ]),
      ])
    );
    body.appendChild(el('div', { text: current.detail }));
    if (current.suggestion) {
      body.appendChild(el('div', { class: 'info-note', text: `规则建议：${current.suggestion}` }));
    }
    body.appendChild(
      el('div', { class: 'stack' }, [
        el('div', { class: 'muted', style: { fontSize: '12px' }, text: '统计口径' }),
        el('div', { class: 'spc-row' }, [
          el('span', { class: 'cap-label', text: '批次 / 特性' }),
          el('span', { class: 'cap-value', text: `${current.inspection_code || '-'} / ${current.characteristic || '-'}` }),
        ]),
        el('div', { class: 'spc-row' }, [
          el('span', { class: 'cap-label', text: '指标' }),
          el('span', { class: 'cap-value', text: JSON.stringify(current.metrics || {}) }),
        ]),
        el('div', { class: 'spc-row' }, [
          el('span', { class: 'cap-label', text: '状态' }),
          el('span', { class: 'cap-value', text: `${current.status} · ${current.ack_by || '-'} · ${current.closed_by || '-'}` }),
        ]),
      ])
    );
    if (current.interpretation) {
      body.appendChild(
        el('div', { class: 'stack' }, [
          el('div', { class: 'muted', style: { fontSize: '12px' }, text: 'AI 解读' }),
          el('div', { text: current.interpretation }),
          current.degraded ? badge('降级：规则建议', 'warn') : null,
          el('div', { class: 'row' }, (current.actions || []).map((item) =>
            badge(`${item.action || ''}${item.priority ? ' · ' + item.priority : ''}`, 'info')
          )),
        ])
      );
    }
    if ((current.citations || []).length) {
      body.appendChild(
        el('div', { class: 'row' }, current.citations.map((item) =>
          el('span', {
            class: 'cite-chip',
            title: `${item.doc_title || ''} ${item.section || ''}`,
            text: `[S${item.index}] ${item.doc_no || item.doc_title || ''}`,
          })
        ))
      );
    }
    detailBox.appendChild(body);
  }

  /** 扫描告警 */
  async function scan() {
    toast('正在按统计规则扫描检验数据…', 'info');
    try {
      const result = await post('/alerts/scan', { lookback_days: 30 });
      toast(`扫描 ${result.scanned} 个批次，新增 ${result.created} 条告警`, 'ok');
      await load();
    } catch (err) {
      toast(err?.message || '扫描失败', 'error');
    }
  }

  /** AI 解读 */
  async function interpret() {
    toast('AI 解读中，请稍候…', 'info');
    try {
      current = await post(`/alerts/${current.id}/interpret`, { kb_ids: [] });
      toast(current.degraded ? '已返回规则建议（模型不可用）' : '解读完成', current.degraded ? 'warn' : 'ok');
      renderDetail();
    } catch (err) {
      toast(err?.message || '解读失败', 'error');
    }
  }

  /** 确认告警 */
  async function acknowledge() {
    try {
      current = await post(`/alerts/${current.id}/acknowledge`, { note: '' });
      toast('已确认', 'ok');
      renderDetail();
      load();
    } catch (err) {
      toast(err?.message || '操作失败', 'error');
    }
  }

  /** 关闭告警 */
  async function closeAlert() {
    try {
      current = await post(`/alerts/${current.id}/close`, { note: '' });
      toast('已关闭', 'ok');
      renderDetail();
      load();
    } catch (err) {
      toast(err?.message || '操作失败', 'error');
    }
  }

  /** 转为不合格品单 */
  async function toNcr() {
    try {
      const ncr = await post(`/alerts/${current.id}/to-ncr`, { title: '', severity: '' });
      toast(`已开立不合格品单 ${ncr.code}`, 'ok');
      window.location.hash = '#/ncr';
    } catch (err) {
      toast(err?.message || '转换失败', 'error');
    }
  }

  /** 规则说明 */
  async function showRules() {
    try {
      const rules = await get('/alerts/rules');
      const rows = [];
      (rules.rules || []).forEach((item) => {
        const inputs = {};
        const fields = Object.entries(item.config || {}).map(([key, value]) => {
          const inputEl = el('input', { type: 'number', step: 'any', value: String(value) });
          inputEl.style.width = '110px';
          inputs[key] = inputEl;
          const overridden = item.default && item.default[key] !== value;
          return el('div', { class: 'row' }, [
            el('span', { class: 'muted', style: { fontSize: '12px', minWidth: '150px' }, text: key }),
            inputEl,
            overridden ? badge('已覆盖', 'warn') : null,
          ]);
        });
        rows.push(
          el('div', { class: 'card', style: { marginBottom: '12px' } }, [
            el('div', { class: 'card-head' }, [
              el('div', { class: 'card-title', text: RULE_LABELS[item.rule] || item.rule }),
              el('div', { class: 'muted', style: { fontSize: '12px' }, text: item.description }),
            ]),
            el('div', { class: 'card-body stack' }, [
              ...fields,
              el('button', {
                class: 'btn btn-sm btn-primary',
                type: 'button',
                onclick: async () => {
                  const config = {};
                  Object.entries(inputs).forEach(([key, inputEl]) => {
                    const parsed = Number(inputEl.value);
                    config[key] = Number.isFinite(parsed) ? parsed : 0;
                  });
                  try {
                    await put(`/alerts/rules/${item.rule}`, { config, level: 'warning' });
                    toast('阈值已保存，下次扫描生效', 'ok');
                    showRules();
                  } catch (err) {
                    toast(err?.message || '保存失败', 'error');
                  }
                },
              }, '保存阈值'),
            ]),
          ])
        );
      });
      const body = el('div', { class: 'stack' }, rows);
      const { modal } = await import('../ui.js');
      modal({ title: '预警规则与阈值（可编辑）', body, width: 'wide', actions: [{ label: '关闭' }] });
    } catch (err) {
      toast(err?.message || '加载规则失败', 'error');
    }
  }

  renderFilter();
  await load();
}
