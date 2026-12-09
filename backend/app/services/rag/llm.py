'''LLM 客户端：DeepSeek（OpenAI 兼容协议）+ 无 Key 时的演示降级模式。'''
from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

#: 抽取 JSON 对象的正则（模型可能返回带 ```json 包裹的内容）
JSON_BLOCK_RE = re.compile(r'\{.*\}', re.S)


@dataclass(slots=True)
class LLMResponse:
    '''一次大模型调用的结果。'''

    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    mock: bool = False


class LLMClient:
    '''统一的大模型调用入口。

    - 配置了 ``LLM_API_KEY``（或旧的 ``DEEPSEEK_API_KEY``）时走 OpenAI 兼容接口；
    - 未配置时进入演示（mock）模式：返回可读的说明文本，保证链路可跑通。
    '''

    def __init__(self) -> None:
        self._client = None
        self.mock = not bool(settings.resolved_llm_api_key)

    @property
    def model(self) -> str:
        return settings.llm_model

    def _ensure_client(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=settings.resolved_llm_api_key,
                base_url=settings.resolved_llm_base_url,
                timeout=settings.llm_timeout,
                max_retries=0,
            )
        return self._client

    def _mock_answer(self, messages: list[dict[str, str]]) -> str:
        question = ''
        for message in reversed(messages):
            if message.get('role') == 'user':
                question = message.get('content', '')
                break
        return (
            '[演示模式] 当前未配置 LLM_API_KEY，无法调用真实大模型。\n'
            f'你的提问：{question[:300]}\n'
            '请在 .env 中填入 LLM_API_KEY 后重启 api 服务，即可获得带引用溯源的专业回答。'
        )

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        model: str | None = None,
        json_mode: bool = False,
    ) -> LLMResponse:
        '''同步对话接口。失败时按配置重试，最终抛出 RuntimeError。'''
        if self.mock:
            return LLMResponse(content=self._mock_answer(messages), model='mock', mock=True)

        payload: dict = {
            'model': model or settings.llm_model,
            'messages': messages,
            'temperature': settings.llm_temperature if temperature is None else temperature,
            'max_tokens': max_tokens or settings.llm_max_tokens,
            'stream': False,
        }
        if json_mode:
            payload['response_format'] = {'type': 'json_object'}

        last_error: Exception | None = None
        for attempt in range(settings.llm_max_retries + 1):
            try:
                client = self._ensure_client()
                response = client.chat.completions.create(**payload)
                usage = getattr(response, 'usage', None)
                content = response.choices[0].message.content or ''
                return LLMResponse(
                    content=content,
                    model=response.model or payload['model'],
                    prompt_tokens=getattr(usage, 'prompt_tokens', 0) or 0,
                    completion_tokens=getattr(usage, 'completion_tokens', 0) or 0,
                )
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning('LLM 调用失败(第%s次): %s', attempt + 1, exc)
                if attempt < settings.llm_max_retries:
                    time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f'LLM 调用失败: {last_error}')

    def chat_json(self, messages: list[dict[str, str]], **kwargs) -> dict:
        '''要求模型返回 JSON 对象；解析失败返回空字典而不抛异常。'''
        response = self.chat(messages, json_mode=True, **kwargs)
        return self.parse_json(response.content)

    @staticmethod
    def parse_json(raw: str) -> dict:
        '''从模型输出中解析 JSON（兼容 ```json 包裹与前后缀说明）。'''
        if not raw:
            return {}
        text = raw.strip()
        match = JSON_BLOCK_RE.search(text)
        if not match:
            return {}
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            logger.warning('LLM 返回的 JSON 解析失败: %s', raw[:200])
            return {}
        return data if isinstance(data, dict) else {}

    def stream(self, messages: list[dict[str, str]], **kwargs) -> Iterator[str]:
        '''流式输出，逐段 yield 增量文本。'''
        if self.mock:
            text = self._mock_answer(messages)
            for index in range(0, len(text), 24):
                yield text[index : index + 24]
            return

        payload: dict = {
            'model': kwargs.pop('model', None) or settings.llm_model,
            'messages': messages,
            'temperature': kwargs.pop('temperature', None) if kwargs.get('temperature') is not None else settings.llm_temperature,
            'max_tokens': kwargs.pop('max_tokens', None) or settings.llm_max_tokens,
            'stream': True,
        }
        client = self._ensure_client()
        stream = client.chat.completions.create(**payload)
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            content = getattr(delta, 'content', None)
            if content:
                yield content


_client: LLMClient | None = None


def get_llm_client() -> LLMClient:
    '''获取进程内单例 LLM 客户端。'''
    global _client
    if _client is None:
        _client = LLMClient()
    return _client
