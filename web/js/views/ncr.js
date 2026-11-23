/**
 * ncr.js —— 不合格品处置闭环（MRB / NCR）
 * 接口：/ncrs 系列
 * 功能：开立不合格品单、状态流转（提交/隔离/评审/决策/验证/关闭）、AI 处置评估、
 *       影响范围分析、一键生成 8D 报告。
 */
import { get, post, del } from '../api.js';
import {
  el, clear, toast, modal, confirmDialog, badge, field, input, select, textarea,
  emptyState, skeleton, fmtDateTime, fmtNum, renderMarkdown,
} from '../ui.js';
import { hBarChart } from '../charts.js';

/** 状态与动作的展示文案（流程逻辑由后端状态机维护，这里只负责显示） */
const STATUS_LABELS = {
  draft: '草稿',
  submitted: '已提交',
  isolated: '已隔离',
  reviewing: '评审中',
  decided: '已决策',
  verifying: '验证中',
  closed: '已关闭',
  rejected: '已驳回',
};

const ACTION_LABELS = {
  submit: '提交评审',
  isolate: '隔离',
  start_review: '开始评审',
  decide: '做出处置决策',
  start_verification: '开始验证',
  close: '关闭',
  reject: '驳回',
  send_back: '退回补充',
  verify_failed: '验证不通过',
  revise: '重新编辑',
};

const SEVERITY_KINDS = { CR: 'danger', MA: 'warn', MI: 'info' };
const STATUS_KINDS = {
  draft: 'muted',
  submitted: 'info',
  isolated: 'warn',
  reviewing: 'purple',
  decided: 'primary',
  verifying: 'info',
  closed: 'ok',
  rejected: 'danger',
};

/**
 * 渲染整个视图
 * @param {HTMLElement} container 视图容器
 */
