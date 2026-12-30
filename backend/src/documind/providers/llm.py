"""Language models that write text, behind one interface."""

import json
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic
import httpx

from documind.core.settings import ApiSettings


class ModelError(Exception):
    """The model could not answer. ``code`` is safe to show to people."""

    def __init__(self, code: str = "model_unavailable") -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Prompt:
    system: str
    user: str
    # Includes any reasoning the model does first.
    max_tokens: int


@dataclass(frozen=True)
class Finished:
    """Always the last item of a stream that succeeded."""

    model: str
    input_tokens: int
    output_tokens: int
    was_cut_off: bool


class LanguageModel(Protocol):
    model: str

    def stream(self, prompt: Prompt) -> AsyncGenerator[str | Finished]:
        """Pieces of text, then ``Finished``. Raises ``ModelError``."""
        ...

    async def check(self) -> None:
        """Raise ``ModelError`` if the service does not know the model. Writes nothing."""
        ...

    async def close(self) -> None: ...


async def complete(model: LanguageModel, prompt: Prompt) -> tuple[str, Finished]:
    """The whole text at once."""
    text: list[str] = []
    async for item in model.stream(prompt):
        if isinstance(item, Finished):
            return "".join(text), item
        text.append(item)
    raise ModelError


def create_model(settings: ApiSettings, name: str) -> LanguageModel:
    if settings.llm_provider == "anthropic":
        return AnthropicModel(settings, name)
    return OpenAICompatibleModel(settings, name)


class OpenAICompatibleModel:
    """OpenAI's chat format, which Ollama, vLLM and many others also speak."""

    def __init__(self, settings: ApiSettings, name: str) -> None:
        key = settings.llm_api_key
        self.model = name
        self._options = settings.llm_options
        self._client = httpx.AsyncClient(
            base_url=settings.llm_base_url or "https://api.openai.com/v1",
            headers={"Authorization": f"Bearer {key.get_secret_value()}"} if key else {},
            timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=5),
        )

    async def stream(self, prompt: Prompt) -> AsyncGenerator[str | Finished]:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ],
            "max_tokens": prompt.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            **self._options,
        }
        usage: dict[str, Any] = {}
        reason = None
        try:
            async with self._client.stream("POST", "/chat/completions", json=body) as response:
                if response.status_code == 429:
                    raise ModelError("model_busy")
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    data = json.loads(line.removeprefix("data: "))
                    if "error" in data:
                        raise ModelError
                    usage = data.get("usage") or usage
                    for choice in data.get("choices", []):
                        reason = choice.get("finish_reason") or reason
                        if text := choice["delta"].get("content"):
                            yield text
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise ModelError from error
        if reason is None:  # the connection ended early, so the answer is incomplete
            raise ModelError
        if reason == "content_filter":
            raise ModelError("model_refused")
        yield Finished(
            self.model,
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
            was_cut_off=reason == "length",
        )

    async def check(self) -> None:
        try:
            response = await self._client.get("/models")
            response.raise_for_status()
            names = {str(item["id"]) for item in response.json()["data"]}
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise ModelError from error
        # Ollama adds a tag to names that have none.
        if names.isdisjoint({self.model, f"{self.model}:latest"}):
            raise ModelError("model_unknown")

    async def close(self) -> None:
        await self._client.aclose()


# Models whose refusals Anthropic can hand to another model within the same request.
_WITH_FALLBACK = ("claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-fable-5")


class AnthropicModel:
    def __init__(self, settings: ApiSettings, name: str) -> None:
        key = settings.llm_api_key
        self.model = name
        # Passages do the work here, so little reasoning is needed before answering.
        self._options: dict[str, Any] = {
            "output_config": {"effort": "low"},
            **settings.llm_options,
        }
        self._client = anthropic.AsyncAnthropic(
            api_key=key.get_secret_value() if key else None,
            base_url=settings.llm_base_url,
            timeout=anthropic.Timeout(settings.llm_timeout_seconds, connect=5),
            max_retries=1,
        )

    async def stream(self, prompt: Prompt) -> AsyncGenerator[str | Finished]:
        options = dict(self._options)
        if self.model.startswith(_WITH_FALLBACK):
            options |= {"fallbacks": "default", "betas": ["server-side-fallback-2026-07-01"]}
        try:
            async with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=prompt.max_tokens,
                system=prompt.system,
                messages=[{"role": "user", "content": prompt.user}],
                **options,
            ) as stream:
                async for text in stream.text_stream:
                    yield text
                message = await stream.get_final_message()
        except (anthropic.RateLimitError, anthropic.InternalServerError) as error:
            raise ModelError("model_busy") from error
        except (anthropic.AnthropicError, httpx.HTTPError) as error:
            raise ModelError from error
        if message.stop_reason is None:  # the connection ended early
            raise ModelError
        if message.stop_reason == "refusal":
            raise ModelError("model_refused")
        yield Finished(
            message.model,
            message.usage.input_tokens,
            message.usage.output_tokens,
            was_cut_off=message.stop_reason == "max_tokens",
        )

    async def check(self) -> None:
        try:
            await self._client.models.retrieve(self.model)
        except (anthropic.AnthropicError, httpx.HTTPError) as error:
            raise ModelError from error

    async def close(self) -> None:
        await self._client.close()
