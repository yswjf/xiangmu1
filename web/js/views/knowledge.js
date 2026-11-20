/**
 * views/knowledge.js —— 知识库管理
 * 接口：/knowledge-bases、/documents、/documents/text、/documents/{id}/chunks、/documents/{id}/status
 * 功能：知识库增删查、文档上传（multipart：file + kb_id）、纯文本新增文档、
 *       文档状态徽章、分块预览、删除；上传后每 2 秒轮询文档状态直至 ready/failed。
 */
import { get, post, del, upload } from '../api.js';
import {
  el, clear, toast, modal, confirmDialog, dataTable, emptyState, skeleton,
  field, input, select, textarea, badge, docStatusBadge, fmtDateTime,
} from '../ui.js';

/** 文档状态过滤项 */
const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'ready', label: '就绪 ready' },
  { value: 'pending', label: '待解析 pending' },
  { value: 'parsing', label: '解析中 parsing' },
  { value: 'indexing', label: '索引中 indexing' },
  { value: 'failed', label: '失败 failed' },
];

/**
 * 渲染知识库管理视图
 * @param {HTMLElement} container 视图容器
 * @returns {Function} 清理函数（停止状态轮询）
 */
export async function render(container) {
  clear(container);

  /* ---------------- 页面头 ---------------- */
  const head = el('div', { class: 'page-head' }, [
    el('div', {}, [
      el('div', { class: 'page-title', text: '知识库管理' }),
      el('div', { class: 'page-sub', text: '维护规范、工艺与检验标准文档，供检索问答与报告引用' }),
    ]),
    el('div', { class: 'page-actions' }, [
      el('button', { class: 'btn btn-sm', type: 'button', onclick: openKbDialog }, '新建知识库'),
      el('button', { class: 'btn btn-sm', type: 'button', onclick: openUploadDialog }, '上传文档'),
      el('button', { class: 'btn btn-sm btn-primary', type: 'button', onclick: openTextDialog }, '新增文本文档'),
    ]),
  ]);
  container.appendChild(head);

  /* ---------------- 选项卡 ---------------- */
  const tabs = el('div', { class: 'tabs' });
  const kbTab = el('button', { class: 'tab on', type: 'button' }, '知识库');
  const docTab = el('button', { class: 'tab', type: 'button' }, '文档');
  tabs.appendChild(kbTab);
  tabs.appendChild(docTab);
  container.appendChild(tabs);

  const kbPanel = el('div');
  const docPanel = el('div', { class: 'hidden' });
  container.appendChild(kbPanel);
  container.appendChild(docPanel);

  kbTab.addEventListener('click', () => switchTab('kb'));
  docTab.addEventListener('click', () => switchTab('doc'));

  function switchTab(which) {
    const isKb = which === 'kb';
    kbTab.classList.toggle('on', isKb);
    docTab.classList.toggle('on', !isKb);
    kbPanel.classList.toggle('hidden', !isKb);
    docPanel.classList.toggle('hidden', isKb);
  }

  /* ---------------- 运行时状态 ---------------- */
  let kbList = [];
  const polling = new Map();          // doc_id -> 文档标题
  let pollTimer = null;

  /** 停止轮询（视图离开时由 app.js 调用） */
  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  /* ---------------- 知识库面板 ---------------- */

  /** 载入知识库列表 */
  async function loadKb() {
    clear(kbPanel);
    kbPanel.appendChild(el('div', { class: 'card' }, [el('div', { class: 'card-body' }, skeleton(4))]));
    try {
      kbList = (await get('/knowledge-bases')) || [];
      clear(kbPanel);
      const table = dataTable({
        columns: [
          { key: 'name', title: '名称', render: (r) => el('b', { text: r.name || '—' }) },
          { key: 'domain', title: '领域', render: (r) => badge(r.domain || '通用', 'primary'), align: 'center' },
          { key: 'description', title: '描述', render: (r) => r.description || '-', className: 'dim' },
          { key: 'document_count', title: '文档数', align: 'right', render: (r) => String(r.document_count ?? 0) },
          { key: 'chunk_count', title: '分块数', align: 'right', render: (r) => String(r.chunk_count ?? 0) },
          { key: 'created_at', title: '创建时间', render: (r) => fmtDateTime(r.created_at), className: 'dim' },
          {
            key: 'ops',
            title: '操作',
            align: 'right',
            render: (r) => {
              const wrap = el('div', { class: 'tbl-actions' });
              const viewBtn = el('button', { class: 'btn btn-sm btn-ghost', type: 'button' }, '查看文档');
              viewBtn.addEventListener('click', () => {
                switchTab('doc');
                docFilterKb.value = r.id;
                loadDocs();
              });
              const delBtn = el('button', { class: 'btn btn-sm btn-danger', type: 'button' }, '删除');
              delBtn.addEventListener('click', async () => {
                const ok = await confirmDialog(`确定删除知识库「${r.name}」及其全部文档？`, { danger: true, okText: '删除' });
                if (!ok) return;
                try {
                  await del(`/knowledge-bases/${r.id}`);
                  toast('知识库已删除', 'ok');
                  loadKb();
                } catch (err) { /* api 已提示 */ }
              });
              wrap.appendChild(viewBtn);
              wrap.appendChild(delBtn);
              return wrap;
            },
          },
        ],
        rows: kbList,
        empty: '暂无知识库，点击右上角「新建知识库」开始',
      });
      kbPanel.appendChild(el('div', { class: 'card' }, [
        el('div', { class: 'card-head' }, [
          el('div', { class: 'card-title', text: `知识库列表（${kbList.length}）` }),
        ]),
        el('div', { class: 'card-body tight' }, table),
      ]));
      refreshKbOptions();
    } catch (err) {
      clear(kbPanel);
      kbPanel.appendChild(el('div', { class: 'card' }, el('div', { class: 'card-body' }, emptyState('知识库加载失败', err?.message))));
    }
  }

  /** 新建知识库弹窗 */
  function openKbDialog() {
    const nameInput = input({ placeholder: '如：机加工检验规范', maxlength: '128' });
    const domainInput = input({ placeholder: '如：机加工' });
    const descInput = textarea({ placeholder: '用途说明（可选）' });

    const body = el('form', { class: 'form-grid', onsubmit: (e) => e.preventDefault() }, [
      field('名称', nameInput, true),
      field('领域', domainInput),
      field('描述', descInput, false, true),
    ]);

    modal({
      title: '新建知识库',
      body,
      actions: [
        { label: '取消', kind: 'btn-ghost' },
        {
          label: '创建',
          kind: 'btn-primary',
          onClick: async () => {
            const name = nameInput.value.trim();
            if (!name) { toast('请填写知识库名称', 'warn'); return false; }
            await post('/knowledge-bases', {
              name,
              description: descInput.value.trim(),
              domain: domainInput.value.trim() || '通用',
            });
            toast('知识库创建成功', 'ok');
            loadKb();
          },
        },
      ],
    });
  }

  /* ---------------- 文档面板 ---------------- */

  const docFilterKb = select([{ value: '', label: '全部知识库' }], '');
  const docFilterStatus = select(STATUS_OPTIONS, '');
  const docSearch = input({ placeholder: '按标题 / 文档编号过滤', type: 'search' });

  const toolbar = el('div', { class: 'toolbar' }, [
    docFilterKb,
    docFilterStatus,
    el('div', { class: 'grow' }, docSearch),
    el('button', { class: 'btn btn-sm', type: 'button', onclick: () => loadDocs() }, '查询'),
  ]);
  const docCard = el('div', { class: 'card' });
  docPanel.appendChild(toolbar);
  docPanel.appendChild(docCard);

  docFilterKb.addEventListener('change', () => loadDocs());
  docFilterStatus.addEventListener('change', () => loadDocs());
  docSearch.addEventListener('keydown', (e) => { if (e.key === 'Enter') loadDocs(); });

  /** 刷新知识库下拉选项 */
  function refreshKbOptions() {
    const current = docFilterKb.value;
    clear(docFilterKb);
    docFilterKb.appendChild(el('option', { value: '', text: '全部知识库' }));
    kbList.forEach((kb) => {
      docFilterKb.appendChild(el('option', { value: kb.id, text: `${kb.name}（${kb.document_count ?? 0}）` }));
    });
    docFilterKb.value = kbList.some((kb) => kb.id === current) ? current : '';
  }

  /** 载入文档列表 */
  async function loadDocs() {
    clear(docCard);
    docCard.appendChild(el('div', { class: 'card-body' }, skeleton(4)));
    try {
      const params = {};
      if (docFilterKb.value) params.kb_id = docFilterKb.value;
      if (docFilterStatus.value) params.status = docFilterStatus.value;
      let docs = (await get('/documents', params)) || [];

      const keyword = docSearch.value.trim().toLowerCase();
      if (keyword) {
        docs = docs.filter((d) => `${d.title || ''} ${d.doc_no || ''} ${d.filename || ''}`.toLowerCase().includes(keyword));
      }

      clear(docCard);
      const table = dataTable({
        columns: [
          { key: 'title', title: '文档标题', render: (r) => el('span', {}, [el('b', { text: r.title || '—' }), r.doc_no ? el('div', { class: 'tag-inline', text: r.doc_no }) : null]) },
          { key: 'kb_name', title: '所属知识库', render: (r) => r.kb_name || r.kb_id || '-', className: 'dim' },
          { key: 'status', title: '状态', align: 'center', render: (r) => docStatusBadge(r.status) },
          { key: 'chunk_count', title: '分块数', align: 'right', render: (r) => String(r.chunk_count ?? 0) },
          { key: 'source_type', title: '来源', align: 'center', render: (r) => badge(r.source_type || 'file', 'muted') },
          { key: 'created_at', title: '创建时间', render: (r) => fmtDateTime(r.created_at), className: 'dim' },
          {
            key: 'ops',
            title: '操作',
            align: 'right',
            render: (r) => {
              const wrap = el('div', { class: 'tbl-actions' });
              const chunkBtn = el('button', { class: 'btn btn-sm btn-ghost', type: 'button' }, '分块');
              chunkBtn.addEventListener('click', () => openChunks(r));
              const delBtn = el('button', { class: 'btn btn-sm btn-danger', type: 'button' }, '删除');
              delBtn.addEventListener('click', async () => {
                const ok = await confirmDialog(`确定删除文档「${r.title}」？`, { danger: true, okText: '删除' });
                if (!ok) return;
                try {
                  await del(`/documents/${r.id}`);
                  polling.delete(r.id);
                  toast('文档已删除', 'ok');
                  loadDocs();
                } catch (err) { /* api 已提示 */ }
              });
              wrap.appendChild(chunkBtn);
              wrap.appendChild(delBtn);
              return wrap;
            },
          },
        ],
        rows: docs,
        empty: '暂无文档',
      });
      docCard.appendChild(el('div', { class: 'card-head' }, [
        el('div', { class: 'card-title', text: `文档列表（${docs.length}）` }),
      ]));
      docCard.appendChild(el('div', { class: 'card-body tight' }, table));
    } catch (err) {
      clear(docCard);
      docCard.appendChild(el('div', { class: 'card-body' }, emptyState('文档加载失败', err?.message)));
    }
  }

  /** 文档上传弹窗（multipart：file + kb_id） */
  function openUploadDialog() {
    if (!kbList.length) {
      toast('请先创建知识库', 'warn');
      return;
    }
    const fileInput = el('input', { type: 'file', name: 'file', accept: '.pdf,.doc,.docx,.md,.txt,.csv' });
    const kbSelect = select(kbList.map((kb) => ({ value: kb.id, label: kb.name })), kbList[0]?.id);

    const body = el('div', {}, [
      field('目标知识库', kbSelect, true),
      field('选择文件', fileInput, true, true),
      el('div', { class: 'info-note', text: '上传后系统将自动解析、切块并建立索引，页面每 2 秒轮询处理进度。' }),
    ]);

    modal({
      title: '上传文档',
      body,
      actions: [
        { label: '取消', kind: 'btn-ghost' },
        {
          label: '开始上传',
          kind: 'btn-primary',
          onClick: async (close) => {
            const file = fileInput.files && fileInput.files[0];
            if (!file) { toast('请选择要上传的文件', 'warn'); return false; }
            const form = new FormData();
            form.append('file', file);                 // 契约要求字段名为 file
            form.append('kb_id', kbSelect.value);      // 契约要求字段名为 kb_id
            const doc = await upload('/documents', form);
            toast('上传成功，正在后台解析…', 'ok');
            close();
            if (doc && doc.id) {
              polling.set(doc.id, doc.title || file.name);
              startPolling();
            }
            loadDocs();
            return true;
          },
        },
      ],
    });
  }

  /** 新增纯文本文档 */
  function openTextDialog() {
    if (!kbList.length) {
      toast('请先创建知识库', 'warn');
      return;
    }
    const kbSelect = select(kbList.map((kb) => ({ value: kb.id, label: kb.name })), kbList[0]?.id);
    const titleInput = input({ placeholder: '如：QC-SPEC-001 尺寸检验规范' });
    const docNoInput = input({ placeholder: '如：QC-SPEC-001' });
    const versionInput = input({ placeholder: '如：V1.0' });
    const contentInput = textarea({ placeholder: '支持 Markdown 正文（建议使用 ## 标题分段，便于切块）' });
    contentInput.style.minHeight = '200px';

    const body = el('form', { class: 'form-grid', onsubmit: (e) => e.preventDefault() }, [
      field('目标知识库', kbSelect, true),
      field('文档标题', titleInput, true),
      field('文档编号', docNoInput),
      field('版本', versionInput),
      field('正文内容', contentInput, true, true),
    ]);

    modal({
      title: '新增文本文档',
      body,
      width: 'wide',
      actions: [
        { label: '取消', kind: 'btn-ghost' },
        {
          label: '保存',
          kind: 'btn-primary',
          onClick: async () => {
            const title = titleInput.value.trim();
            const content = contentInput.value.trim();
            if (!title) { toast('请填写文档标题', 'warn'); return false; }
            if (!content) { toast('请填写正文内容', 'warn'); return false; }
            await post('/documents/text', {
              kb_id: kbSelect.value,
              title,
              content,
              doc_no: docNoInput.value.trim(),
              version: versionInput.value.trim(),
            });
            toast('文档已创建，正在后台索引…', 'ok');
            loadDocs();
            return true;
          },
        },
      ],
    });
  }

  /** 查看文档分块 */
  async function openChunks(doc) {
    const body = el('div', {}, skeleton(6));
    const dlg = modal({ title: `分块预览 · ${doc.title}`, body, width: 'xwide' });
    try {
      const chunks = (await get(`/documents/${doc.id}/chunks`)) || [];
      clear(body);
      if (!chunks.length) {
        body.appendChild(emptyState('该文档暂无分块', '可能仍在解析中或解析失败'));
        return;
      }
      const list = el('div', { class: 'scroll-y', style: { maxHeight: '62vh' } });
      chunks.forEach((c) => {
        list.appendChild(el('div', { class: 'citation' }, [
          el('div', { class: 'citation-head' }, [
            el('span', { class: 'citation-title', text: `#${c.ordinal ?? 0} ${c.section || '（无章节）'}` }),
            el('span', { class: 'score', text: `P${c.page ?? 0} · ${c.token_count ?? 0} tokens` }),
          ]),
          el('div', { class: 'citation-full', text: c.content || '' }),
        ]));
      });
      body.appendChild(list);
    } catch (err) {
      clear(body);
      body.appendChild(emptyState('分块加载失败', err?.message));
    }
    return dlg;
  }

  /* ---------------- 状态轮询 ---------------- */

  /** 每 2 秒轮询处理中文档的状态，直到全部 ready/failed */
  function startPolling() {
    if (pollTimer) return;
    pollTimer = setInterval(async () => {
      if (!polling.size) { stopPolling(); return; }
      let changed = false;
      for (const [docId, title] of Array.from(polling.entries())) {
        try {
          const status = await get(`/documents/${docId}/status`, null, { silent: true });
          if (!status) continue;
          if (status.status === 'ready') {
            polling.delete(docId);
            changed = true;
            toast(`文档「${title}」已就绪（${status.chunk_count ?? 0} 个分块）`, 'ok');
          } else if (status.status === 'failed') {
            polling.delete(docId);
            changed = true;
            toast(`文档「${title}」解析失败：${status.error || '未知原因'}`, 'error');
          }
        } catch (err) {
          // 单次失败不终止轮询，等待下次重试
        }
      }
      if (changed) loadDocs();
      if (!polling.size) stopPolling();
    }, 2000);
  }

  /* ---------------- 初始化 ---------------- */
  await loadKb();
  await loadDocs();
  // 若已有处理中的文档，恢复轮询
  try {
    const docs = (await get('/documents')) || [];
    docs.forEach((d) => {
      if (['pending', 'parsing', 'indexing'].includes(d.status)) polling.set(d.id, d.title || d.id);
    });
    if (polling.size) startPolling();
  } catch (err) { /* 忽略 */ }

  return stopPolling;
}