export async function render(container) {
  clear(container);

  let items = [];
  let current = null;
  let filter = '';

  const head = el('div', { class: 'page-head' }, [
    el('div', {}, [
      el('div', { class: 'page-title', text: '不合格品处置' }),
      el('div', { class: 'page-sub', text: 'MRB 开单 · 隔离 · 评审 · 处置决策 · 验证 · 关闭' }),
    ]),
    el('div', { class: 'page-actions' }, [
      el('button', { class: 'btn btn-sm', type: 'button', onclick: () => load() }, '刷新'),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => openCreate() }, '开立不合格品单'),
    ]),
  ]);
  container.appendChild(head);

  const filterBar = el('div', { class: 'toolbar' });
  const listBox = el('div', { class: 'list-panel', style: { maxHeight: '620px', overflowY: 'auto' } });
  const detailBox = el('div', { class: 'card' }, el('div', { class: 'card-body' }, skeleton(6)));
  container.appendChild(el('div', { class: 'grid', style: { gridTemplateColumns: '320px 1fr' } }, [
    el('div', { class: 'card' }, [
      el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '不合格品单' })),
      el('div', { class: 'card-body tight' }, listBox),
    ]),
    detailBox,
  ]));
  container.insertBefore(filterBar, container.children[2]);

  /** 渲染状态筛选条 */
  function renderFilter() {
    clear(filterBar);
    const options = ['', 'draft', 'submitted', 'isolated', 'reviewing', 'decided', 'verifying', 'closed', 'rejected'];
    options.forEach((value) => {
      filterBar.appendChild(
        el('button', {
          class: `btn btn-sm ${filter === value ? 'btn-primary' : 'btn-ghost'}`,
          type: 'button',
          onclick: () => {
            filter = value;
            renderFilter();
            load();
          },
        }, value ? STATUS_LABELS[value] : '全部')
      );
    });
  }

  /** 加载列表 */
  async function load() {
    clear(listBox);
    listBox.appendChild(skeleton(5));
    try {
      const params = {};
      if (filter) params.status = filter;
      items = (await get('/ncrs', params)) || [];
    } catch (err) {
      toast(err?.message || '加载失败', 'error');
      items = [];
    }
    clear(listBox);
    if (!items.length) {
      listBox.appendChild(emptyState('暂无不合格品单', '点击右上角「开立不合格品单」创建'));
      return;
    }
    items.forEach((item) => {
      listBox.appendChild(
        el('div', {
          class: `list-item ${current && current.id === item.id ? 'on' : ''}`,
          onclick: () => openDetail(item.id),
        }, [
          el('div', { class: 't' }, [
            el('span', { text: item.code }),
            badge(item.severity || 'MI', SEVERITY_KINDS[item.severity] || 'muted'),
          ]),
          el('div', { class: 's', text: item.title || item.defect_type || '未命名' }),
          el('div', { class: 's' }, [
            badge(item.status_label || STATUS_LABELS[item.status] || item.status, STATUS_KINDS[item.status] || 'muted'),
            el('span', { text: ` ${item.batch_no || '-'} · ${item.ng_quantity || 0} 件不合格` }),
          ]),
        ])
      );
    });
  }

  /** 打开详情 */
  async function openDetail(id) {
    current = null;
    clear(detailBox);
    detailBox.appendChild(el('div', { class: 'card-body' }, skeleton(6)));
    try {
      current = await get(`/ncrs/${id}`);
    } catch (err) {
      toast(err?.message || '加载详情失败', 'error');
      return;
    }
    renderDetail();
    load();
  }

  /** 渲染详情区 */
  function renderDetail() {
    clear(detailBox);
    if (!current) {
      detailBox.appendChild(el('div', { class: 'card-body' }, emptyState('选择一张不合格品单', '左侧列表点击查看详情')));
      return;
    }
    const actions = current.allowed_actions || [];
    detailBox.appendChild(
      el('div', { class: 'card-head' }, [
        el('div', {}, [
          el('div', { class: 'card-title', text: `${current.code} ${current.title || ''}` }),
          el('div', { class: 'muted', style: { fontSize: '12px' } }, [
            badge(current.status_label || current.status, STATUS_KINDS[current.status] || 'muted'),
            el('span', { text: ' ' }),
            badge(current.severity || 'MI', SEVERITY_KINDS[current.severity] || 'muted'),
            el('span', { text: ` ${current.product || '-'} · ${current.line || '-'} · ${current.batch_no || '-'}` }),
          ]),
        ]),
        el('div', { class: 'row' }, [
          el('button', { class: 'btn btn-sm', type: 'button', onclick: () => runAssessment() }, 'AI 处置评估'),
          el('button', { class: 'btn btn-sm', type: 'button', onclick: () => loadImpact() }, '影响范围'),
          el('button', { class: 'btn btn-sm', type: 'button', onclick: () => createReport() }, '生成 8D'),
          current.status === 'closed'
            ? el('button', { class: 'btn btn-sm', type: 'button', onclick: () => publishKnowledge() }, '沉淀为知识')
            : null,
          current.status === 'draft'
            ? el('button', { class: 'btn btn-danger btn-sm', type: 'button', onclick: () => removeNcr() }, '删除')
            : null,
        ]),
      ])
    );

    const body = el('div', { class: 'card-body stack' });

    // 数量概览
    body.appendChild(
      el('div', { class: 'kpi-grid' }, [
        kpi('涉及数量', current.quantity || 0, '件'),
        kpi('不合格数', current.ng_quantity || 0, '件'),
        kpi('已隔离', current.isolation_quantity || 0, '件'),
        kpi('建议隔离', current.impact?.isolation?.suggested_quantity ?? '-', '件'),
      ])
    );

    // 状态流转按钮（由后端 allowed_actions 驱动）
    if (actions.length) {
      body.appendChild(
        el('div', { class: 'row' }, actions.map((action) =>
          el('button', {
            class: `btn btn-sm ${action === 'reject' ? 'btn-danger' : 'btn-primary'}`,
            type: 'button',
            onclick: () => doTransition(action),
          }, ACTION_LABELS[action] || action)
        ))
      );
    } else {
      body.appendChild(el('div', { class: 'info-note', text: '当前状态为终态，没有可执行的流转动作。' }));
    }

    // 基本信息
    body.appendChild(
      el('div', { class: 'stack' }, [
        infoRow('缺陷类型', current.defect_type || '-'),
        infoRow('检验特性', current.characteristic || '-'),
        infoRow('现象描述', current.phenomenon || '-'),
        infoRow('处置方式', current.disposition_label || current.disposition || '-'),
        infoRow('处置说明', current.disposition_note || '-'),
        infoRow('评审人', current.reviewer || '-'),
        infoRow('开单人', current.created_by || '-'),
        infoRow('开立时间', fmtDateTime(current.created_at)),
        infoRow('关闭时间', current.closed_at ? fmtDateTime(current.closed_at) : '-'),
      ])
    );

    // AI 评估结果
    const assessment = current.ai_assessment || {};
    if (assessment && Object.keys(assessment).length) {
      body.appendChild(section('AI 处置评估', [
        el('div', { class: 'row' }, [
          badge(assessment.severity || '-', SEVERITY_KINDS[assessment.severity] || 'muted'),
          badge(assessment.disposition || '-', 'primary'),
          assessment.degraded ? badge('降级：规则建议', 'warn') : null,
          assessment.need_8d ? badge('建议开 8D', 'danger') : null,
        ]),
        assessment.severity_reason ? el('div', { class: 'muted', text: assessment.severity_reason }) : null,
        assessment.impact_scope ? el('div', { text: assessment.impact_scope }) : null,
        listBlock('临时遏制措施', assessment.containment),
        listBlock('处置理由', assessment.disposition_reason ? [assessment.disposition_reason] : []),
        listBlock('建议动作', assessment.actions),
        citationBlock(assessment.citations),
      ]));
    }

    // 影响范围
    const impact = current.impact || {};
    if (impact && Object.keys(impact).length) {
      const chartBox = el('div', { class: 'chart-box' });
      const capability = impact.capability || [];
      body.appendChild(section('影响范围分析', [
        el('div', { class: 'info-note', text: impact.summary || '' }),
        el('div', { class: 'row' }, [
          badge(`风险等级 ${impact.risk_level || '-'}`, impact.risk_level === 'high' ? 'danger' : 'info'),
          badge(`建议隔离 ${impact.isolation?.suggested_quantity ?? '-'} 件`, 'warn'),
        ]),
        impact.isolation?.reason ? el('div', { class: 'muted', text: `隔离依据：${impact.isolation.reason}` }) : null,
        capability.length
          ? el('div', { class: 'stack' }, capability.slice(0, 6).map((item) =>
            el('div', { class: 'spc-row' }, [
              el('span', { class: 'cap-label', text: item.characteristic }),
              el('span', { class: 'cap-value', text: `n=${item.n} Cpk=${item.cpk === null ? '-' : fmtNum(item.cpk, 2)} CP=${item.cp === null ? '-' : fmtNum(item.cp, 2)}` }),
              el('span', { class: 'cap-value', text: `PPM=${fmtNum(item.ppm, 0)} 超差=${item.out_of_spec}` }),
            ])
          ))
          : null,
        listBlock('风险提示', impact.warnings),
        chartBox,
      ]));
      setTimeout(() => {
        try {
          hBarChart(chartBox, {
            data: (impact.related_inspections || []).slice(0, 8).map((row) => ({
              label: row.code,
              value: row.ng_count,
            })),
            valueFmt: (value) => `${value} 项不合格`,
            labelWidth: 130,
          });
        } catch (err) {
          clear(chartBox);
        }
      }, 0);
    }

    // 流转记录
    const events = current.events || [];
    body.appendChild(section('流转记录', events.length
      ? events.map((item) => el('div', { class: 'spc-row' }, [
        el('span', { class: 'cap-label', text: item.action_label || item.action }),
        el('span', { class: 'cap-value', text: `${item.from_status_label || '-'} → ${item.to_status_label || '-'}` }),
        el('span', { class: 'cap-value', text: `${item.actor || '-'} · ${fmtDateTime(item.created_at)}` }),
        el('span', { class: 'cap-value', text: item.note || '' }),
      ]))
      : [el('div', { class: 'muted', text: '暂无流转记录' })]));

    detailBox.appendChild(body);
  }

  /** 执行状态流转 */
  async function doTransition(action) {
    const ok = await confirmDialog(`确认执行「${ACTION_LABELS[action] || action}」？`, { title: '状态流转' });
    if (!ok) return;
    const extra = {};
    let note = '';
    if (action === 'isolate') {
      extra.isolation_quantity = current.ng_quantity || 0;
    }
    if (action === 'decide') {
      const form = modal({
        title: '处置决策',
        body: el('div', { class: 'form-grid' }, [
          field('处置方式', select([
            ['rework', '返工'],
            ['repair', '返修'],
            ['concession', '让步接收'],
            ['scrap', '报废'],
            ['return', '退货'],
          ], 'repair')),
          field('根本原因', textarea({ placeholder: '填写评审认定的根本原因' }), false, true),
        ]),
        actions: [{ label: '取消' }, { label: '提交决策', kind: 'primary', onClick: () => true }],
      });
      if (!form) return;
      const values = form.body.querySelectorAll('select, textarea');
      extra.disposition = values[0]?.value || 'repair';
      extra.root_cause = values[1]?.value || '';
      note = values[1]?.value || '';
    }
    try {
      current = await post(`/ncrs/${current.id}/transitions`, { action, note, extra });
      toast('流转成功', 'ok');
      renderDetail();
      load();
    } catch (err) {
      toast(err?.message || '流转失败', 'error');
      openDetail(current.id);
    }
  }

  /** 运行 AI 处置评估 */
  async function runAssessment() {
    toast('AI 评估中，请稍候…', 'info');
    try {
      const result = await post(`/ncrs/${current.id}/assessment`, { kb_ids: [] });
      current.ai_assessment = result;
      current.citations = result.citations || current.citations || [];
      renderDetail();
      toast(result.degraded ? '已使用规则建议（模型不可用）' : 'AI 评估完成', result.degraded ? 'warn' : 'ok');
    } catch (err) {
      toast(err?.message || '评估失败', 'error');
    }
  }

  /** 加载影响范围 */
  async function loadImpact() {
    try {
      current.impact = await get(`/ncrs/${current.id}/impact`);
      renderDetail();
      toast('影响范围已更新', 'ok');
    } catch (err) {
      toast(err?.message || '影响范围计算失败', 'error');
    }
  }

  /** 把已关闭的不合格品单沉淀为知识条目 */
  async function publishKnowledge() {
    try {
      const kbs = (await get('/knowledge-bases')) || [];
      if (!kbs.length) {
        toast('请先创建知识库', 'warn');
        return;
      }
      const target = kbs.find((item) => item.name.includes('案例')) || kbs[0];
      const result = await post('/loop/publish', {
        source_type: 'ncr',
        source_id: current.id,
        kb_id: target.id,
        title: '',
        allow_duplicate: true,
      });
      const count = result.chunk_count || 0;
      toast(`已沉淀为知识条目「${target.name}」，生成 ${count} 个分块`, 'ok');
    } catch (err) {
      toast(err?.message || '沉淀失败', 'error');
    }
  }

  /** 生成 8D 报告 */
  async function createReport() {
    toast('正在生成 8D 报告…', 'info');
    try {
      const result = await post(`/ncrs/${current.id}/report`, {});
      const dialog = modal({
        title: `8D 报告 ${result.code || ''}`,
        width: 'wide',
        body: el('div', { class: 'md' }, [renderMarkdown(result.markdown || '（报告内容为空）')]),
        actions: [{ label: '关闭' }],
      });
      if (dialog) {
        dialog.body.querySelector('.modal-body')?.classList.add('scroll-y');
      }
      await openDetail(current.id);
    } catch (err) {
      toast(err?.message || '生成报告失败', 'error');
    }
  }

  /** 删除草稿 */
  async function removeNcr() {
    const ok = await confirmDialog('删除后不可恢复，确认删除这张草稿？', { title: '删除不合格品单', danger: true });
    if (!ok) return;
    try {
      await del(`/ncrs/${current.id}`);
      toast('已删除', 'ok');
      current = null;
      renderDetail();
      load();
    } catch (err) {
      toast(err?.message || '删除失败', 'error');
    }
  }

  /** 打开开立表单 */
  function openCreate() {
    const form = el('div', { class: 'form-grid' }, [
      field('标题', input({ placeholder: '如：传动轴外径超差' })),
      field('严重度', select([['MI', '轻微'], ['MA', '严重'], ['CR', '致命']], 'MI')),
      field('产品', input({ placeholder: '产品名称' })),
      field('产线', input({ placeholder: '如 CNC-01' })),
      field('批次号', input({ placeholder: '如 B20261123-A' })),
      field('缺陷类型', input({ placeholder: '如 DIM-01' })),
      field('检验特性', input({ placeholder: '如 外径 φ50 h7' })),
      field('涉及数量', input({ type: 'number', value: '0' })),
      field('不合格数量', input({ type: 'number', value: '0' })),
      field('现象描述', textarea({ placeholder: '描述发现的不合格现象与实测值' }), false, true),
    ]);
    const dialog = modal({
      title: '开立不合格品单',
      body: form,
      actions: [
        { label: '取消' },
        {
          label: '开立',
          kind: 'primary',
          onClick: () => {
            const values = form.querySelectorAll('input, select, textarea');
            const payload = {
              title: values[0]?.value || '',
              severity: values[1]?.value || 'MI',
              product: values[2]?.value || '',
              line: values[3]?.value || '',
              batch_no: values[4]?.value || '',
              defect_type: values[5]?.value || '',
              characteristic: values[6]?.value || '',
              quantity: Number(values[7]?.value || 0),
              ng_quantity: Number(values[8]?.value || 0),
              phenomenon: values[9]?.value || '',
            };
            post('/ncrs', payload)
              .then((created) => {
                toast('已开立不合格品单', 'ok');
                dialog.close();
                load();
                if (created?.id) openDetail(created.id);
              })
              .catch((err) => toast(err?.message || '开立失败', 'error'));
            return false;
          },
        },
      ],
    });
  }

  renderFilter();
  await load();
  if (items.length) await openDetail(items[0].id);
}

