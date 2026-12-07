/**
 * config.js —— 前端运行时配置（普通脚本，必须先于模块脚本加载）
 *
 * 作用：让前端能与后端解耦部署。
 * 独立静态部署时只需改这一行（或用 meta[name="api-base"] 覆盖）：
 *   window.__APP_CONFIG__ = { apiBase: 'http://127.0.0.1:8000/api/v1' };
 * 由 nginx 反向代理时保持默认的同源路径即可，无需 CORS。
 */
window.__APP_CONFIG__ = {
  apiBase: '/api/v1',
};
