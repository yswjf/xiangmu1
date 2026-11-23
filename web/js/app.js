/**
 * app.js —— 应用入口：登录、侧边栏、顶栏与 hash 路由
 * 路由约定：#/dashboard、#/knowledge、#/assistant、#/inspection、#/report、#/eval
 */
import { get, post, getToken, getUser, setToken, setUser, clearAuth, UNAUTHORIZED_EVENT } from './api.js';
import { el, clear, toast, $ } from './ui.js';

import * as dashboard from './views/dashboard.js';
import * as knowledge from './views/knowledge.js';
import * as assistant from './views/assistant.js';
import * as inspection from './views/inspection.js';
import * as ncr from './views/ncr.js';
import * as alerts from './views/alerts.js';
import * as report from './views/report.js';
import * as evalBoard from './views/eval.js';

/* ------------------------------------------------------------------ */
/* 路由表                                                              */
/* ------------------------------------------------------------------ */

/** 侧边栏图标（内联 SVG，无需外部字体或图标库） */
const ICONS = {
  dashboard: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><rect x="3" y="3" width="7" height="8" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="11" width="7" height="10" rx="1.5"/></svg>',
  knowledge: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z"/><path d="M4 5.5v15"/></svg>',
  assistant: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M21 12a8 8 0 1 1-3.2-6.4"/><path d="M8.5 11.5h7"/><path d="M8.5 15h4"/></svg>',
  inspection: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 20h18"/><rect x="5" y="10" width="3" height="7"/><rect x="10.5" y="6" width="3" height="11"/><rect x="16" y="13" width="3" height="4"/></svg>',
  report: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M6 3h8l5 5v13H6z"/><path d="M14 3v5h5"/><path d="M9 13h7M9 17h5"/></svg>',
  ncr: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M12 3l8 3v6c0 4.4-3.2 8-8 9-4.8-1-8-4.6-8-9V6z"/><path d="M12 8v5"/><path d="M12 16h.01"/></svg>',
  alerts: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M12 3l9 16H3z"/><path d="M12 9v5"/><path d="M12 17h.01"/></svg>',
  eval: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 19V5"/><path d="M4 19h16"/><path d="M8 16v-5M12 16V7M16 16v-3"/></svg>',
};

const ROUTES = [
  { path: '/dashboard', title: '仪表盘', desc: '质量运营总览', icon: ICONS.dashboard, view: dashboard },
  { path: '/knowledge', title: '知识库管理', desc: '规范 / 工艺 / 检验标准', icon: ICONS.knowledge, view: knowledge },
  { path: '/assistant', title: '智能质检助手', desc: '基于知识库的问答与溯源', icon: ICONS.assistant, view: assistant },
  { path: '/inspection', title: '检验数据', desc: '批次录入、自动判定与 SPC', icon: ICONS.inspection, view: inspection },
  { path: '/alerts', title: '质量预警', desc: '统计规则扫描 · 主动发现风险', icon: ICONS.alerts, view: alerts },
  { path: '/ncr', title: '不合格品处置', desc: 'MRB 开单 · 隔离 · 评审 · 决策 · 验证', icon: ICONS.ncr, view: ncr },
  { path: '/report', title: '报告中心', desc: '8D / SPC / 检验汇总 / CAPA', icon: ICONS.report, view: report },
  { path: '/eval', title: '评测看板', desc: 'RAG 检索质量评测', icon: ICONS.eval, view: evalBoard },
];

/** 当前路由 */
let currentRoute = null;
/** 当前视图的清理函数（离开视图时释放定时器等资源） */
let currentCleanup = null;

/* ------------------------------------------------------------------ */
/* 登录                                                                */
/* ------------------------------------------------------------------ */

const loginView = $('#login-view');
const appView = $('#app-view');
const loginForm = $('#login-form');
const loginError = $('#login-error');
const loginSubmit = $('#login-submit');

/** 显示登录页（可选错误提示） */
function showLogin(message = '') {
  currentRoute = null;
  if (currentCleanup) { currentCleanup(); currentCleanup = null; }
  loginView.classList.remove('hidden');
  appView.classList.add('hidden');
  if (message) {
    loginError.textContent = message;
    loginError.classList.remove('hidden');
  } else {
    loginError.textContent = '';
    loginError.classList.add('hidden');
  }
}

/** 显示主应用 */
function showApp() {
  loginView.classList.add('hidden');
  appView.classList.remove('hidden');
  renderSidebar();
  renderUser();
  route();
}

