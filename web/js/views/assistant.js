/**
 * views/assistant.js —— 智能质检助手
 * 接口：POST /chat/stream（SSE）、GET /knowledge-bases
 * 说明：因 EventSource 仅支持 GET，这里使用 fetch + ReadableStream 手动解析 SSE。
 * 事件约定（docs/contracts.md 第 10 节）：
 *   {"type":"citations","citations":[...]} / {"type":"delta","content":"..."}
 *   {"type":"done","answer":"...","elapsed_ms":123,"mock":false,"llm_model":"deepseek-chat"}
 */
import { get, post, streamSSE } from '../api.js';
import { el, clear, toast, esc, emptyState, fmtNum } from '../ui.js';

/* ------------------------------------------------------------------ */
/* 文本渲染                                                            */
/* ------------------------------------------------------------------ */

/**
 * 将回答文本渲染为安全 HTML：先整体转义，再把 [S1] 标注替换为引用角标。
 * @param {string} text 原始回答
 * @returns {string} 安全 HTML
 */
function renderAnswerHtml(text) {
  return esc(text)
    .replace(/\n/g, '<br>')
    .replace(/\[S(\d+)\]/g, '<span class="cite-chip">S$1</span>');
}

/* ------------------------------------------------------------------ */
/* 视图渲染                                                            */
/* ------------------------------------------------------------------ */

/**
 * 渲染智能质检助手视图
 * @param {HTMLElement} container 视图容器
 */
