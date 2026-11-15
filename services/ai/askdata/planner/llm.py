"""大模型客户端。只暴露一个能力: 给定 system/user 提示, 返回一个 JSON 对象。

支持:
- openai: OpenAI 兼容接口 (DeepSeek / 通义千问 DashScope 兼容模式 / Moonshot / vLLM / 私有化部署等)
- anthropic: Anthropic Messages API
- scripted: 测试用, 按顺序返回预设响应

配置 (环境变量):
    ASKDATA_LLM_PROVIDER = openai | anthropic
    ASKDATA_LLM_BASE_URL = https://api.deepseek.com/v1   (openai 兼容时)
    ASKDATA_LLM_API_KEY  = ...
    ASKDATA_LLM_MODEL    = deepseek-chat / qwen-plus / claude-... 等
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Optional, Protocol

import httpx


@dataclass
class LLMCall:
    node: str
    model: str
    prompt_version: str
    context_hash: str
    in_tokens: int = 0
    out_tokens: int = 0
    ms: int = 0

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class LLMError(Exception):
    pass


class LLMClient(Protocol):
    model: str

    def complete_json(self, system: str, user: str, *, max_tokens: int = 2000) -> tuple[dict, dict]:
        """返回 (JSON 对象, usage{in_tokens,out_tokens})。"""


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise LLMError("模型输出不是 JSON")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise LLMError(f"模型输出 JSON 解析失败: {e}") from None


class OpenAICompatible:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 60):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete_json(self, system, user, *, max_tokens=2000):
        body = {"model": self.model, "temperature": 0, "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        r = httpx.post(f"{self.base_url}/chat/completions", json=body, timeout=self.timeout,
                       headers={"Authorization": f"Bearer {self.api_key}"})
        if r.status_code >= 400:
            raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        usage = data.get("usage", {})
        return _extract_json(data["choices"][0]["message"]["content"]), {
            "in_tokens": usage.get("prompt_tokens", 0), "out_tokens": usage.get("completion_tokens", 0)}


class Anthropic:
    def __init__(self, api_key: str, model: str, base_url: str = "https://api.anthropic.com", timeout: float = 60):
        self.api_key, self.model, self.base_url, self.timeout = api_key, model, base_url.rstrip("/"), timeout

    def complete_json(self, system, user, *, max_tokens=2000):
        body = {"model": self.model, "max_tokens": max_tokens, "temperature": 0, "system": system,
                "messages": [{"role": "user", "content": user}]}
        r = httpx.post(f"{self.base_url}/v1/messages", json=body, timeout=self.timeout,
                       headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01"})
        if r.status_code >= 400:
            raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage", {})
        return _extract_json(text), {"in_tokens": usage.get("input_tokens", 0), "out_tokens": usage.get("output_tokens", 0)}


@dataclass
class Scripted:
    """测试用: 依次返回 responses 中的对象; 记录收到的提示。"""
    responses: list
    model: str = "scripted"
    prompts: list = field(default_factory=list)

    def complete_json(self, system, user, *, max_tokens=2000):
        self.prompts.append((system, user))
        if not self.responses:
            raise LLMError("scripted: 没有更多响应")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, {"in_tokens": len(system) + len(user), "out_tokens": len(json.dumps(r))}


def from_env() -> Optional[LLMClient]:
    provider = os.environ.get("ASKDATA_LLM_PROVIDER")
    if not provider:
        return None
    key = os.environ.get("ASKDATA_LLM_API_KEY", "")
    model = os.environ.get("ASKDATA_LLM_MODEL", "")
    timeout = float(os.environ.get("ASKDATA_LLM_TIMEOUT", "60"))
    if provider == "openai":
        return OpenAICompatible(os.environ.get("ASKDATA_LLM_BASE_URL", "https://api.openai.com/v1"),
                                key, model, timeout=timeout)
    if provider == "anthropic":
        return Anthropic(key, model, os.environ.get("ASKDATA_LLM_BASE_URL", "https://api.anthropic.com"),
                         timeout=timeout)
    raise ValueError(f"未知的 ASKDATA_LLM_PROVIDER: {provider}")


def timed_call(client: LLMClient, node: str, prompt_version: str, context_hash: str, system: str, user: str):
    t0 = time.monotonic()
    obj, usage = client.complete_json(system, user)
    call = LLMCall(node, client.model, prompt_version, context_hash, usage.get("in_tokens", 0),
                   usage.get("out_tokens", 0), int((time.monotonic() - t0) * 1000))
    return obj, call
