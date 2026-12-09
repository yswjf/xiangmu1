/**
 * ui.js —— 通用 UI 组件与工具函数
 * 职责：DOM 构建（默认文本化，避免 XSS）、Toast、Modal、表格、空态、骨架屏、
 *      徽章、进度条、Markdown 渲染、格式化工具。
 */

/* ------------------------------------------------------------------ */
/* 基础工具：转义与 DOM 构建                                            */
/* ------------------------------------------------------------------ */

const ESCAPE_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

/** HTML 转义，所有拼接进 innerHTML 的内容都必须先经过此函数 */
export function esc(value) {
  if (value === null || value === undefined) return '';
  return String(value).replace(/[&<>"']/g, (c) => ESCAPE_MAP[c]);
}

/** 把子节点数组追加到父节点；字符串一律作为文本节点插入（自动转义） */
function appendChildren(parent, children) {
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false || child === '') continue;
    if (Array.isArray(child)) { appendChildren(parent, child); continue; }
    if (child instanceof Node) parent.appendChild(child);
    else parent.appendChild(document.createTextNode(String(child)));
  }
}

/**
 * 创建元素。属性说明：
 *   class / text / html(仅限已转义内容) / dataset / style(对象) / on* 事件 / 其余走 setAttribute。
 */
export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key === 'html') node.innerHTML = value;          // 调用方需保证已转义
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else if (key === 'style' && typeof value === 'object') Object.assign(node.style, value);
    else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) node.setAttribute(key, '');
    else node.setAttribute(key, String(value));
  }
  appendChildren(node, children);
  return node;
}

/** 清空容器 */
export function clear(node) {
  if (!node) return;
  while (node.firstChild) node.removeChild(node.firstChild);
}

/** 常用选择器 */
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/* ------------------------------------------------------------------ */
/* 格式化                                                               */
/* ------------------------------------------------------------------ */

/** 数字格式化，非法值显示为 '-' */
export function fmtNum(value, digits = 2) {
  // null / undefined 表示"本次未测量"（例如只跑了检索侧评测），
  // 不能当成 0 显示，否则会把"没测"说成"测了得 0 分"。
  if (value === null || value === undefined || value === '') return '-';
  const n = Number(value);
  if (!Number.isFinite(n)) return '-';
  return n.toFixed(digits);
}

/** 百分比归一化：后端可能返回 0~1 的比例或 0~100 的数值 */
export function toPercent(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return 0;
  return n <= 1 ? n * 100 : n;
}

/** 百分比展示 */
export function fmtPct(value, digits = 1) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '-';
  return `${toPercent(n).toFixed(digits)}%`;
}

