/**
 * views/report.js —— 报告中心
 * 接口：/reports（GET/POST）、/reports/{id}、/reports/{id}/export?format=md|docx、/inspections、/knowledge-bases
 * 功能：选择报告类型（8D/SPC/检验汇总/CAPA）+ 关联批次 + 知识库范围生成报告；
 *       历史报告列表；查看报告时用自研极简 Markdown 渲染器转结构化 HTML（已做 XSS 转义）；
 *       右侧引用列表；导出 Markdown / 导出 Word。
 */
import { get, post, del, downloadFile } from '../api.js';
import {
  el, clear, toast, modal, confirmDialog, dataTable, emptyState, skeleton,
  field, input, select, textarea, badge, renderMarkdown, fmtDateTime, truncate,
} from '../ui.js';

/** 报告类型定义（对应契约中的 report_type：8d / spc / inspection / capa） */
const REPORT_TYPES = [
  { value: '8d', label: '8D 报告' },
  { value: 'spc', label: 'SPC 分析报告' },
  { value: 'inspection', label: '检验汇总报告' },
  { value: 'capa', label: 'CAPA 纠正预防措施' },
];

/**
 * 渲染报告中心视图
 * @param {HTMLElement} container 视图容器
 */
export async function render(container) {
  clear(container);

  let reports = [];
  let inspections = [];
  let kbList = [];
  let currentId = null;

  /* ---------------- 页面头 ---------------- */
  container.appendChild(el('div', { class: 'page-head' }, [
    el('div', {}, [
      el('div', { class: 'page-title', text: '报告中心' }),
      el('div', { class: 'page-sub', text: '基于检验数据与质量知识库自动生成 8D / SPC / 检验汇总 / CAPA 报告' }),
    ]),
    el('div', { class: 'page-actions' }, [
      el('button', { class: 'btn btn-sm', type: 'button', onclick: () => loadReports() }, '刷新'),
      el('button', { class: 'btn btn-sm btn-primary', type: 'button', onclick: openGenerateDialog }, '生成报告'),
    ]),
  ]));

  /* ---------------- 布局 ---------------- */
  const listBox = el('div', { class: 'scroll-y', style: { maxHeight: 'calc(100vh - 170px)' } });
  const listPanel = el('div', { class: 'card' }, [
    el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '历史报告' })),
    listBox,
  ]);
  const detailBox = el('div', { class: 'card' }, [
    el('div', { class: 'card-body' }, emptyState('请选择左侧报告', '或点击右上角「生成报告」创建新报告')),
  ]);

  container.appendChild(el('div', {
    style: { display: 'grid', gridTemplateColumns: 'minmax(280px, 340px) 1fr', gap: '16px', alignItems: 'start' },
  }, [listPanel, detailBox]));

  /* ---------------- 列表 ---------------- */

  /** 载入报告列表 */
  async function loadReports() {
    clear(listBox);
    listBox.appendChild(el('div', { class: 'card-body' }, skeleton(6)));
    try {
      reports = (await get('/reports')) || [];
      renderList();
    } catch (err) {
      clear(listBox);
      listBox.appendChild(emptyState('报告列表加载失败', err?.message));
    }
  }

  /** 渲染报告列表 */
  function renderList() {
    clear(listBox);
    if (!reports.length) {
      listBox.appendChild(emptyState('暂无报告', '点击右上角「生成报告」'));
      return;
    }
    reports.forEach((r) => {
      const typeLabel = (REPORT_TYPES.find((t) => t.value === r.report_type) || {}).label || r.report_type;
      const item = el('div', { class: `list-item${r.id === currentId ? ' on' : ''}` }, [
        el('div', { style: { minWidth: '0' } }, [
          el('div', { class: 't ellipsis', text: r.title || r.code || '未命名报告' }),
          el('div', { class: 's', text: `${typeLabel} ｜ ${fmtDateTime(r.created_at)}` }),
        ]),
        badge(r.status === 'draft' ? '草稿' : (r.status || 'draft'), r.status === 'draft' ? 'muted' : 'ok'),
      ]);
      item.addEventListener('click', () => openReport(r.id));
      listBox.appendChild(item);
    });
  }

  /* ---------------- 报告详情 ---------------- */

  /** 打开并渲染某份报告 */
  async function openReport(id) {
    currentId = id;
    renderList();
    clear(detailBox);
    detailBox.appendChild(el('div', { class: 'card-body' }, skeleton(8)));
    try {
      const report = await get(`/reports/${id}`);
      renderDetail(report);
    } catch (err) {
      clear(detailBox);
      detailBox.appendChild(el('div', { class: 'card-body' }, emptyState('报告加载失败', err?.message)));
    }
  }

  /** 渲染报告详情：左侧 Markdown，右侧引用 */
  function renderDetail(report) {
    clear(detailBox);
    const typeLabel = (REPORT_TYPES.find((t) => t.value === report.report_type) || {}).label || report.report_type;

    const exportMdBtn = el('button', { class: 'btn btn-sm', type: 'button' }, '导出 Markdown');
    const exportDocxBtn = el('button', { class: 'btn btn-sm btn-primary', type: 'button' }, '导出 Word');
    const delBtn = el('button', { class: 'btn btn-sm btn-danger', type: 'button' }, '删除');

    exportMdBtn.addEventListener('click', () => exportReport(report, 'md'));
    exportDocxBtn.addEventListener('click', () => exportReport(report, 'docx'));
    delBtn.addEventListener('click', async () => {
      const ok = await confirmDialog(`确定删除报告「${report.title || report.code}」？`, { danger: true, okText: '删除' });
      if (!ok) return;
      try {
        await del(`/reports/${report.id}`);
        toast('报告已删除', 'ok');
        currentId = null;
        clear(detailBox);
        detailBox.appendChild(el('div', { class: 'card-body' }, emptyState('请选择左侧报告')));
        loadReports();
      } catch (err) { /* api 已提示 */ }
    });

    detailBox.appendChild(el('div', { class: 'card-head' }, [
      el('div', {}, [
        el('div', { class: 'card-title', text: report.title || report.code || '未命名报告' }),
        el('div', { class: 'tag-inline', text: `${typeLabel} ｜ 编号 ${report.code || '-'} ｜ 生成于 ${fmtDateTime(report.created_at)}` }),
      ]),
      el('div', { class: 'row' }, [exportMdBtn, exportDocxBtn, delBtn]),
    ]));

    const body = el('div', { class: 'card-body' });
    detailBox.appendChild(body);

    /* Markdown 正文（自研渲染器，已做 HTML 转义） */
    const mdHost = el('div');
    if (report.markdown) {
      mdHost.appendChild(renderMarkdown(report.markdown));
    } else if (report.content && typeof report.content === 'object') {
      // 后端未返回 markdown 时，退化为展示结构化章节
      Object.entries(report.content).forEach(([key, value]) => {
        mdHost.appendChild(el('h3', { text: key }));
        mdHost.appendChild(el('p', { text: typeof value === 'string' ? value : JSON.stringify(value, null, 2) }));
      });
    } else {
      mdHost.appendChild(emptyState('报告内容为空'));
    }

    /* 右侧引用列表 */
    const citations = report.citations || [];
    const citeHost = el('div');
    if (!citations.length) {
      citeHost.appendChild(emptyState('暂无引用', '生成报告时选择知识库范围即可获得引用'));
    } else {
      citations.forEach((c) => {
        citeHost.appendChild(el('div', { class: 'citation' }, [
          el('div', { class: 'citation-head' }, [
            el('span', { class: 'citation-title', text: `[S${c.index ?? '?'}] ${c.doc_title || '未命名文档'}` }),
            el('span', { class: 'score', text: `score ${Number(c.score ?? 0).toFixed(4)}` }),
          ]),
          el('div', { class: 'citation-meta', text: `编号：${c.doc_no || '-'} ｜ 章节：${c.section || '-'} ｜ 页码：${c.page ?? '-'}` }),
          el('div', { class: 'citation-snippet', text: truncate(c.snippet || '', 180) }),
        ]));
      });
    }

    body.appendChild(el('div', { class: 'report-layout' }, [
      el('div', { class: 'card', style: { margin: '0' } }, [
        el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '报告正文' })),
        el('div', { class: 'card-body' }, mdHost),
      ]),
      el('div', { class: 'card', style: { margin: '0' } }, [
        el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: `引用列表（${citations.length}）` })),
        el('div', { class: 'card-body' }, citeHost),
      ]),
    ]));
  }

  /* ---------------- 导出 ---------------- */

  /** 导出报告（md / docx） */
  async function exportReport(report, format) {
    const name = `${report.code || report.id}.${format}`;
    try {
      await downloadFile(`/reports/${report.id}/export?format=${format}`, name);
      toast(`已导出 ${format.toUpperCase()} 文件`, 'ok');
    } catch (err) {
      // Markdown 导出失败时，尝试用前端已有的正文兜底下载
      if (format === 'md' && report.markdown) {
        const blob = new Blob([report.markdown], { type: 'text/markdown;charset=utf-8' });
        const href = URL.createObjectURL(blob);
        const a = el('a', { href, download: name });
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(href), 2000);
        toast('已使用本地正文导出 Markdown', 'warn');
      }
    }
  }

  /* ---------------- 生成报告 ---------------- */

  /** 生成报告弹窗 */
  function openGenerateDialog() {
    if (!inspections.length) {
      toast('暂无可关联的检验批次，请先录入检验数据', 'warn');
    }

    const typeSelect = select(REPORT_TYPES, '8d');
    const inspectionSelect = select(
      [{ value: '', label: '不关联批次' }].concat(inspections.map((i) => ({
        value: i.id, label: `${i.product || '-'} / ${i.batch_no || i.code || i.id}`,
      }))),
      '',
    );
    const titleInput = input({ placeholder: '留空则自动生成标题' });
    const defectInput = input({ placeholder: '如：尺寸超差（8D / CAPA 报告使用）' });
    const phenomInput = textarea({ placeholder: '问题现象描述（8D / CAPA 报告使用）' });

    /* 知识库范围多选 */
    const kbChecks = el('div', { class: 'row' });
    kbList.forEach((kb) => {
      const cb = el('input', { type: 'checkbox', value: kb.id });
      kbChecks.appendChild(el('label', { class: 'checkbox-inline' }, [cb, el('span', { text: kb.name })]));
    });
    if (!kbList.length) kbChecks.appendChild(el('span', { class: 'muted', style: { fontSize: '12px' }, text: '暂无知识库' }));

    const body = el('form', { class: 'form-grid', onsubmit: (e) => e.preventDefault() }, [
      field('报告类型', typeSelect, true),
      field('关联检验批次', inspectionSelect),
      field('报告标题', titleInput, false, true),
      field('知识库范围', kbChecks, false, true),
      field('不良类型', defectInput),
      field('问题现象', phenomInput, false, true),
    ]);

    modal({
      title: '生成质量报告',
      body,
      width: 'wide',
      actions: [
        { label: '取消', kind: 'btn-ghost' },
        {
          label: '生成',
          kind: 'btn-primary',
          onClick: async () => {
            const kbIds = Array.from(kbChecks.querySelectorAll('input:checked')).map((cb) => cb.value);
            const extra = {};
            if (defectInput.value.trim()) extra.defect_type = defectInput.value.trim();
            if (phenomInput.value.trim()) extra.phenomenon = phenomInput.value.trim();
            if (inspectionSelect.value) {
              const ins = inspections.find((i) => i.id === inspectionSelect.value);
              if (ins) {
                extra.product = ins.product || '';
                extra.line = ins.line || '';
                extra.batch_no = ins.batch_no || '';
                extra.quantity = ins.quantity || 0;
              }
            }
            const payload = {
              report_type: typeSelect.value,
              inspection_id: inspectionSelect.value || null,
              title: titleInput.value.trim() || null,
              kb_ids: kbIds,
              extra,
            };
            const created = await post('/reports', payload);
            toast('报告生成成功', 'ok');
            await loadReports();
            if (created?.id) openReport(created.id);
            return true;
          },
        },
      ],
    });
  }

  /* ---------------- 初始化 ---------------- */
  try {
    const [ins, kbs] = await Promise.all([
      get('/inspections').catch(() => []),
      get('/knowledge-bases').catch(() => []),
    ]);
    inspections = ins || [];
    kbList = kbs || [];
  } catch (err) { /* 忽略 */ }

  await loadReports();
}
