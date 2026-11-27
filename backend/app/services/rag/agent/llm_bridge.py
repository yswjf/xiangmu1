'''LLM 桥接层。

智能体不直接用 ChatOpenAI，而是包装现有的 LLMClient，这样能原样继承
六项已有能力：json_mode、宽容 JSON 解析、流式增量、手工重试退避、
无 Key 时的 mock 降级、token 用量统计。
'''
from __future__ import annotations

from collections.abc import Iterator

from app.core.logging import get_logger
from app.services.rag.llm import LLMClient, get_llm_client

logger = get_logger(__name__)


class AgentLLM:
    '''给智能体节点用的模型端口。'''

    def __init__(self, client: LLMClient | None = None) -> None:
        self._client = client or get_llm_client()

    @property
    def mock(self) -> bool:
        '''是否处于无 Key 的演示模式。'''
        return self._client.mock

    def json(self, messages: list[dict[str, str]], *, max_tokens: int | None = None,
               temperature: float | None = None) -> tuple[dict, int, int]:
        '''调用模型并解析 JSON。

        :param messages: 消息列表
        :param max_tokens: 最大输出 token
        :return: (解析结果, prompt_tokens, completion_tokens)，解析失败返回空字典
        '''
        try:
            response = self._client.chat(
                messages, max_tokens=max_tokens, json_mode=True, temperature=temperature
            )
        except Exception as exc:  # noqa: BLE001 - 节点必须能在模型失败时继续
            logger.warning('智能体 JSON 调用失败：%s', exc)
            return {}, 0, 0
        return self._client.parse_json(response.content), response.prompt_tokens, response.completion_tokens

    def text(self, messages: list[dict[str, str]], *, max_tokens: int | None = None,
              temperature: float | None = None) -> tuple[str, int, int]:
        '''调用模型取文本。

        :param messages: 消息列表
        :param max_tokens: 最大输出 token
        :return: (文本, prompt_tokens, completion_tokens)
        '''
        try:
            response = self._client.chat(messages, max_tokens=max_tokens, temperature=temperature)
        except Exception as exc:  # noqa: BLE001
            logger.warning('智能体文本调用失败：%s', exc)
            return '', 0, 0
        return response.content, response.prompt_tokens, response.completion_tokens

    def stream_text(self, messages: list[dict[str, str]], *, max_tokens: int | None = None,
                   temperature: float | None = None) -> Iterator[tuple[str, int, int]]:
        '''流式调用模型。

        :param messages: 消息列表
        :param max_tokens: 最大输出 token
        :return: (增量文本, prompt_tokens, completion_tokens) 的迭代器
        '''
        try:
            for piece in self._client.stream(messages, max_tokens=max_tokens, temperature=temperature):
                yield piece, 0, 0
        except Exception as exc:  # noqa: BLE001
            logger.warning('智能体流式调用失败：%s', exc)