export async function render(container) {
  clear(container);

  let kbList = [];
  const selectedKb = new Set();
  let conversationId = null;
  let lastQuestion = '';
  let sending = false;
  let lastCitations = [];

  /* ---------------- 页面头 ---------------- */
  container.appendChild(el('div', { class: 'page-head' }, [
    el('div', {}, [
      el('div', { class: 'page-title', text: '智能质检助手' }),
      el('div', { class: 'page-sub', text: '基于质量知识库的 RAG 问答，回答附带可溯源的引用片段' }),
    ]),
    el('div', { class: 'page-actions' }, [
      el('button', { class: 'btn btn-sm', type: 'button', onclick: () => newConversation() }, '新建会话'),
    ]),
  ]));

  /* ---------------- 布局 ---------------- */
  const scroll = el('div', { class: 'chat-scroll' });
  const bubble = el('div', { class: 'chat-bubble' });
  const meta = el('div', { class: 'who' });
  const sideBox = el('div');
  const composerInput = el('textarea', { placeholder: '例如：Φ50h7 尺寸超差的判定依据是什么？请给出条款出处。', rows: '3' });
  const sendBtn = el('button', { class: 'btn btn-primary', type: 'button' }, '发送');
  const kbScope = el('div', { class: 'kb-scope' });

  const chatPanel = el('div', { class: 'card chat-panel' }, [
    el('div', { class: 'card-head' }, [
      el('div', { class: 'card-title', text: '对话' }),
      el('div', { class: 'muted', style: { fontSize: '12px' }, text: 'Enter 发送 / Shift+Enter 换行' }),
    ]),
    scroll,
    el('div', { class: 'chat-composer' }, [
      el('div', { class: 'row', style: { marginBottom: '8px' } }, [
        el('span', { class: 'muted', style: { fontSize: '12px' }, text: '知识库范围：' }),
        kbScope,
      ]),
      composerInput,
      el('div', { class: 'composer-bar' }, [
        el('span', { class: 'muted', style: { fontSize: '11.5px' }, id: 'chat-status' }, '选择全部知识库则表示不限定范围'),
        el('div', { class: 'row' }, [sendBtn]),
      ]),
    ]),
  ]);

  const sidePanel = el('div', { class: 'card chat-side' }, [
    el('div', { class: 'card-head' }, el('div', { class: 'card-title', text: '引用溯源' })),
    sideBox,
  ]);

  container.appendChild(el('div', { class: 'chat-layout' }, [chatPanel, sidePanel]));

  /* ---------------- 知识库范围 ---------------- */

  /** 加载知识库复选项 */
  async function loadKbScope() {
    try {
      kbList = (await get('/knowledge-bases')) || [];
    } catch (err) {
      kbList = [];
    }
    clear(kbScope);
    if (!kbList.length) {
      kbScope.appendChild(el('span', { class: 'muted', style: { fontSize: '12px' }, text: '暂无知识库' }));
      return;
    }
    kbList.forEach((kb) => {
      const checkbox = el('input', { type: 'checkbox', value: kb.id });
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) selectedKb.add(kb.id);
        else selectedKb.delete(kb.id);
        chip.classList.toggle('on', checkbox.checked);
      });
      const chip = el('label', { class: 'kb-chip', title: kb.description || kb.name }, [checkbox, el('span', { text: kb.name })]);
      kbScope.appendChild(chip);
    });
  }

  /* ---------------- 引用面板 ---------------- */

  /** 渲染引用列表 */
  function renderCitations(citations) {
    lastCitations = citations || [];
    clear(sideBox);
    if (!lastCitations.length) {
      sideBox.appendChild(emptyState('暂无引用', '提问后将在此展示命中的知识库片段'));
      return;
    }
    lastCitations.forEach((c) => {
      const item = el('div', { class: 'citation' });
      const full = el('div', { class: 'citation-full hidden' });

      const head = el('div', { class: 'citation-head' }, [
        el('span', { class: 'citation-title', text: `[S${c.index ?? '?'}] ${c.doc_title || '未命名文档'}` }),
        el('span', { class: 'score', text: `score ${fmtNum(c.score, 4)}` }),
      ]);
      const meta = el('div', { class: 'citation-meta', text: `编号：${c.doc_no || '-'} ｜ 章节：${c.section || '-'} ｜ 页码：${c.page ?? '-'} ｜ chunk：${(c.chunk_id || '').slice(0, 8) || '-'}` });
      const snippet = el('div', { class: 'citation-snippet', text: c.snippet || '（无片段内容）' });

      // 点击展开全文：通过 chunk_id 反查所属文档的完整分块内容
      const expand = el('button', { class: 'link-btn', type: 'button' }, '展开全文片段');
      expand.addEventListener('click', async () => {
        if (!full.classList.contains('hidden')) {
          full.classList.add('hidden');
          expand.textContent = '展开全文片段';
          return;
        }
        expand.textContent = '加载中…';
        try {
          const chunks = (await get(`/documents/${c.doc_id}/chunks`, null, { silent: true })) || [];
          const hit = chunks.find((x) => x.id === c.chunk_id);
          full.textContent = hit ? hit.content : (c.snippet || '（未找到完整分块）');
        } catch (err) {
          full.textContent = c.snippet || '（加载失败）';
        }
        full.classList.remove('hidden');
        expand.textContent = '收起';
      });

      item.appendChild(head);
      item.appendChild(meta);
      item.appendChild(snippet);
      item.appendChild(el('div', { style: { marginTop: '6px' } }, expand));
      item.appendChild(full);
      sideBox.appendChild(item);
    });
  }

  /**
   * 在回答下方渲染点赞点踩按钮，用于收集质量反馈（可转评测用例）。
   * @param {HTMLElement} bubble 回答容器
   * @param {string} answer 回答文本
   * @param {Array} citations 引用列表
   */
  function renderFeedbackBar(bubble, answer, citations) {
    if (bubble.querySelector('.feedback-bar')) return;
    const bar = el('div', { class: 'feedback-bar' });
    const makeButton = (label, rating) => el('button', {
      class: 'btn btn-sm btn-ghost',
      type: 'button',
      onclick: async () => {
        try {
          await post('/loop/feedback', {
            message_id: '',
            conversation_id: conversationId || '',
            question: lastQuestion || '',
            answer: answer || '',
            rating,
            comment: '',
            citations: citations || [],
          });
          toast(rating > 0 ? '已记录感谢' : '已记录，负反馈会进入评测集候选', 'ok');
          bar.replaceChildren(el('span', { class: 'muted', text: '感谢反馈' }));
        } catch (err) {
          toast(err?.message || '反馈提交失败', 'error');
        }
      },
    }, label);
    bar.appendChild(makeButton('有帮助', 1));
    bar.appendChild(makeButton('没帮助', -1));
    bubble.appendChild(bar);
  }

  /* ---------------- 消息 ---------------- */

  /** 追加一条用户消息 */
  function addUserMessage(text) {
    scroll.appendChild(el('div', { class: 'chat-msg user' }, [
      el('div', { class: 'who', text: '我' }),
      el('div', { class: 'chat-bubble', text }),
    ]));
    scroll.scrollTop = scroll.scrollHeight;
  }

  /** 清空对话并重置会话 */
  function newConversation() {
    conversationId = null;
    clear(scroll);
    scroll.appendChild(el('div', { class: 'empty' }, [
      el('div', { class: 'empty-title', text: '开始新的质量咨询' }),
      el('div', { class: 'empty-hint', text: '例如：装配扭矩不合格的处置流程与判定标准' }),
    ]));
    renderCitations([]);
  }

  /* ---------------- 发送 ---------------- */

  /** 发送提问并流式接收回答 */
  async function send() {
    if (sending) return;
    const question = composerInput.value.trim();
    if (!question) { toast('请输入问题', 'warn'); return; }

    sending = true;
    sendBtn.disabled = true;
    sendBtn.textContent = '生成中…';
    composerInput.value = '';
    lastQuestion = question;
    addUserMessage(question);

    // 助手消息容器
    meta.textContent = '智能质检助手';
    bubble.innerHTML = '';
    const msg = el('div', { class: 'chat-msg' }, [meta, bubble]);
    scroll.appendChild(msg);
    scroll.scrollTop = scroll.scrollHeight;

    let answer = '';
    let gotCitations = false;
    const statusEl = document.getElementById('chat-status');

    try {
      await streamSSE('/chat/stream', {
        question,
        kb_ids: Array.from(selectedKb),
        conversation_id: conversationId,
        top_k: 6,
      }, async (evt) => {
        const data = evt.data || {};
        const type = data.type || evt.event;

        if (type === 'citations') {
          gotCitations = true;
          if (data.conversation_id) conversationId = data.conversation_id;
          lastCitations = data.citations || [];
          renderCitations(lastCitations);
          return;
        }

        if (type === 'delta') {
          answer += data.content || '';
          bubble.innerHTML = renderAnswerHtml(answer);
          scroll.scrollTop = scroll.scrollHeight;
          return;
        }

        if (type === 'done') {
          answer = data.answer || answer;
          bubble.innerHTML = renderAnswerHtml(answer);
          if (data.conversation_id) conversationId = data.conversation_id;
          const mockTag = data.mock ? ' · 演示模式' : '';
          meta.textContent = `智能质检助手 · ${data.llm_model || '未知模型'}${mockTag} · 耗时 ${data.elapsed_ms ?? 0} ms`;
          if (statusEl) statusEl.textContent = `本次回答耗时 ${data.elapsed_ms ?? 0} ms`;
          renderFeedbackBar(bubble, answer, lastCitations);
          return;
        }

        if (type === 'error') {
          toast(data.message || '生成失败', 'error');
          meta.textContent = `智能质检助手 · 生成失败：${data.message || '未知错误'}`;
          return;
        }
      });

      if (!gotCitations) renderCitations([]);
      if (!answer) {
        bubble.innerHTML = '<span class="muted">（未获得任何回答内容）</span>';
      }
    } catch (err) {
      toast(err?.message || '请求失败', 'error');
      meta.textContent = `智能质检助手 · 请求失败：${err?.message || '未知错误'}`;
    } finally {
      sending = false;
      sendBtn.disabled = false;
      sendBtn.textContent = '发送';
      scroll.scrollTop = scroll.scrollHeight;
    }
  }

  sendBtn.addEventListener('click', send);
  composerInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  });

  /* ---------------- 初始化 ---------------- */
  newConversation();
  await loadKbScope();
}
