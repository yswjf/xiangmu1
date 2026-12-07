/**
 * api.js —— 后端 HTTP / SSE 统一封装
 * 职责：
 *   1. 统一拼接 /api/v1 前缀、注入 Authorization 头；
 *   2. token / 用户信息的本地持久化（刷新页面保持登录）；
 *   3. 统一的错误处理与 toast 提示，401 自动清理凭据并通知前端回到登录页；
 *   4. 提供 streamSSE()：基于 fetch + ReadableStream 手动解析 SSE（POST 场景）。
 * 依据：docs/contracts.md 第 10 节 HTTP API。
 */
import { toast } from './ui.js';

/**
 * 后端 API 根路径（契约规定所有业务路径前缀为 /api/v1）
 *
 * 三级回退，支持前端与后端解耦部署：
 *   1. window.__APP_CONFIG__.apiBase（web/js/config.js，运行时可改）
 *   2. <meta name="api-base" content="...">
 *   3. 默认同源 /api/v1
 */
function resolveApiBase() {
  const fromConfig = typeof window !== 'undefined' && window.__APP_CONFIG__
    ? String(window.__APP_CONFIG__.apiBase || '').trim()
    : '';
  if (fromConfig) return fromConfig;
  if (typeof document !== 'undefined') {
    const meta = document.querySelector('meta[name="api-base"]');
    const fromMeta = meta ? String(meta.getAttribute('content') || '').trim() : '';
    if (fromMeta) return fromMeta;
  }
  return '/api/v1';
}

export const API_BASE = resolveApiBase();

const TOKEN_KEY = 'mfgqc.token';
const USER_KEY = 'mfgqc.user';

/* ------------------------------------------------------------------ */
/* 凭据管理                                                             */
/* ------------------------------------------------------------------ */

/** 读取本地保存的访问令牌 */
export function getToken() {
  try { return localStorage.getItem(TOKEN_KEY) || ''; } catch { return ''; }
}

/** 保存访问令牌 */
export function setToken(token) {
  try { localStorage.setItem(TOKEN_KEY, token || ''); } catch { /* 忽略隐私模式写入失败 */ }
}

/** 读取缓存的当前用户 */
export function getUser() {
  try { return JSON.parse(localStorage.getItem(USER_KEY) || 'null'); } catch { return null; }
}

/** 缓存当前用户信息 */
export function setUser(user) {
  try {
    if (user) localStorage.setItem(USER_KEY, JSON.stringify(user));
    else localStorage.removeItem(USER_KEY);
  } catch { /* 忽略 */ }
}

/** 清除登录凭据（退出登录 / 401） */
export function clearAuth() {
  try {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
  } catch { /* 忽略 */ }
}

/** 未授权事件名，app.js 监听后跳回登录页 */
export const UNAUTHORIZED_EVENT = 'mfgqc:unauthorized';

/** 触发未授权流程 */
function handleUnauthorized() {
  clearAuth();
  window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
}

/* ------------------------------------------------------------------ */
/* 基础请求                                                             */
/* ------------------------------------------------------------------ */

/** 拼接完整 URL（自动加前缀与查询串） */
export function buildUrl(path, params) {
  let url = path.startsWith('http') ? path : API_BASE + (path.startsWith('/') ? path : '/' + path);
  if (params && typeof params === 'object') {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.append(k, v);
    });
    const s = qs.toString();
    if (s) url += (url.includes('?') ? '&' : '?') + s;
  }
  return url;
}

/** 自定义错误对象，携带 HTTP 状态码与后端返回明细 */
export class ApiError extends Error {
  constructor(message, status = 0, detail = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

/** 从后端错误响应中提取可读文案（兼容 FastAPI 的 detail 校验错误格式） */
function extractErrorMessage(data, status) {
  if (!data) return `请求失败（HTTP ${status}）`;
  if (typeof data === 'string') return data;
  if (typeof data.message === 'string' && data.message) return data.message;
  const detail = data.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail) && detail.length) {
    // pydantic 校验错误：[{"loc": [...], "msg": "...", "type": "..."}]
    return detail
      .map((e) => {
        const field = Array.isArray(e.loc) ? e.loc.filter((p) => p !== 'body').join('.') : '';
        return field ? `${field}: ${e.msg}` : e.msg;
      })
      .join('；');
  }
  return `请求失败（HTTP ${status}）`;
}

/**
 * 发起一次 JSON / 表单请求
 * @param {string} path 接口路径（不含 /api/v1 前缀）
 * @param {object} opts {method, body, headers, params, silent}
 *        body 为 FormData 时自动使用 multipart，其余按 JSON 序列化。
 * @returns {Promise<any>} 解析后的响应体（无内容时返回 null）
 */