/** 时间格式化（本地时区） */
export function fmtDateTime(value) {
  if (!value) return '-';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** 截断长文本 */
export function truncate(text, max = 60) {
  const s = String(text ?? '');
  return s.length > max ? `${s.slice(0, max)}…` : s;
}

/* ------------------------------------------------------------------ */
/* Toast                                                               */
/* ------------------------------------------------------------------ */

/** 获取（或创建）toast 容器 */
function toastContainer() {
  let box = document.getElementById('toast-container');
  if (!box) {
    box = el('div', { id: 'toast-container', class: 'toast-container' });
    document.body.appendChild(box);
  }
  return box;
}

/**
 * 弹出提示条
 * @param {string} message 提示文案
 * @param {'info'|'ok'|'warn'|'error'} kind 类型
 * @param {number} duration 停留毫秒
 */
export function toast(message, kind = 'info', duration = 3200) {
  const box = toastContainer();
  const item = el('div', { class: `toast ${kind}`, text: String(message ?? '') });
  box.appendChild(item);
  setTimeout(() => {
    item.classList.add('hide');
    setTimeout(() => item.remove(), 260);
  }, duration);
}

/* ------------------------------------------------------------------ */
/* Modal                                                               */
/* ------------------------------------------------------------------ */

/**
 * 打开模态框
 * @param {object} opts {title, body: Node|string, actions:[{label,kind,onClick,close}], width, onClose}
 * @returns {{close:Function, root:HTMLElement}}
 */
export function modal(opts = {}) {
  const { title = '', body = null, actions = [], width = '', onClose = null } = opts;

  const bodyBox = el('div', { class: 'modal-body' });
  if (body instanceof Node) bodyBox.appendChild(body);
  else if (typeof body === 'string') bodyBox.innerHTML = esc(body);

  const closeBtn = el('button', { class: 'modal-close', type: 'button', 'aria-label': '关闭' }, '×');
  const head = el('div', { class: 'modal-head' }, [
    el('div', { class: 'modal-title', text: title }),
    closeBtn,
  ]);

  const foot = el('div', { class: 'modal-foot' });
  const dialog = el('div', { class: `modal ${width}`.trim() }, [head, bodyBox, foot]);
  const overlay = el('div', { class: 'modal-overlay' }, dialog);

  let closed = false;
  function close() {
    if (closed) return;
    closed = true;
    overlay.remove();
    document.removeEventListener('keydown', onKey);
    if (typeof onClose === 'function') onClose();
  }
  function onKey(e) { if (e.key === 'Escape') close(); }

  closeBtn.addEventListener('click', close);
  overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) close(); });
  document.addEventListener('keydown', onKey);

  actions.forEach((act) => {
    const btn = el('button', { class: `btn ${act.kind || ''}`.trim(), type: 'button', text: act.label });
    btn.addEventListener('click', async () => {
      try {
        const result = act.onClick ? await act.onClick(close) : undefined;
        if (result !== false && act.keepOpen !== true) close();
      } catch (err) {
        toast(err?.message || '操作失败', 'error');
      }
    });
    foot.appendChild(btn);
  });

  document.body.appendChild(overlay);
  // 自动聚焦第一个输入框，方便直接录入
  const firstInput = bodyBox.querySelector('input, textarea, select');
  if (firstInput) setTimeout(() => firstInput.focus(), 40);

  return { close, root: overlay, body: bodyBox };
}

/** 确认对话框，返回 Promise<boolean> */
export function confirmDialog(message, opts = {}) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => { if (!settled) { settled = true; resolve(value); } };
    modal({
      title: opts.title || '请确认',
      body: el('p', { class: 'dim', text: message }),
      actions: [
        { label: '取消', kind: 'btn-ghost', onClick: () => finish(false) },
        { label: opts.okText || '确定', kind: opts.danger ? 'btn-danger' : 'btn-primary', onClick: () => finish(true) },
      ],
      onClose: () => finish(false),
    });
  });
}

/* ------------------------------------------------------------------ */
/* 表格 / 空态 / 骨架屏                                                 */
/* ------------------------------------------------------------------ */

/**
 * 渲染表格
 * @param {object} opts
 *   columns: [{key, title, render?(row, index), align, width, className}]
 *   rows: 数据数组
 *   empty: 空数据提示文案
 *   onRowClick?: (row) => void
 * @returns {HTMLElement} 表格容器
 */
export function dataTable(opts = {}) {
  const { columns = [], rows = [], empty = '暂无数据', onRowClick = null } = opts;
  const wrap = el('div', { class: 'table-wrap' });
  const table = el('table', { class: 'tbl' });

  const thead = el('thead');
  const tr = el('tr');
  columns.forEach((col) => {
    const th = el('th', { text: col.title || '' });
    if (col.width) th.style.width = col.width;
    if (col.align) th.style.textAlign = col.align;
    tr.appendChild(th);
  });
  thead.appendChild(tr);
  table.appendChild(thead);

  const tbody = el('tbody');
  if (!rows.length) {
    tbody.appendChild(el('tr', { class: 'tbl-empty' }, [
      el('td', { colspan: String(Math.max(columns.length, 1)), text: empty }),
    ]));
  } else {
    rows.forEach((row, index) => {
      const line = el('tr');
      if (onRowClick) {
        line.style.cursor = 'pointer';
        line.addEventListener('click', (e) => {
          if (e.target.closest('button, a, input, select')) return;
          onRowClick(row, index);
        });
      }
      columns.forEach((col) => {
        const td = el('td');
        if (col.align) td.style.textAlign = col.align;
        if (col.className) td.className = col.className;
        const content = col.render ? col.render(row, index) : row[col.key];
        if (content instanceof Node) td.appendChild(content);
        else td.textContent = content === null || content === undefined ? '' : String(content);
        line.appendChild(td);
      });
      tbody.appendChild(line);
    });
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
  return wrap;
}

/** 空状态占位 */
export function emptyState(title = '暂无数据', hint = '') {
  return el('div', { class: 'empty' }, [
    el('div', { class: 'empty-title', text: title }),
    hint ? el('div', { class: 'empty-hint', text: hint }) : null,
  ]);
}

/** 骨架屏占位 */
export function skeleton(rows = 5) {
  const box = el('div', { class: 'skeleton' });
  for (let i = 0; i < rows; i += 1) {
    box.appendChild(el('div', { class: 'skeleton-row', style: { width: `${100 - i * 8}%` } }));
  }
  return box;
}

/** 加载中的卡片 */
export function loadingCard(title = '加载中…', rows = 4) {
  return el('div', { class: 'card' }, [
    el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: title })),
    el('div', { class: 'card-body' }, skeleton(rows)),
  ]);
}

