"""Language-specific model selection; translation and rendering stay in the existing pipelines."""
from __future__ import annotations

from typing import Any

from content_factory.generation.agents.base.llm_client import LLMClientProtocol
from content_factory.platform.llm.model_registry import ModelRegistry

CHINESE_TRANSLATOR_ROLE = "translator_zh_cn"


class ChineseModelClient:
    """Forward the existing request through the approved Chinese model role."""

    def __init__(self, client: LLMClientProtocol) -> None:
        self.client = client
        registry = getattr(client, "registry", None)
        if isinstance(registry, ModelRegistry) and (
            CHINESE_TRANSLATOR_ROLE not in registry.roles
            or not registry.roles[CHINESE_TRANSLATOR_ROLE].configured_routes_only
        ):
            raise RuntimeError("Не настроен закреплённый маршрут translator_zh_cn")

    def complete(self, system: str, user: str, response_format: str | None = None,
                 temperature: float | None = None, max_tokens: int | None = None, **kwargs: Any) -> str:
        # Polza requires nested reasoning. GPT-6.2 Sol uses its own sampling defaults.
        kwargs["llm_role"] = CHINESE_TRANSLATOR_ROLE
        body = dict(kwargs.pop("extra_body", None) or {})
        body["reasoning"] = {"effort": "low"}
        return self.client.complete(system=system, user=user, response_format=response_format,
                                    temperature=None, max_tokens=max_tokens, extra_body=body, **kwargs)

    def __getattr__(self, name: str) -> Any:
        # Preserve existing gateway usage/trace access through this thin routing adapter.
        return getattr(self.client, name)


def translation_model_client(client: LLMClientProtocol, target_language: str) -> LLMClientProtocol:
    """Other languages retain the identical client and configuration."""
    if target_language.strip().lower() != "zh-cn" or isinstance(client, ChineseModelClient):
        return client
    return ChineseModelClient(client)
