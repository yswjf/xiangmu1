/**
 * charts.js —— 手写 SVG 图表库（不依赖任何第三方库、不使用 canvas）
 * 提供：横向条形图、折线图、环形图、X-bar 控制图，以及通用 SVG 构建工具。
 * 所有图形使用 viewBox + width:100% 自适应容器宽度，坐标轴、网格、标签、图例齐全。
 */

const NS = 'http://www.w3.org/2000/svg';

/** 图表默认配色（与 CSS 变量保持一致的十六进制值，保证 SVG 属性可用） */
export const PALETTE = ['#4c8dff', '#39c5cf', '#d29922', '#a371f7', '#3fb950', '#f85149', '#ff8f5e', '#8fb8ff'];

/* ------------------------------------------------------------------ */
/* 基础 SVG 工具                                                        */
/* ------------------------------------------------------------------ */

/**
 * 创建 SVG 元素
 * @param {string} tag 标签名
 * @param {object} attrs 属性
 * @param {Array} children 子节点
 */
export function svg(tag, attrs = {}, children = []) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined) continue;
    if ((key === 'fill' || key === 'stroke') && typeof value === 'string' && value.includes('var(')) {
      // CSS 变量只能通过 style 设置，不能直接写进表现属性
      node.style.setProperty(key, value);
    } else {
      node.setAttribute(key, String(value));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** 清空容器 */
export function clearChart(container) {
  if (!container) return;
  while (container.firstChild) container.removeChild(container.firstChild);
}

/** 文本截断 */
function clip(text, max) {
  const s = String(text ?? '');
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

/** 数字格式化（图表内用） */
function num(v, digits = 2) {
  const n = Number(v);
  return Number.isFinite(n) ? String(Number(n.toFixed(digits))) : '-';
}

/**
 * 在容器中创建带 viewBox 的 SVG 根节点
 * @param {number} width 逻辑宽度
 * @param {number} height 逻辑高度
 */
function rootSvg(width, height) {
  return svg('svg', {
    class: 'chart-svg',
    viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: 'xMidYMid meet',
    role: 'img',
  });
}

/** 空数据提示 */
function emptyText(container, text = '暂无数据') {
  clearChart(container);
  container.appendChild(svg('svg', { viewBox: '0 0 400 120', class: 'chart-svg' }, [
    svg('text', { x: 200, y: 66, 'text-anchor': 'middle', fill: '#6f7d90', 'font-size': 13 }, text),
  ]));
}

/* ------------------------------------------------------------------ */
/* 横向条形图（不良类型 Top 等）                                         */
/* ------------------------------------------------------------------ */

/**
 * 横向条形图
 * @param {HTMLElement} container 容器
 * @param {object} opts
 *   data: [{label, value, color?}]
 *   valueFmt: (v) => string  数值标签
 *   labelWidth: 标签区宽度
 *   barHeight / gap: 条形尺寸
 */
export function hBarChart(container, opts = {}) {
  const {
    data = [], valueFmt = (v) => num(v, 0), color = PALETTE[0],
    labelWidth = 130, barHeight = 20, gap = 12, max: forcedMax = null,
  } = opts;

  if (!data.length) { emptyText(container, '暂无数据'); return; }

  const W = 760;
  const H = data.length * (barHeight + gap) + 14;
  const left = labelWidth;
  const right = 72;
  const plotW = Math.max(60, W - left - right);
  const max = forcedMax ?? Math.max(...data.map((d) => Number(d.value) || 0), 1);

  const root = rootSvg(W, H);
  data.forEach((item, index) => {
    const y = 6 + index * (barHeight + gap);
    const value = Number(item.value) || 0;
    const width = Math.max(2, (plotW * value) / (max || 1));

    // 标签
    root.appendChild(svg('text', {
      x: left - 10, y: y + barHeight * 0.72, 'text-anchor': 'end',
      fill: '#a7b4c4', 'font-size': 12.5,
    }, clip(item.label, 12)));
    // 轨道
    root.appendChild(svg('rect', {
      x: left, y, width: plotW, height: barHeight, rx: 4, fill: '#26344a',
    }));
    // 条形
    root.appendChild(svg('rect', {
      x: left, y, width, height: barHeight, rx: 4,
      fill: item.color || color,
    }));
    // 数值
    root.appendChild(svg('text', {
      x: left + width + 8, y: y + barHeight * 0.72,
      fill: '#e6edf3', 'font-size': 12, 'font-family': 'monospace',
    }, valueFmt(value)));
  });

  clearChart(container);
  container.appendChild(root);
}

/* ------------------------------------------------------------------ */
/* 折线图（批次合格率趋势等）                                           */
/* ------------------------------------------------------------------ */

/**
 * 折线图（支持多条系列）
 * @param {HTMLElement} container 容器
 * @param {object} opts
 *   series: [{name, points:[number], color?, dashed?}]
 *   xLabels: [string]
 *   yMin / yMax: 纵轴范围（缺省自动计算）
 *   yFmt: (v) => string
 *   height: 逻辑高度
 */
export function lineChart(container, opts = {}) {
  const {
    series = [], xLabels = [], yMin = null, yMax = null,
    yFmt = (v) => num(v, 1), height = 300, yUnit = '',
  } = opts;

  const all = series.flatMap((s) => s.points || []).map(Number).filter(Number.isFinite);
  if (!all.length) { emptyText(container, '暂无数据'); return; }

  const W = 780;
  const H = height;
  const padL = 56;
  const padR = 24;
  const padT = 26;
  const padB = 46;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  let lo = yMin !== null ? yMin : Math.min(...all);
  let hi = yMax !== null ? yMax : Math.max(...all);
  if (hi === lo) { hi = lo + 1; lo = lo - 1; }
  const span = hi - lo;
  lo -= span * 0.08;
  hi += span * 0.08;

  const maxLen = Math.max(1, ...series.map((s) => (s.points || []).length));
  const xAt = (i) => padL + (maxLen === 1 ? plotW / 2 : (plotW * i) / (maxLen - 1));
  const yAt = (v) => padT + plotH - ((Number(v) - lo) / (hi - lo)) * plotH;

  const root = rootSvg(W, H);

  // 横向网格与 Y 轴刻度
  const ticks = 5;
  for (let i = 0; i <= ticks; i += 1) {
    const value = lo + ((hi - lo) * i) / ticks;
    const y = yAt(value);
    root.appendChild(svg('line', {
      x1: padL, y1: y, x2: W - padR, y2: y, stroke: '#1f2a38', 'stroke-width': 1,
    }));
    root.appendChild(svg('text', {
      x: padL - 10, y: y + 4, 'text-anchor': 'end', fill: '#6f7d90', 'font-size': 11,
    }, yFmt(value)));
  }

  // Y 轴
  root.appendChild(svg('line', {
    x1: padL, y1: padT, x2: padL, y2: padT + plotH, stroke: '#33425a', 'stroke-width': 1,
  }));
  if (yUnit) {
    root.appendChild(svg('text', {
      x: padL - 10, y: padT - 10, 'text-anchor': 'end', fill: '#6f7d90', 'font-size': 11,
    }, yUnit));
  }

  // X 轴标签（过密时抽稀显示）
  const step = Math.ceil(maxLen / 12);
  xLabels.forEach((label, index) => {
    if (index % step !== 0 && index !== maxLen - 1) return;
    root.appendChild(svg('text', {
      x: xAt(index), y: H - 22, 'text-anchor': 'middle', fill: '#6f7d90', 'font-size': 10.5,
    }, clip(label, 10)));
  });

  // 数据系列
  series.forEach((s, si) => {
    const points = (s.points || []).map(Number);
    const color = s.color || PALETTE[si % PALETTE.length];
    if (!points.length) return;

    const pathData = points.map((v, i) => `${i === 0 ? 'M' : 'L'} ${xAt(i)} ${yAt(v)}`).join(' ');
    root.appendChild(svg('path', {
      d: pathData, fill: 'none', stroke: color, 'stroke-width': 2,
      'stroke-linejoin': 'round', 'stroke-linecap': 'round',
      ...(s.dashed ? { 'stroke-dasharray': '6 4' } : {}),
    }));

    points.forEach((v, i) => {
      root.appendChild(svg('circle', {
        cx: xAt(i), cy: yAt(v), r: 3.4, fill: color, stroke: '#0b1017', 'stroke-width': 1.4,
      }));
    });
  });

  // 图例
  if (series.length > 1) {
    let lx = padL;
    series.forEach((s, si) => {
      const color = s.color || PALETTE[si % PALETTE.length];
      root.appendChild(svg('rect', { x: lx, y: 6, width: 10, height: 10, rx: 2, fill: color }));
      root.appendChild(svg('text', { x: lx + 15, y: 15, fill: '#a7b4c4', 'font-size': 11 }, s.name || '系列'));
      lx += 24 + (s.name || '').length * 11;
    });
  }

  clearChart(container);
  container.appendChild(root);
}

/* ------------------------------------------------------------------ */
/* 环形图（不良类型分布等）                                             */
/* ------------------------------------------------------------------ */

/**
 * 环形图
 * @param {HTMLElement} container 容器
 * @param {object} opts data:[{label,value,color?}], centerLabel, valueFmt
 */
export function donutChart(container, opts = {}) {
  const { data = [], centerLabel = '', valueFmt = (v) => num(v, 0) } = opts;
  const items = data.filter((d) => Number(d.value) > 0);
  if (!items.length) { emptyText(container, '暂无数据'); return; }

  const W = 760;
  const H = 250;
  const cx = 150;
  const cy = H / 2;
  const r = 78;
  const thickness = 30;
  const total = items.reduce((sum, d) => sum + (Number(d.value) || 0), 0);

  const root = rootSvg(W, H);

  let startAngle = -Math.PI / 2;
  items.forEach((item, index) => {
    const value = Number(item.value) || 0;
    const angle = (value / total) * Math.PI * 2;
    const endAngle = startAngle + angle;
    const largeArc = angle > Math.PI ? 1 : 0;
    const x1 = cx + r * Math.cos(startAngle);
    const y1 = cy + r * Math.sin(startAngle);
    const x2 = cx + r * Math.cos(endAngle);
    const y2 = cy + r * Math.sin(endAngle);
    const d = `M ${x1} ${y1} A ${r} ${r} 0 ${largeArc} 1 ${x2} ${y2}`;
    root.appendChild(svg('path', {
      d, fill: 'none', stroke: item.color || PALETTE[index % PALETTE.length], 'stroke-width': thickness,
    }));
    startAngle = endAngle;
  });

  // 中心文本
  root.appendChild(svg('text', {
    x: cx, y: cy - 2, 'text-anchor': 'middle', fill: '#e6edf3', 'font-size': 22, 'font-family': 'monospace',
  }, valueFmt(total)));
  if (centerLabel) {
    root.appendChild(svg('text', {
      x: cx, y: cy + 18, 'text-anchor': 'middle', fill: '#6f7d90', 'font-size': 11,
    }, centerLabel));
  }

  // 图例（右侧）
  let ly = cy - (items.length * 22) / 2 + 6;
  items.forEach((item, index) => {
    const color = item.color || PALETTE[index % PALETTE.length];
    root.appendChild(svg('rect', { x: 280, y: ly - 9, width: 11, height: 11, rx: 2, fill: color }));
    root.appendChild(svg('text', { x: 298, y: ly, fill: '#a7b4c4', 'font-size': 12 }, clip(item.label, 16)));
    root.appendChild(svg('text', {
      x: W - 24, y: ly, 'text-anchor': 'end', fill: '#e6edf3', 'font-size': 12, 'font-family': 'monospace',
    }, `${valueFmt(item.value)}`));
    ly += 22;
  });

  clearChart(container);
  container.appendChild(root);
}

/* ------------------------------------------------------------------ */
/* X-bar 控制图                                                         */
/* ------------------------------------------------------------------ */

/** 子样本量 n 对应的 d2 常数（用于由 R-bar 估计组内标准差） */
const D2 = { 2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534, 7: 2.704, 8: 2.847, 9: 2.970, 10: 3.078 };

/**
 * 计算 X-bar 控制图的控制限（与后端 spc.xbar_r_chart 同一算法）
 * 子组均值作为控制图上的点；R-bar/d2 估计组内标准差，sigma_xbar = sigma / sqrt(n)。
 * @param {number[]} points 原始实测值序列
 * @param {number} subgroup 子组容量
 * @returns {{cl:number,ucl:number,lcl:number,sigma:number,means:number[]}}
 */
export function computeXbarLimits(points, subgroup = 5) {
  const values = (points || []).map(Number).filter(Number.isFinite);
  if (!values.length) return { cl: 0, ucl: 0, lcl: 0, sigma: 0, means: [] };

  const size = Math.max(2, Math.min(subgroup, 10));
  const groups = [];
  for (let i = 0; i < values.length; i += size) groups.push(values.slice(i, i + size));
  const means = groups.map((g) => g.reduce((a, b) => a + b, 0) / g.length);
  const cl = means.reduce((a, b) => a + b, 0) / means.length;

  const ranges = groups.filter((g) => g.length > 1).map((g) => Math.max(...g) - Math.min(...g));
  let sigma = 0;
  if (ranges.length) {
    const rbar = ranges.reduce((a, b) => a + b, 0) / ranges.length;
    sigma = rbar / (D2[size] || 2.326) / Math.sqrt(size);
  } else {
    const n = values.length;
    if (n > 1) {
      const mean = values.reduce((a, b) => a + b, 0) / n;
      sigma = Math.sqrt(values.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1)) / Math.sqrt(n);
    }
  }
  return { cl, ucl: cl + 3 * sigma, lcl: cl - 3 * sigma, sigma, means };
}

/**
 * X-bar 控制图：中心线 CL、上下控制限 UCL/LCL，超限点标红。
 * @param {HTMLElement} container 容器
 * @param {object} opts points:[number], cl, ucl, lcl, unit, label
 */
export function xbarChart(container, opts = {}) {
  const { points = [], cl = null, ucl = null, lcl = null, unit = '', title = 'X-bar 控制图' } = opts;
  const values = (points || []).map(Number).filter(Number.isFinite);
  if (!values.length) { emptyText(container, '该特性暂无实测数据'); return; }

  const W = 780;
  const H = 300;
  const padL = 60;
  const padR = 26;
  const padT = 30;
  const padB = 46;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const lo = Math.min(lcl ?? Math.min(...values), ...values);
  const hi = Math.max(ucl ?? Math.max(...values), ...values);
  const span = (hi - lo) || 1;
  const yMin = lo - span * 0.12;
  const yMax = hi + span * 0.12;

  const xAt = (i) => padL + (values.length === 1 ? plotW / 2 : (plotW * i) / (values.length - 1));
  const yAt = (v) => padT + plotH - ((v - yMin) / (yMax - yMin)) * plotH;

  const root = rootSvg(W, H);

  // 网格
  const ticks = 5;
  for (let i = 0; i <= ticks; i += 1) {
    const value = yMin + ((yMax - yMin) * i) / ticks;
    const y = yAt(value);
    root.appendChild(svg('line', { x1: padL, y1: y, x2: W - padR, y2: y, stroke: '#1f2a38' }));
    root.appendChild(svg('text', {
      x: padL - 10, y: y + 4, 'text-anchor': 'end', fill: '#6f7d90', 'font-size': 11,
    }, num(value, 3)));
  }

  const line = (value, color, dash, label) => {
    if (value === null || !Number.isFinite(value)) return;
    const y = yAt(value);
    root.appendChild(svg('line', {
      x1: padL, y1: y, x2: W - padR, y2: y, stroke: color, 'stroke-width': 1.4, 'stroke-dasharray': dash,
    }));
    root.appendChild(svg('text', {
      x: W - padR + 4, y: y + 4, fill: color, 'font-size': 10.5,
    }, label));
  };

  line(ucl, '#f85149', '6 4', 'UCL');
  line(lcl, '#f85149', '6 4', 'LCL');
  line(cl, '#3fb950', '4 4', 'CL');

  // 折线
  const d = values.map((v, i) => `${i === 0 ? 'M' : 'L'} ${xAt(i)} ${yAt(v)}`).join(' ');
  root.appendChild(svg('path', {
    d, fill: 'none', stroke: '#4c8dff', 'stroke-width': 1.8, 'stroke-linejoin': 'round',
  }));

  // 数据点：超限点标红
  values.forEach((v, i) => {
    const out = (ucl !== null && v > ucl) || (lcl !== null && v < lcl);
    root.appendChild(svg('circle', {
      cx: xAt(i), cy: yAt(v), r: out ? 4.6 : 3.2,
      fill: out ? '#f85149' : '#4c8dff', stroke: '#0b1017', 'stroke-width': 1.2,
    }));
  });

  // X 轴序号
  const step = Math.ceil(values.length / 12);
  values.forEach((_, i) => {
    if (i % step !== 0 && i !== values.length - 1) return;
    root.appendChild(svg('text', {
      x: xAt(i), y: H - 22, 'text-anchor': 'middle', fill: '#6f7d90', 'font-size': 10.5,
    }, String(i + 1)));
  });

  root.appendChild(svg('text', {
    x: padL, y: 14, fill: '#a7b4c4', 'font-size': 11.5,
  }, `${title}${unit ? `（单位：${unit}）` : ''}`));

  clearChart(container);
  container.appendChild(root);
}