/* ------------------------------------------------------------------ */
/* 徽章 / 进度条                                                        */
/* ------------------------------------------------------------------ */

/** 通用徽章 */
export function badge(text, kind = 'muted') {
  return el('span', { class: `badge badge-${kind}`, text: String(text ?? '') });
}

/** 文档状态徽章：pending/parsing/indexing/ready/failed */
export function docStatusBadge(status) {
  const map = {
    pending: ['pending', '待解析', 'muted'],
    parsing: ['parsing', '解析中', 'info'],
    indexing: ['indexing', '索引中', 'warn'],
    ready: ['ready', '就绪', 'ok'],
    failed: ['failed', '失败', 'danger'],
  };
  const [key, label, kind] = map[status] || [status, status || '未知', 'muted'];
  return badge(`${label} · ${key}`, kind);
}

/** 检验判定徽章：ok / ng / pending */
export function judgmentBadge(judgment) {
  const map = {
    ok: ['合格 OK', 'ok'],
    ng: ['不合格 NG', 'danger'],
    pending: ['待判定', 'muted'],
  };
  const [label, kind] = map[judgment] || [judgment || '待判定', 'muted'];
  return badge(label, kind);
}

/** CPK 颜色分级：>=1.33 绿 / >=1.0 橙 / <1.0 红 */
export function cpkKind(cpk) {
  const n = Number(cpk);
  if (!Number.isFinite(n)) return 'muted';
  if (n >= 1.33) return 'ok';
  if (n >= 1.0) return 'warn';
  return 'danger';
}

/**
 * 进度条（DOM 实现）
 * @param {number} ratio 0~1 的比例
 * @param {string} kind 颜色分级 ok/warn/danger/primary
 */
export function progressBar(ratio, kind = '') {
  const n = Number(ratio);
  const pct = Number.isFinite(n) ? Math.max(0, Math.min(1, n)) * 100 : 0;
  const fill = el('div', { class: `progress-fill ${kind}`.trim() });
  fill.style.width = `${pct}%`;
  return el('div', { class: 'progress' }, fill);
}

/** 带文字的进度条单元格 */
export function progressCell(value, max, kind, label) {
  const box = el('div', { class: 'row', style: { gap: '8px' } });
  const ratio = max ? Number(value) / Number(max) : 0;
  box.appendChild(progressBar(ratio, kind));
  box.appendChild(el('span', { class: 'mono', style: { fontSize: '12px' }, text: label ?? String(value) }));
  return box;
}

/* ------------------------------------------------------------------ */
/* 极简 Markdown 渲染器（输出安全的 HTML）                              */
/* ------------------------------------------------------------------ */

/** 处理行内语法：代码、粗体、斜体、链接（输入必须是已转义文本） */
function inlineMarkdown(text) {
  return String(text)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
}

/** 判断是否为 Markdown 表格分隔行 */
function isTableSeparator(line) {
  return /^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$/.test(line) && line.includes('|') && line.includes('-');
}

/** 拆分表格行 */
function splitTableRow(line) {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((s) => s.trim());
}