export async function request(path, opts = {}) {
  const { method = 'GET', body, headers, params, silent = false } = opts;
  const url = buildUrl(path, params);
  const init = { method, headers: { ...(headers || {}) } };

  const token = getToken();
  if (token) init.headers.Authorization = `Bearer ${token}`;

  if (body instanceof FormData) {
    // FormData 不能手工设置 Content-Type，交给浏览器生成 boundary
    init.body = body;
  } else if (body !== undefined && body !== null) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }

  let resp;
  try {
    resp = await fetch(url, init);
  } catch (err) {
    if (!silent) toast('网络异常，请检查后端服务是否已启动', 'error');
    throw new ApiError('网络异常', 0);
  }

  if (resp.status === 401) {
    handleUnauthorized();
    throw new ApiError('登录已过期，请重新登录', 401);
  }

  if (resp.status === 204) return null;

  const contentType = resp.headers.get('content-type') || '';
  let data = null;
  if (contentType.includes('application/json')) {
    data = await resp.json().catch(() => null);
  } else {
    data = await resp.text().catch(() => null);
  }

  if (!resp.ok) {
    const msg = extractErrorMessage(data, resp.status);
    if (!silent) toast(msg, 'error');
    throw new ApiError(msg, resp.status, data);
  }
  return data;
}

/** GET 快捷方法 */
export function get(path, params, opts = {}) {
  return request(path, { ...opts, method: 'GET', params });
}

/** POST 快捷方法 */
export function post(path, body, opts = {}) {
  return request(path, { ...opts, method: 'POST', body });
}

/** PUT 快捷方法 */
export function put(path, body, opts = {}) {
  return request(path, { ...opts, method: 'PUT', body });
}

/** DELETE 快捷方法 */
export function del(path, opts = {}) {
  return request(path, { ...opts, method: 'DELETE' });
}

/* ------------------------------------------------------------------ */
/* SSE 流式解析                                                         */
/* ------------------------------------------------------------------ */

/**
 * 解析单个 SSE 报文块，返回 {event, data}；无有效数据返回 null。
 * 契约约定事件形如：
 *   event: message
 *   data: {"type":"delta","content":"答"}
 */
function parseSSEBlock(raw) {
  if (!raw) return null;
  let eventName = 'message';
  const dataLines = [];
  for (const line of raw.split('\n')) {
    if (!line || line.startsWith(':')) continue;       // 忽略注释行与空行
    if (line.startsWith('event:')) eventName = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
  }
  if (!dataLines.length) return null;
  const payload = dataLines.join('\n');
  let data;
  try {
    data = JSON.parse(payload);
  } catch {
    data = { type: eventName, content: payload };
  }
  return { event: eventName, data };
}

/**
 * 以 POST 方式请求 SSE 流并逐事件回调。
 * 说明：EventSource 只支持 GET，因此这里用 fetch + ReadableStream 手动解析。
 * @param {string} path 接口路径
 * @param {object} body JSON 请求体
 * @param {(evt:{event:string,data:any})=>void|Promise<void>} onEvent 事件回调
 * @returns {Promise<void>}
 */
export async function streamSSE(path, body, onEvent) {
  const url = buildUrl(path);
  const token = getToken();
  const init = {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  };
  if (token) init.headers.Authorization = `Bearer ${token}`;

  let resp;
  try {
    resp = await fetch(url, init);
  } catch (err) {
    toast('网络异常，流式响应中断', 'error');
    throw new ApiError('网络异常', 0);
  }

  if (resp.status === 401) {
    handleUnauthorized();
    throw new ApiError('登录已过期，请重新登录', 401);
  }
  if (!resp.ok || !resp.body) {
    const msg = `流式请求失败（HTTP ${resp.status}）`;
    toast(msg, 'error');
    throw new ApiError(msg, resp.status);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  /** 处理缓冲区中所有完整的报文块 */
  const drain = async (final = false) => {
    // 统一换行符（\r\n 或 \r 均视为 \n），保证能按空行切分
    buffer = buffer.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    let idx;
    while ((idx = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      const evt = parseSSEBlock(block);
      if (evt) await onEvent(evt);
    }
    if (final && buffer.trim()) {
      const evt = parseSSEBlock(buffer);
      buffer = '';
      if (evt) await onEvent(evt);
    }
  };

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      await drain(false);
    }
    buffer += decoder.decode();
    await drain(true);
  } catch (err) {
    if (err instanceof ApiError) throw err;
    throw new ApiError('流式读取中断', 0);
  }
}

/* ------------------------------------------------------------------ */
/* 文件上传 / 下载                                                      */
/* ------------------------------------------------------------------ */

/**
 * 上传文件（multipart）。字段名由调用方在 FormData 中指定。
 * @param {string} path 接口路径
 * @param {FormData} formData 表单数据
 */
export function upload(path, formData) {
  return request(path, { method: 'POST', body: formData });
}

/**
 * 下载文件：带 Authorization 头获取二进制，再通过 Blob 触发浏览器下载。
 * @param {string} path 接口路径（含查询串）
 * @param {string} filename 下载文件名
 */
export async function downloadFile(path, filename) {
  const url = buildUrl(path);
  const token = getToken();
  const init = { method: 'GET', headers: {} };
  if (token) init.headers.Authorization = `Bearer ${token}`;

  const resp = await fetch(url, init);
  if (resp.status === 401) {
    handleUnauthorized();
    throw new ApiError('登录已过期，请重新登录', 401);
  }
  if (!resp.ok) {
    const msg = `下载失败（HTTP ${resp.status}）`;
    toast(msg, 'error');
    throw new ApiError(msg, resp.status);
  }

  const blob = await resp.blob();
  const href = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = href;
  a.download = filename || 'download';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(href), 2000);
}