/** 登录表单提交 */
loginForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  const username = $('#login-username').value.trim();
  const password = $('#login-password').value;
  if (!username || !password) {
    loginError.textContent = '请输入用户名与密码';
    loginError.classList.remove('hidden');
    return;
  }
  loginSubmit.disabled = true;
  loginSubmit.textContent = '登录中…';
  try {
    const res = await post('/auth/login', { username, password }, { silent: true });
    setToken(res.access_token || res.token || '');
    setUser(res.user || null);
    loginError.classList.add('hidden');
    showApp();
    toast(`欢迎回来，${(res.user && res.user.username) || username}`, 'ok');
  } catch (err) {
    loginError.textContent = err.message || '登录失败';
    loginError.classList.remove('hidden');
  } finally {
    loginSubmit.disabled = false;
    loginSubmit.textContent = '登 录';
  }
});

/* ------------------------------------------------------------------ */
/* 侧边栏 / 顶栏                                                       */
/* ------------------------------------------------------------------ */

/** 渲染侧边栏导航 */
function renderSidebar() {
  const nav = $('#sidebar-nav');
  clear(nav);
  ROUTES.forEach((route) => {
    const item = el('a', { class: 'nav-item', href: `#${route.path}`, dataset: { path: route.path } });
    item.innerHTML = route.icon;               // 静态常量，非用户输入
    item.appendChild(el('span', { text: route.title }));
    nav.appendChild(item);
  });
  highlightNav();
}

/** 高亮当前导航项 */
function highlightNav() {
  const hash = location.hash || '#/dashboard';
  const path = hash.replace(/^#/, '') || '/dashboard';
  document.querySelectorAll('.nav-item').forEach((item) => {
    item.classList.toggle('active', item.dataset.path === path);
  });
}

/** 渲染顶栏当前用户信息 */
function renderUser() {
  const user = getUser() || {};
  $('#user-name').textContent = user.full_name || user.username || '未登录';
  $('#user-role').textContent = user.role || '-';
  $('#user-avatar').textContent = (user.username || 'U').slice(0, 1).toUpperCase();
}

/** 退出登录 */
$('#logout-btn').addEventListener('click', () => {
  clearAuth();
  showLogin('已退出登录');
});

/* ------------------------------------------------------------------ */
/* 路由                                                                */
/* ------------------------------------------------------------------ */

/** 根据 hash 渲染对应视图 */
function route() {
  const hash = location.hash || '#/dashboard';
  const path = hash.replace(/^#/, '') || '/dashboard';
  const matched = ROUTES.find((r) => r.path === path) || ROUTES[0];

  highlightNav();
  $('#topbar-title').textContent = matched.title;
  $('#topbar-desc').textContent = matched.desc;

  // 释放上一个视图资源
  if (currentCleanup) { try { currentCleanup(); } catch { /* 忽略 */ } currentCleanup = null; }

  const container = $('#view-container');
  clear(container);
  container.scrollTop = 0;

  currentRoute = matched;
  Promise.resolve()
    .then(() => matched.view.render(container))
    .then((cleanup) => { if (typeof cleanup === 'function') currentCleanup = cleanup; })
    .catch((err) => {
      clear(container);
      container.appendChild(el('div', { class: 'card' }, [
        el('div', { class: 'card-body' }, [
          el('div', { class: 'empty' }, [
            el('div', { class: 'empty-title', text: '页面加载失败' }),
            el('div', { class: 'empty-hint', text: err?.message || '未知错误' }),
          ]),
        ]),
      ]));
    });
}

window.addEventListener('hashchange', route);

/* ------------------------------------------------------------------ */
/* 健康检查                                                            */
/* ------------------------------------------------------------------ */

/** 轮询后端健康状态，显示在侧边栏底部 */
async function checkHealth() {
  const badgeEl = $('#health-status');
  const dot = badgeEl?.parentElement?.querySelector('.dot');
  try {
    const res = await get('/health', null, { silent: true });
    const ok = res && (res.status === 'ok' || res.status === 'healthy');
    badgeEl.textContent = ok ? '正常' : (res?.status || '异常');
    if (dot) dot.className = `dot ${ok ? 'ok' : 'bad'}`;
  } catch (err) {
    badgeEl.textContent = '不可用';
    if (dot) dot.className = 'dot bad';
  }
}

/* ------------------------------------------------------------------ */
/* 启动                                                                */
/* ------------------------------------------------------------------ */

/** 应用启动：已有 token 则校验身份，否则显示登录页 */
async function bootstrap() {
  // 401 事件：清理凭据并回到登录页
  window.addEventListener(UNAUTHORIZED_EVENT, () => {
    showLogin('登录状态已失效，请重新登录');
  });

  const token = getToken();
  if (!token) { showLogin(); return; }
  try {
    const user = await get('/auth/me', null, { silent: true });
    if (user) setUser(user);
    showApp();
  } catch (err) {
    clearAuth();
    showLogin();
  }
}

bootstrap();
checkHealth();
setInterval(checkHealth, 60000);
