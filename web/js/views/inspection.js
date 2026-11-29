/**
 * views/inspection.js —— 检验数据
 * 接口：/inspections、/inspections/{id}、/inspections/{id}/summary、/inspections/{id}/spc
 * 功能：批次列表（客户端分页/滚动加载）、新建批次（动态检验项表格）、自动判定结果展示、
 *       详情页 X-bar 控制图、CPK 过程能力卡片、不良类型分布。
 */
import { get, post, del } from '../api.js';
import {
  el, clear, toast, modal, confirmDialog, dataTable, emptyState, skeleton,
  field, input, select, textarea, badge, judgmentBadge, cpkKind, fmtNum, fmtPct, fmtDateTime,
} from '../ui.js';
import { xbarChart, donutChart, computeXbarLimits, PALETTE } from '../charts.js';

/** 列表每页显示条数（后端 /inspections 未定义分页参数，故在前端做分段加载） */
const PAGE_SIZE = 12;

/**
 * 渲染检验数据视图
 * @param {HTMLElement} container 视图容器
 */
export async function render(container) {
  clear(container);

  let inspections = [];
  let shown = PAGE_SIZE;
  let currentId = null;

  /**
   * 导入真实检验数据 CSV，并展示导入报告
   */
  async function openImportDialog() {
    const picker = el('input', { type: 'file', accept: '.csv,text/csv' });
    picker.style.display = 'none';
    const body = el('div', { class: 'stack' }, [
      el('div', { class: 'info-note', text: '支持企业自有表头（如 检验单号 / 检验项目 / 实测值 / 下限 / 上限），系统会自动映射、清洗脏数据并给出导入报告。' }),
      picker,
    ]);
    const { modal } = await import('../ui.js');
    const dialog = modal({
      title: '导入真实检验数据 CSV',
      body,
      actions: [
        { label: '取消' },
        {
          label: '选择文件并导入',
          kind: 'primary',
          onClick: () => {
            if (!picker.files || !picker.files.length) {
              toast('请先选择 CSV 文件', 'warn');
              return false;
            }
            const form = new FormData();
            form.append('file', picker.files[0]);
            post('/inspections/import', form)
              .then((result) => {
                dialog.close();
                showImportReport(result);
                loadList();
              })
              .catch((err) => toast(err?.message || '导入失败', 'error'));
            return false;
          },
        },
      ],
    });
  }

  /**
   * 渲染导入报告
   * @param {object} result 接口返回
   */
  async function showImportReport(result) {
    const report = result.report || {};
    const issues = report.issues || [];
    const errors = issues.filter((item) => item.severity === 'error');
    const warns = issues.filter((item) => item.severity === 'warn');
    const issueRows = (list) => list.slice(0, 20).map((item) => el('div', { class: 'spc-row' }, [
      el('span', { class: 'cap-label', text: `第 ${item.row} 行` }),
      el('span', { class: 'cap-value', text: `${item.column || ''}：${item.reason || ''}` }),
    ]));
    const body = el('div', { class: 'stack' }, [
      el('div', { class: 'kpi-grid' }, [
        el('div', { class: 'kpi ok' }, [
          el('div', { class: 'kpi-label', text: '导入批次' }),
          el('div', { class: 'kpi-value', text: String(report.imported_batches ?? 0) }),
        ]),
        el('div', { class: 'kpi info' }, [
          el('div', { class: 'kpi-label', text: '导入检验项' }),
          el('div', { class: 'kpi-value', text: String(report.imported_items ?? 0) }),
        ]),
        el('div', { class: 'kpi danger' }, [
          el('div', { class: 'kpi-label', text: '跳过行' }),
          el('div', { class: 'kpi-value', text: String(report.skipped_rows ?? 0) }),
        ]),
        el('div', { class: 'kpi warn' }, [
          el('div', { class: 'kpi-label', text: '问题条数' }),
          el('div', { class: 'kpi-value', text: String(issues.length) }),
        ]),
      ]),
      errors.length
        ? el('div', { class: 'stack' }, [
          el('div', { class: 'card-title', text: `错误（${errors.length}）` }),
          ...issueRows(errors),
        ])
        : null,
      warns.length
        ? el('div', { class: 'stack' }, [
          el('div', { class: 'card-title', text: `提示（${warns.length}）` }),
          ...issueRows(warns),
        ])
        : null,
    ]);
    const { modal } = await import('../ui.js');
    modal({ title: '导入报告', body, width: 'wide', actions: [{ label: '关闭' }] });
  }

  /* ---------------- 页面头 ---------------- */
  container.appendChild(el('div', { class: 'page-head' }, [
    el('div', {}, [
      el('div', { class: 'page-title', text: '检验数据' }),
      el('div', { class: 'page-sub', text: '录入检验批次，系统按公差自动判定并计算过程能力' }),
    ]),
    el('div', { class: 'page-actions' }, [
      el('button', { class: 'btn btn-sm', type: 'button', onclick: openImportDialog }, '导入真实数据 CSV'),
      el('button', { class: 'btn btn-sm btn-primary', type: 'button', onclick: openCreateDialog }, '新建检验批次'),
    ]),
  ]));

  /* ---------------- 布局 ---------------- */
  const listBox = el('div', { class: 'scroll-y', style: { maxHeight: 'calc(100vh - 170px)' } });
  const listPanel = el('div', { class: 'card' }, [
    el('div', { class: 'card-head' }, [
      el('div', { class: 'card-title', text: '检验批次' }),
      el('button', { class: 'btn btn-sm btn-ghost', type: 'button', onclick: () => loadList() }, '刷新'),
    ]),
    listBox,
  ]);

  const detailBox = el('div', { class: 'card' }, [
    el('div', { class: 'card-body' }, emptyState('请选择左侧检验批次', '点击列表项查看 SPC 控制图与过程能力')),
  ]);

  container.appendChild(el('div', {
    style: { display: 'grid', gridTemplateColumns: 'minmax(300px, 360px) 1fr', gap: '16px', alignItems: 'start' },
  }, [listPanel, detailBox]));

  /* ---------------- 列表 ---------------- */

  /** 载入批次列表 */
  async function loadList() {
    clear(listBox);
    listBox.appendChild(el('div', { class: 'card-body' }, skeleton(6)));
    try {
      inspections = (await get('/inspections')) || [];
      shown = PAGE_SIZE;
      renderList();
    } catch (err) {
      clear(listBox);
      listBox.appendChild(emptyState('批次列表加载失败', err?.message));
    }
  }

  /** 渲染当前已展示的批次与「加载更多」 */
  function renderList() {
    clear(listBox);
    if (!inspections.length) {
      listBox.appendChild(emptyState('暂无检验批次', '点击右上角「新建检验批次」录入数据'));
      return;
    }
    inspections.slice(0, shown).forEach((ins) => {
      const items = ins.items || [];
      const ng = items.filter((i) => i.judgment === 'ng').length;
      const ok = items.filter((i) => i.judgment === 'ok').length;
      const item = el('div', { class: `list-item${ins.id === currentId ? ' on' : ''}` }, [
        el('div', { style: { minWidth: '0' } }, [
          el('div', { class: 't', text: ins.product || ins.code || '未命名批次' }),
          el('div', { class: 's', text: `${ins.batch_no || '-'} ｜ ${ins.line || '-'} ｜ ${fmtDateTime(ins.created_at)}` }),
          el('div', { class: 'row', style: { marginTop: '5px', gap: '6px' } }, [
            badge(`OK ${ok}`, 'ok'),
            ng ? badge(`NG ${ng}`, 'danger') : badge('NG 0', 'muted'),
            el('span', { class: 'tag-inline', text: `数量 ${ins.quantity ?? 0}` }),
          ]),
        ]),
        el('span', { class: 'tag-inline', text: ins.code || '' }),
      ]);
      item.addEventListener('click', () => selectInspection(ins.id));
      listBox.appendChild(item);
    });

    if (shown < inspections.length) {
      const more = el('button', { class: 'btn btn-sm btn-ghost', type: 'button', style: { margin: '10px', width: 'calc(100% - 20px)' } },
        `加载更多（剩余 ${inspections.length - shown}）`);
      more.addEventListener('click', () => { shown += PAGE_SIZE; renderList(); });
      listBox.appendChild(more);
    }
  }

  /* ---------------- 详情 ---------------- */

  /** 选中并加载某个批次的详情 */
  async function selectInspection(id) {
    currentId = id;
    renderList();
    clear(detailBox);
    detailBox.appendChild(el('div', { class: 'card-body' }, skeleton(8)));
    try {
      const [ins, summary, spc] = await Promise.all([
        get(`/inspections/${id}`),
        get(`/inspections/${id}/summary`, null, { silent: true }).catch(() => null),
        get(`/inspections/${id}/spc`, null, { silent: true }).catch(() => null),
      ]);
      renderDetail(ins, summary, spc);
    } catch (err) {
      clear(detailBox);
      detailBox.appendChild(el('div', { class: 'card-body' }, emptyState('详情加载失败', err?.message)));
    }
  }

  /** 渲染批次详情 */
  function renderDetail(ins, summary, spc) {
    clear(detailBox);
    const items = ins.items || [];

    /* 头部信息 */
    const head = el('div', { class: 'card-head' }, [
      el('div', {}, [
        el('div', { class: 'card-title', text: `${ins.product || '未命名批次'} · ${ins.batch_no || ins.code || ''}` }),
        el('div', { class: 'tag-inline', text: `产线：${ins.line || '-'} ｜ 产品编号：${ins.product_no || '-'} ｜ 数量：${ins.quantity ?? 0} ｜ 操作员：${ins.operator || '-'} ｜ 创建：${fmtDateTime(ins.created_at)}` }),
      ]),
      el('button', { class: 'btn btn-sm btn-danger', type: 'button', onclick: () => removeInspection(ins) }, '删除批次'),
    ]);
    detailBox.appendChild(head);

    const body = el('div', { class: 'card-body' });
    detailBox.appendChild(body);

    /* 汇总 KPI */
    const total = summary?.total ?? items.length;
    const ok = summary?.ok ?? items.filter((i) => i.judgment === 'ok').length;
    const ng = summary?.ng ?? items.filter((i) => i.judgment === 'ng').length;
    const passRate = summary?.pass_rate ?? (total ? (ok / total) * 100 : null);

    body.appendChild(el('div', { class: 'kpi-grid', style: { marginBottom: '16px' } }, [
      el('div', { class: 'kpi' }, [el('div', { class: 'kpi-label', text: '检验项总数' }), el('div', { class: 'kpi-value', text: String(total) })]),
      el('div', { class: 'kpi ok' }, [el('div', { class: 'kpi-label', text: '合格 OK' }), el('div', { class: 'kpi-value', text: String(ok) })]),
      el('div', { class: 'kpi danger' }, [el('div', { class: 'kpi-label', text: '不合格 NG' }), el('div', { class: 'kpi-value', text: String(ng) })]),
      el('div', { class: 'kpi' }, [el('div', { class: 'kpi-label', text: '批次合格率' }), el('div', { class: 'kpi-value', text: fmtPct(passRate) })]),
    ]));

    /* SPC 结论与警告 */
    if (spc?.warnings?.length) {
      body.appendChild(el('div', { class: 'stack', style: { marginBottom: '14px' } },
        spc.warnings.map((w) => el('div', { class: 'warn-note', text: `⚠ ${w}` }))));
    }

    /* 检验特性：控制图 + 能力卡片 */
    const characteristics = spc?.characteristics || [];
    if (characteristics.length) {
      body.appendChild(el('div', { class: 'card-title', style: { marginBottom: '10px' }, text: '检验特性 / SPC 控制图' }));
      characteristics.forEach((ch) => {
        const limits = computeXbarLimits(ch.points || [], 5);
        const cl = ch.cl ?? limits.cl;
        const ucl = ch.ucl ?? limits.ucl;
        const lcl = ch.lcl ?? limits.lcl;

        const chartBox = el('div', { class: 'chart-box' });
        const capBox = el('div', { class: 'cap-grid' });

        const kind = cpkKind(ch.cpk);
        const capItems = [
          { label: 'CPK', value: fmtNum(ch.cpk, 2), kind },
          { label: 'CP', value: fmtNum(ch.cp, 2), kind: cpkKind(ch.cp) },
          { label: '均值', value: fmtNum(ch.mean, 3) },
          { label: '标准差', value: fmtNum(ch.std, 4) },
          { label: 'PPM', value: fmtNum(ch.ppm, 1) },
          { label: '超规数', value: String(ch.out_of_spec ?? 0) },
          { label: 'LSL', value: ch.lsl === null || ch.lsl === undefined ? '-' : fmtNum(ch.lsl, 3) },
          { label: 'USL', value: ch.usl === null || ch.usl === undefined ? '-' : fmtNum(ch.usl, 3) },
        ];
        capItems.forEach((it) => {
          capBox.appendChild(el('div', { class: 'cap-item' }, [
            el('div', { class: 'cap-label', text: it.label }),
            el('div', { class: 'cap-value', text: it.value, style: it.kind === 'ok' ? { color: 'var(--ok)' } : it.kind === 'warn' ? { color: 'var(--warn)' } : it.kind === 'danger' ? { color: 'var(--danger)' } : {} }),
          ]));
        });

        const violations = (ch.violations || []).length;
        body.appendChild(el('div', { class: 'card', style: { marginBottom: '14px' } }, [
          el('div', { class: 'card-head' }, [
            el('div', { class: 'card-title', text: `${ch.characteristic || '未命名特性'}${ch.unit ? `（${ch.unit}）` : ''}` }),
            el('div', { class: 'row' }, [
              badge(`CPK ${fmtNum(ch.cpk, 2)}`, kind),
              violations ? badge(`控制图异常 ${violations}`, 'danger') : badge('控制图正常', 'ok'),
            ]),
          ]),
          el('div', { class: 'card-body' }, [
            el('div', { class: 'spc-row' }, [
              el('div', {}, chartBox),
              el('div', {}, [
                capBox,
                el('div', { class: 'info-note', style: { marginTop: '10px' }, text: `控制限：CL ${fmtNum(cl, 3)} ｜ UCL ${fmtNum(ucl, 3)} ｜ LCL ${fmtNum(lcl, 3)}（子组容量 5，由 R-bar/d2 估计组内标准差）` }),
              ]),
            ]),
          ]),
        ]));

        xbarChart(chartBox, {
          points: ch.points || [],
          cl, ucl, lcl,
          unit: ch.unit || '',
          title: `${ch.characteristic || ''} X-bar 控制图`,
        });
      });
    } else {
      body.appendChild(el('div', { class: 'card-body' }, emptyState('暂无 SPC 数据', '该批次可能尚未录入实测值')));
    }

    /* 不良类型分布 */
    const defectCount = {};
    items.forEach((i) => {
      const key = (i.defect_type || '').trim() || '未分类';
      defectCount[key] = (defectCount[key] || 0) + 1;
    });
    const defectData = Object.entries(defectCount)
      .map(([label, value]) => ({ label, value }))
      .sort((a, b) => b.value - a.value);
    if (defectData.length) {
      const donutBox = el('div', { class: 'chart-box' });
      body.appendChild(el('div', { class: 'card', style: { marginBottom: '14px' } }, [
        el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '不良类型分布' })),
        el('div', { class: 'card-body' }, donutBox),
      ]));
      donutChart(donutBox, { data: defectData, centerLabel: '不良项' });
    }

    /* 判定明细 */
    body.appendChild(el('div', { class: 'card-title', style: { margin: '4px 0 10px' }, text: '检验项判定明细' }));
    body.appendChild(dataTable({
      columns: [
        { key: 'characteristic', title: '检验特性', render: (r) => r.characteristic || '-' },
        { key: 'nominal', title: '名义值', align: 'right', render: (r) => fmtNum(r.nominal, 3) },
        { key: 'tol_lower', title: '下限 LSL', align: 'right', render: (r) => fmtNum(r.tol_lower, 3) },
        { key: 'tol_upper', title: '上限 USL', align: 'right', render: (r) => fmtNum(r.tol_upper, 3) },
        { key: 'measured', title: '实测值', align: 'right', render: (r) => fmtNum(r.measured, 3) },
        { key: 'unit', title: '单位', align: 'center', render: (r) => r.unit || '-' },
        { key: 'judgment', title: '判定', align: 'center', render: (r) => judgmentBadge(r.judgment) },
        { key: 'defect_type', title: '不良类型', align: 'center', render: (r) => (r.defect_type ? badge(r.defect_type, 'warn') : '-') },
        { key: 'note', title: '备注', className: 'dim', render: (r) => r.note || '-' },
      ],
      rows: items,
      empty: '该批次暂无检验项',
    }));

    /* SPC 文字结论 */
    if (spc?.narrative) {
      body.appendChild(el('div', { class: 'card', style: { marginTop: '14px' } }, [
        el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: 'SPC 智能解读' })),
        el('div', { class: 'card-body' }, [el('div', { class: 'md', text: spc.narrative })]),
      ]));
    }
  }

  /** 删除批次 */
  async function removeInspection(ins) {
    const ok = await confirmDialog(`确定删除检验批次「${ins.product || ins.code}」？`, { danger: true, okText: '删除' });
    if (!ok) return;
    try {
      await del(`/inspections/${ins.id}`);
      toast('批次已删除', 'ok');
      if (currentId === ins.id) { currentId = null; clear(detailBox); detailBox.appendChild(el('div', { class: 'card-body' }, emptyState('请选择左侧检验批次'))); }
      loadList();
    } catch (err) { /* api 已提示 */ }
  }

  /* ---------------- 新建批次 ---------------- */

  /** 新建检验批次弹窗（含动态检验项表格） */
  function openCreateDialog() {
    const productInput = input({ placeholder: '如：主轴 A' });
    const productNoInput = input({ placeholder: '如：PN-10023' });
    const lineInput = input({ placeholder: '如：一号加工线' });
    const batchInput = input({ placeholder: '如：B20231120-01' });
    const qtyInput = input({ type: 'number', min: '0', value: '1' });
    const operatorInput = input({ placeholder: '检验员姓名' });
    const noteInput = textarea({ placeholder: '备注（可选）' });

    /* 动态检验项表格 */
    const itemsBody = el('tbody');
    const itemsTable = el('table', { class: 'dyn-table' }, [
      el('thead', {}, el('tr', {}, [
        el('th', { text: '检验特性' }),
        el('th', { text: '名义值' }),
        el('th', { text: '下限' }),
        el('th', { text: '上限' }),
        el('th', { text: '实测值' }),
        el('th', { text: '单位' }),
        el('th', { text: '不良类型' }),
        el('th', { text: '' }),
      ])),
      itemsBody,
    ]);

    /** 新增一行检验项 */
    function addItemRow(values = {}) {
      const inputs = {};
      const row = el('tr');
      const defs = [
        { key: 'characteristic', type: 'text', ph: '如 Φ50h7', w: '' },
        { key: 'nominal', type: 'number', ph: '50', w: '92px' },
        { key: 'tol_lower', type: 'number', ph: '49.961', w: '92px' },
        { key: 'tol_upper', type: 'number', ph: '50.000', w: '92px' },
        { key: 'measured', type: 'number', ph: '49.98', w: '92px' },
        { key: 'unit', type: 'text', ph: 'mm', w: '68px' },
        { key: 'defect_type', type: 'text', ph: '尺寸超差', w: '110px' },
      ];
      defs.forEach((def) => {
        const ctrl = input({ type: def.type, placeholder: def.ph, step: 'any' });
        if (values[def.key] !== undefined && values[def.key] !== null) ctrl.value = values[def.key];
        if (def.w) ctrl.style.width = def.w;
        inputs[def.key] = ctrl;
        row.appendChild(el('td', {}, ctrl));
      });
      const delBtn = el('button', { class: 'del-row', type: 'button', title: '删除该行' }, '×');
      delBtn.addEventListener('click', () => row.remove());
      row.appendChild(el('td', {}, delBtn));
      row.dataset.inputs = '1';
      itemsBody.appendChild(row);
      row.__inputs = inputs;
      return inputs;
    }

    const addBtn = el('button', { class: 'btn btn-sm', type: 'button' }, '+ 添加检验项');
    addBtn.addEventListener('click', () => addItemRow());

    addItemRow({ characteristic: 'Φ50h7', nominal: '50', tol_lower: '49.961', tol_upper: '50.000', measured: '49.98', unit: 'mm' });
    addItemRow({ characteristic: '同轴度', nominal: '0.02', tol_lower: '0', tol_upper: '0.02', measured: '0.008', unit: 'mm' });

    /** 收集检验项数据 */
    function collectItems() {
      const list = [];
      Array.from(itemsBody.children).forEach((row) => {
        const inputs = row.__inputs || {};
        const characteristic = (inputs.characteristic?.value || '').trim();
        if (!characteristic) return;
        const numOrNull = (v) => {
          const s = (v || '').trim();
          if (s === '') return null;
          const n = Number(s);
          return Number.isFinite(n) ? n : null;
        };
        list.push({
          characteristic,
          nominal: numOrNull(inputs.nominal?.value),
          tol_lower: numOrNull(inputs.tol_lower?.value),
          tol_upper: numOrNull(inputs.tol_upper?.value),
          measured: numOrNull(inputs.measured?.value),
          unit: (inputs.unit?.value || 'mm').trim(),
          defect_type: (inputs.defect_type?.value || '').trim(),
          note: '',
        });
      });
      return list;
    }

    const body = el('form', { class: 'form-grid', onsubmit: (e) => e.preventDefault() }, [
      field('产品名称', productInput, true),
      field('产品编号', productNoInput),
      field('产线', lineInput),
      field('批次号', batchInput, true),
      field('数量', qtyInput),
      field('检验员', operatorInput),
      field('备注', noteInput, false, true),
    ]);

    const itemsCard = el('div', { class: 'card', style: { marginTop: '6px' } }, [
      el('div', { class: 'card-head' }, [
        el('div', { class: 'card-title', text: '检验项' }),
        addBtn,
      ]),
      el('div', { class: 'card-body tight' }, el('div', { class: 'table-wrap' }, itemsTable)),
    ]);

    modal({
      title: '新建检验批次',
      body: el('div', {}, [body, itemsCard]),
      width: 'xwide',
      actions: [
        { label: '取消', kind: 'btn-ghost' },
        {
          label: '提交并判定',
          kind: 'btn-primary',
          onClick: async () => {
            const product = productInput.value.trim();
            const batchNo = batchInput.value.trim();
            if (!product) { toast('请填写产品名称', 'warn'); return false; }
            if (!batchNo) { toast('请填写批次号', 'warn'); return false; }
            const items = collectItems();
            if (!items.length) { toast('请至少录入一个检验项', 'warn'); return false; }

            const payload = {
              product,
              product_no: productNoInput.value.trim(),
              line: lineInput.value.trim(),
              batch_no: batchNo,
              quantity: Number(qtyInput.value) || 0,
              operator: operatorInput.value.trim(),
              note: noteInput.value.trim(),
              items,
            };
            const created = await post('/inspections', payload);
            toast('批次已提交，系统已完成自动判定', 'ok');
            showJudgment(created);
            loadList();
            if (created?.id) selectInspection(created.id);
            return true;
          },
        },
      ],
    });
  }

  /** 展示自动判定结果 */
  function showJudgment(ins) {
    const items = ins?.items || [];
    const body = el('div');
    if (!items.length) {
      body.appendChild(emptyState('暂无判定结果'));
    } else {
      const okCount = items.filter((i) => i.judgment === 'ok').length;
      const ngCount = items.filter((i) => i.judgment === 'ng').length;
      body.appendChild(el('div', { class: 'kpi-grid', style: { marginBottom: '14px' } }, [
        el('div', { class: 'kpi' }, [el('div', { class: 'kpi-label', text: '检验项' }), el('div', { class: 'kpi-value', text: String(items.length) })]),
        el('div', { class: 'kpi ok' }, [el('div', { class: 'kpi-label', text: '合格 OK' }), el('div', { class: 'kpi-value', text: String(okCount) })]),
        el('div', { class: 'kpi danger' }, [el('div', { class: 'kpi-label', text: '不合格 NG' }), el('div', { class: 'kpi-value', text: String(ngCount) })]),
      ]));
      body.appendChild(dataTable({
        columns: [
          { key: 'characteristic', title: '检验特性', render: (r) => r.characteristic || '-' },
          { key: 'nominal', title: '名义值', align: 'right', render: (r) => fmtNum(r.nominal, 3) },
          { key: 'tol_lower', title: '下限', align: 'right', render: (r) => fmtNum(r.tol_lower, 3) },
          { key: 'tol_upper', title: '上限', align: 'right', render: (r) => fmtNum(r.tol_upper, 3) },
          { key: 'measured', title: '实测值', align: 'right', render: (r) => fmtNum(r.measured, 3) },
          { key: 'unit', title: '单位', align: 'center', render: (r) => r.unit || '-' },
          { key: 'judgment', title: '判定', align: 'center', render: (r) => judgmentBadge(r.judgment) },
          { key: 'defect_type', title: '不良类型', align: 'center', render: (r) => (r.defect_type ? badge(r.defect_type, 'warn') : '-') },
        ],
        rows: items,
        empty: '暂无检验项',
      }));
    }
    modal({ title: `自动判定结果 · ${ins?.product || ''} ${ins?.batch_no || ''}`, body, width: 'wide' });
  }

  /* ---------------- 初始化 ---------------- */
  await loadList();
}
