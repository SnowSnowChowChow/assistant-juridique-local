import asyncio

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.domain.schemas import MessageCreate
from app.providers.local import LocalOpenAICompatibleLLM


class FakeResponse:
    def __init__(self, data: dict[str, object] | None = None) -> None:
        self.data = data or {"message": {"content": "Réponse de test."}}

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict[str, object]:
        return self.data


class FakeClient:
    def __init__(
        self, calls: list[tuple[str, dict[str, object]]],
        loaded_models: set[str] | None = None,
        **_kwargs: object,
    ) -> None:
        self.calls = calls
        self.loaded_models = loaded_models if loaded_models is not None else set()

    async def __aenter__(self) -> "FakeClient":
        return self

    async def __aexit__(self, *_args: object) -> None:
        pass

    async def get(self, _endpoint: str) -> FakeResponse:
        return FakeResponse({"models": [{"name": name} for name in self.loaded_models]})

    async def post(self, endpoint: str, *, json: dict[str, object]) -> FakeResponse:
        self.calls.append((endpoint, json))
        if endpoint.endswith("/api/generate"):
            self.loaded_models.discard(str(json["model"]))
        elif endpoint.endswith("/api/chat"):
            self.loaded_models.add(str(json["model"]))
        return FakeResponse()


@pytest.mark.asyncio
async def test_flash_uses_qwen_9b_without_thinking(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        "app.providers.local.httpx.AsyncClient",
        lambda **kwargs: FakeClient(calls, **kwargs),
    )
    settings = Settings(
        _env_file=None,
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_model="hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S",
        llm_flash_model="qwen3.5:9b",
    )
    llm = LocalOpenAICompatibleLLM(settings)

    answer = await llm.complete(
        [{"role": "user", "content": "Bonjour"}],
        thinking=False,
        model=settings.llm_flash_model,
    )

    assert answer == "Réponse de test."
    endpoint, body = calls[0]
    assert endpoint == "http://127.0.0.1:11434/api/chat"
    assert body["model"] == "qwen3.5:9b"
    assert body["think"] is False
    assert body["options"]["num_predict"] == 2048


@pytest.mark.asyncio
async def test_switch_to_deep_unloads_flash_before_loading_27b(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    loaded = {"qwen3.5:9b"}
    monkeypatch.setattr(
        "app.providers.local.httpx.AsyncClient",
        lambda **kwargs: FakeClient(calls, loaded, **kwargs),
    )
    settings = Settings(
        _env_file=None,
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_model="hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S",
        llm_flash_model="qwen3.5:9b",
    )
    llm = LocalOpenAICompatibleLLM(settings)

    await llm.complete([{"role": "user", "content": "Test"}], model=settings.llm_model)

    assert calls[0][0] == "http://127.0.0.1:11434/api/generate"
    assert calls[0][1] == {
        "model": settings.llm_flash_model,
        "prompt": "",
        "stream": False,
        "keep_alive": 0,
    }
    assert calls[1][0] == "http://127.0.0.1:11434/api/chat"
    assert calls[1][1]["model"] == settings.llm_model
    assert loaded == {settings.llm_model}


@pytest.mark.asyncio
async def test_switch_to_flash_unloads_27b_before_loading_9b(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    settings = Settings(
        _env_file=None,
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_model="hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S",
        llm_flash_model="qwen3.5:9b",
    )
    loaded = {settings.llm_model}
    monkeypatch.setattr(
        "app.providers.local.httpx.AsyncClient",
        lambda **kwargs: FakeClient(calls, loaded, **kwargs),
    )
    llm = LocalOpenAICompatibleLLM(settings)

    await llm.complete(
        [{"role": "user", "content": "Test"}], model=settings.llm_flash_model
    )

    assert calls[0][1]["model"] == settings.llm_model
    assert calls[0][1]["keep_alive"] == 0
    assert calls[1][1]["model"] == settings.llm_flash_model
    assert loaded == {settings.llm_flash_model}


@pytest.mark.asyncio
async def test_switch_waits_for_current_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    loaded: set[str] = set()
    first_started = asyncio.Event()
    release_first = asyncio.Event()

    class WaitingClient(FakeClient):
        async def post(self, endpoint: str, *, json: dict[str, object]) -> FakeResponse:
            result = await super().post(endpoint, json=json)
            if endpoint.endswith("/api/chat") and json["model"] == "qwen3.5:9b":
                first_started.set()
                await release_first.wait()
            return result

    monkeypatch.setattr(
        "app.providers.local.httpx.AsyncClient",
        lambda **kwargs: WaitingClient(calls, loaded, **kwargs),
    )
    settings = Settings(
        _env_file=None,
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_model="hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_S",
        llm_flash_model="qwen3.5:9b",
    )
    llm = LocalOpenAICompatibleLLM(settings)
    first = asyncio.create_task(
        llm.complete([{"role": "user", "content": "Flash"}], model=settings.llm_flash_model)
    )
    await asyncio.wait_for(first_started.wait(), timeout=1)
    second = asyncio.create_task(
        llm.complete([{"role": "user", "content": "Approfondi"}], model=settings.llm_model)
    )
    await asyncio.sleep(0)
    assert [endpoint for endpoint, _body in calls] == [
        "http://127.0.0.1:11434/api/chat"
    ]
    release_first.set()
    await asyncio.gather(first, second)
    assert [endpoint for endpoint, _body in calls] == [
        "http://127.0.0.1:11434/api/chat",
        "http://127.0.0.1:11434/api/generate",
        "http://127.0.0.1:11434/api/chat",
    ]


def test_only_supported_modes_are_accepted() -> None:
    assert MessageCreate(content="Bonjour", analysis_mode="flash").analysis_mode == "flash"
    with pytest.raises(ValidationError):
        MessageCreate(content="Bonjour", analysis_mode="model:arbitrary")