/**
 * KPI 卡片
 * @param {string} label 标签
 * @param {number|string} value 数值
 * @param {string} unit 单位
 * @returns {HTMLElement} 卡片节点
 */
function kpi(label, value, unit) {
  return el('div', { class: 'kpi' }, [
    el('div', { class: 'kpi-label', text: label }),
    el('div', { class: 'kpi-value' }, [
      el('span', { text: String(value) }),
      el('span', { class: 'kpi-unit', text: unit || '' }),
    ]),
  ]);
}

/**
 * 信息行
 * @param {string} label 标签
 * @param {string} value 内容
 * @returns {HTMLElement} 行节点
 */
function infoRow(label, value) {
  return el('div', { class: 'spc-row' }, [
    el('span', { class: 'cap-label', text: label }),
    el('span', { class: 'cap-value', text: value }),
  ]);
}

/**
 * 区块
 * @param {string} title 标题
 * @param {Array} children 内容节点
 * @returns {HTMLElement} 区块节点
 */
function section(title, children) {
  return el('div', { class: 'stack' }, [
    el('div', { class: 'card-title', text: title }),
    ...children.filter(Boolean),
  ]);
}

/**
 * 列表块
 * @param {string} title 小标题
 * @param {Array} items 条目
 * @returns {HTMLElement} 节点
 */
function listBlock(title, items) {
  if (!items || !items.length) return null;
  return el('div', { class: 'stack' }, [
    el('div', { class: 'muted', style: { fontSize: '12px' }, text: title }),
    el('ul', { class: 'md' }, items.map((item) => el('li', { text: String(item) }))),
  ]);
}

/**
 * 引用块
 * @param {Array} citations 引用列表
 * @returns {HTMLElement} 节点
 */
function citationBlock(citations) {
  if (!citations || !citations.length) return null;
  return el('div', { class: 'stack' }, [
    el('div', { class: 'muted', style: { fontSize: '12px' }, text: '依据引用' }),
    el('div', { class: 'row' }, citations.map((item) =>
      el('span', {
        class: 'cite-chip',
        title: `${item.doc_title || ''} ${item.section || ''}`,
        text: `[S${item.index}] ${item.doc_no || item.doc_title || ''}`,
      })
    )),
  ]);
}