/** 构建 Markdown 表格 */
function buildMarkdownTable(headerCells, bodyRows) {
  const thead = el('thead');
  thead.appendChild(el('tr', headerCells.map((c) => el('th', { html: inlineMarkdown(c) }))));
  const tbody = el('tbody');
  bodyRows.forEach((cells) => {
    tbody.appendChild(el('tr', cells.map((c) => el('td', { html: inlineMarkdown(c) }))));
  });
  return el('table', {}, [thead, tbody]);
}

/**
 * 将 Markdown 文本渲染为结构化 DOM。
 * 覆盖：标题（#/##/###）、无序/有序列表、表格、粗体、斜体、行内代码、链接、段落、水平线。
 * 安全策略：先整体 HTML 转义，再在其上做标记替换，因此任何用户内容都不会被当作标签解析。
 * @param {string} markdown 原始 markdown
 * @returns {HTMLElement}
 */
export function renderMarkdown(markdown) {
  const root = el('div', { class: 'md' });
  const lines = esc(markdown ?? '').split('\n');
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // 水平线
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) {
      root.appendChild(el('hr'));
      i += 1;
      continue;
    }

    // 表格：当前行含 | 且下一行是分隔行
    if (line.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      const header = splitTableRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      root.appendChild(buildMarkdownTable(header, rows));
      continue;
    }

    // 标题
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) {
      const level = Math.min(heading[1].length + 1, 6);
      root.appendChild(el(`h${level}`, { html: inlineMarkdown(heading[2]) }));
      i += 1;
      continue;
    }

    // 引用
    if (/^\s*>\s?/.test(line)) {
      const buf = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        buf.push(lines[i].replace(/^\s*>\s?/, ''));
        i += 1;
      }
      root.appendChild(el('blockquote', { html: inlineMarkdown(buf.join('\n')).replace(/\n/g, '<br>') }));
      continue;
    }

    // 列表（支持多级缩进，缩进部分作为二级列表）
    if (/^\s*([-*+]|\d+[.)])\s+/.test(line)) {
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      const list = el(ordered ? 'ol' : 'ul');
      while (i < lines.length && /^\s*([-*+]|\d+[.)])\s+/.test(lines[i])) {
        const itemText = lines[i].replace(/^\s*([-*+]|\d+[.)])\s+/, '');
        list.appendChild(el('li', { html: inlineMarkdown(itemText) }));
        i += 1;
      }
      root.appendChild(list);
      continue;
    }

    // 空行
    if (!line.trim()) { i += 1; continue; }

    // 段落（合并连续非空行）
    const buf = [];
    while (
      i < lines.length && lines[i].trim()
      && !/^(#{1,6})\s/.test(lines[i])
      && !/^\s*([-*+]|\d+[.)])\s+/.test(lines[i])
      && !/^\s*>/.test(lines[i])
      && !(lines[i].includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
    ) {
      buf.push(lines[i]);
      i += 1;
    }
    root.appendChild(el('p', { html: inlineMarkdown(buf.join('\n')).replace(/\n/g, '<br>') }));
  }

  return root;
}

/* ------------------------------------------------------------------ */
/* 表单辅助                                                             */
/* ------------------------------------------------------------------ */

/**
 * 创建一个带标签的表单字段
 * @param {string} label 标签
 * @param {HTMLElement} control 控件
 * @param {boolean} required 是否必填
 * @param {boolean} span2 是否占满整行
 */
export function field(label, control, required = false, span2 = false) {
  return el('label', { class: `field${span2 ? ' span-2' : ''}` }, [
    el('span', { class: 'field-label' }, [
      label,
      required ? el('span', { class: 'req', text: '*' }) : null,
    ]),
    control,
  ]);
}

/** 创建下拉框 */
export function select(options, value = '', attrs = {}) {
  const node = el('select', attrs);
  options.forEach((opt) => {
    const o = typeof opt === 'string' ? { value: opt, label: opt } : opt;
    const option = el('option', { value: String(o.value), text: o.label });
    if (String(o.value) === String(value)) option.selected = true;
    node.appendChild(option);
  });
  return node;
}

/** 创建输入框 */
export function input(attrs = {}) {
  return el('input', { type: 'text', ...attrs });
}

/** 创建文本域 */
export function textarea(attrs = {}) {
  return el('textarea', attrs);
}
