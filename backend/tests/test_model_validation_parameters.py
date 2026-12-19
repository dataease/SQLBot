"""Execute model validation with real DTOs and no provider/database connections."""

import ast
import asyncio
import json
from abc import ABC, abstractmethod
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import Mock

import pytest
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

BACKEND_DIR = Path(__file__).resolve().parents[1]


def load_symbol(path, name, namespace):
    source = BACKEND_DIR / path
    tree = ast.parse(source.read_text(encoding="utf-8"))
    node = next(node for node in tree.body if getattr(node, "name", None) == name)
    # Keep production handler logic while isolating unrelated auth/DB imports.
    if isinstance(node, ast.AsyncFunctionDef):
        node.decorator_list = []
    exec(
        compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"),
        namespace,
    )
    return namespace[name]


@pytest.fixture
def validation():
    namespace = {
        "BaseModel": BaseModel,
        "Field": Field,
        "List": list,
        "Dict": dict,
        "Any": Any,
        "Optional": Optional,
        "PLACEHOLDER_PREFIX": "PLACEHOLDER_",
        "json": json,
        "Trans": object,
        "StreamingResponse": StreamingResponse,
        "SQLBotLogUtil": Mock(),
    }
    schema = "apps/system/schemas/ai_model_schema.py"
    for name in ("AiModelItem", "AiModelConfigItem", "AiModelCreator"):
        load_symbol(schema, name, namespace)
    load_symbol("common/utils/utils.py", "prepare_model_arg", namespace)
    load_symbol("apps/ai_model/model_factory.py", "ModelOptionConflict", namespace)
    load_symbol("apps/ai_model/model_factory.py", "LLMConfig", namespace)

    async def stream(_question):
        yield "ok"

    factory = Mock()
    factory.create_llm.return_value = SimpleNamespace(
        llm=SimpleNamespace(astream=stream)
    )
    namespace["LLMFactory"] = factory
    handler = load_symbol("apps/system/api/aimodel.py", "check_llm", namespace)

    def run(rows, *, protocol=1, provider=None, conflict=None, streaming_warning=False):
        if provider is not None:
            namespace.update(
                ABC=ABC,
                abstractmethod=abstractmethod,
                BaseChatModel=object,
                BaseChatOpenAI=provider,
                VLLMOpenAI=provider,
                AzureChatOpenAI=object,
                Type=type,
                lru_cache=lru_cache,
            )
            for name in (
                "BaseLLM",
                "OpenAILLM",
                "OpenAIvLLM",
                "OpenAIAzureLLM",
                "LLMFactory",
            ):
                load_symbol("apps/ai_model/model_factory.py", name, namespace)
            factory.create_llm.side_effect = namespace["LLMFactory"].create_llm
            namespace["LLMFactory"] = factory
            provider.return_value = SimpleNamespace(astream=stream)

        info = namespace["AiModelCreator"](
            name="test",
            model_type=0,
            base_model="test",
            supplier=15,
            protocol=protocol,
            api_domain="https://example.test/v1",
            api_key="test-key",
            config_list=rows,
        )

        async def consume():
            translations = json.loads((BACKEND_DIR / "locales/en.json").read_text())

            def translate(key, **kwargs):
                if conflict:
                    group, name = key.split(".")
                    return translations[group][name].format(**kwargs)
                return kwargs.get("msg", key)

            response = await handler(info, translate)
            assert isinstance(response, StreamingResponse)
            return [json.loads(chunk) async for chunk in response.body_iterator]

        if conflict:
            messages = asyncio.run(consume())
            assert len(messages) == 1
            assert set(messages[0]) == {"error"}
            assert conflict in messages[0]["error"]
            assert "synthetic-other" not in messages[0]["error"]
            provider.assert_not_called()
            return messages[0]["error"]

        expected = [{"content": "ok"}]
        if streaming_warning:
            expected.insert(0, {"warning": "i18n_llm.model_streaming_required"})
        assert asyncio.run(consume()) == expected
        factory.create_llm.assert_called_once()
        return factory.create_llm.call_args.args[0].additional_params

    return run


@pytest.mark.parametrize("value", [0, 0.0, False])
def test_validation_preserves_zero_and_false(validation, value):
    result = validation(
        [
            {"key": "sample", "val": value, "name": "sample"},
            {"key": "max_tokens", "val": 1024, "name": "tokens"},
        ]
    )
    assert result == {"sample": value, "max_tokens": 1024}
    assert type(result["sample"]) is type(value)


@pytest.mark.parametrize("value", [1, 0.5, True, "0", "false", "text", [], {}])
def test_validation_preserves_other_supplied_values(validation, value):
    result = validation([{"key": "sample", "val": value, "name": "sample"}])
    assert result == {"sample": value}
    assert type(result["sample"]) is type(value)


@pytest.mark.parametrize("value", [None, ""])
def test_validation_still_skips_absent_values(validation, value):
    assert validation([{"key": "sample", "val": value, "name": "sample"}]) == {}


def test_validation_still_skips_empty_keys(validation):
    assert validation([{"key": "", "val": 1, "name": "sample"}]) == {}


@pytest.mark.parametrize(
    "value, expected",
    [
        ('{"enable_thinking": false}', {"enable_thinking": False}),
        ('["stop"]', ["stop"]),
        ('{"invalid"', '{"invalid"'),
    ],
)
def test_validation_keeps_json_conversion(validation, value, expected):
    assert validation([{"key": "sample", "val": value, "name": "sample"}]) == {
        "sample": expected,
    }


def test_validation_mixed_configuration(validation):
    assert validation(
        [
            {"key": "temperature", "val": 0, "name": "temperature"},
            {"key": "stream_usage", "val": False, "name": "stream_usage"},
            {"key": "max_tokens", "val": 1024, "name": "tokens"},
            {"key": "extra_body", "val": '{"enable_thinking": false}', "name": "extra"},
            {"key": "omitted", "val": None, "name": "omitted"},
        ]
    ) == {
        "temperature": 0,
        "stream_usage": False,
        "max_tokens": 1024,
        "extra_body": {"enable_thinking": False},
    }


@pytest.mark.parametrize(
    "protocol, streaming_key, constructor_options",
    [
        (
            1,
            "stream_usage",
            {
                "model": "test",
                "api_key": "test-key",
                "base_url": "https://example.test/v1",
            },
        ),
        (
            2,
            "streaming",
            {
                "model_name": "test",
                "openai_api_key": "test-key",
                "openai_api_base": "https://example.test/v1",
            },
        ),
    ],
)
def test_validation_resolves_constructor_option_conflicts(
    validation, protocol, streaming_key, constructor_options
):
    provider = Mock()
    params = {streaming_key: False, "temperature": 0}
    params.update(constructor_options)

    assert (
        validation(
            [{"key": key, "val": value, "name": key} for key, value in params.items()],
            protocol=protocol,
            provider=provider,
            streaming_warning=protocol == 2,
        )
        == params
    )
    provider.assert_called_once_with(
        **constructor_options, **{streaming_key: protocol == 2, "temperature": 0}
    )


@pytest.mark.parametrize("key", ["streaming", "stream"])
@pytest.mark.parametrize("value", ["", None])
def test_vllm_connection_warns_for_blank_streaming_options(validation, key, value):
    provider = Mock()
    validation(
        [{"key": key, "val": value, "name": key}],
        protocol=2,
        provider=provider,
        streaming_warning=True,
    )
    provider.assert_called_once_with(
        openai_api_key="test-key",
        openai_api_base="https://example.test/v1",
        model_name="test",
        streaming=True,
    )


@pytest.mark.parametrize("protocol", [1, 2])
@pytest.mark.parametrize(
    "option, value, field",
    [
        ("base_url", "", "base_url"),
        ("base_url", None, "base_url"),
        ("api_key", "synthetic-other-key", "api_key"),
        ("extra_body", {"model": "synthetic-other-model"}, "extra_body.model"),
    ],
)
def test_connection_rejects_fixed_option_conflicts(
    validation, protocol, option, value, field
):
    message = validation(
        [{"key": option, "val": value, "name": option}],
        protocol=protocol,
        provider=Mock(),
        conflict=field,
    )
    if option == "api_key":
        assert "Remove that parameter" in message


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize(
    "stream_usage", [False, True, pytest.param(None, id="default")]
)
def test_openai_stream_usage_reaches_provider_request(
    asynchronous, stream_usage, real_adapters
):
    import httpx

    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        chunks = [
            {
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ]
            }
        ]
        if payload.get("stream_options", {}).get("include_usage"):
            chunks.append(
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 2,
                        "completion_tokens": 1,
                        "total_tokens": 3,
                    },
                }
            )
        body = (
            "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
            + "data: [DONE]\n\n"
        )
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=body
        )

    usage_options = {} if stream_usage is None else {"stream_usage": stream_usage}
    expected_usage = True if stream_usage is None else stream_usage

    def make_model(**client_options):
        config = real_adapters["LLMConfig"](
            model_type="openai",
            model_name="test",
            api_key="test-key",
            api_base_url="https://example.test/v1",
            additional_params={
                **usage_options,
                "temperature": 0,
                "extra_body": {"model_kwargs": {"model": "aux-model"}},
                **client_options,
            },
        )
        return real_adapters["OpenAILLM"](config).llm

    async def consume_async():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return [
                chunk
                async for chunk in make_model(http_async_client=client).astream("test")
            ]

    if asynchronous:
        chunks = asyncio.run(consume_async())
    else:
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            chunks = list(make_model(http_client=client).stream("test"))

    assert len(requests) == 1
    assert requests[0]["stream"] is True
    assert requests[0]["model"] == "test"
    assert requests[0]["temperature"] == 0
    assert requests[0]["model_kwargs"] == {"model": "aux-model"}
    assert (
        requests[0].get("stream_options", {}).get("include_usage", False)
        is expected_usage
    )
    assert "".join(chunk.content for chunk in chunks) == "ok"
    usage = [chunk.usage_metadata for chunk in chunks if chunk.usage_metadata]
    assert [item["total_tokens"] for item in usage] == ([3] if expected_usage else [])


@pytest.mark.parametrize("stream_usage", [None, True, False])
def test_azure_defaults_stream_usage_without_overriding_configuration(stream_usage):
    provider = Mock()
    namespace = {
        "ABC": ABC,
        "abstractmethod": abstractmethod,
        "BaseChatModel": object,
        "BaseModel": BaseModel,
        "Optional": Optional,
        "Dict": dict,
        "Any": Any,
        "AzureChatOpenAI": provider,
    }
    for name in ("LLMConfig", "BaseLLM", "OpenAIAzureLLM"):
        load_symbol("apps/ai_model/model_factory.py", name, namespace)
    params = {"api_version": "2024-06-01", "deployment_name": "gpt-4o"}
    if stream_usage is not None:
        params["stream_usage"] = stream_usage

    namespace["OpenAIAzureLLM"](
        namespace["LLMConfig"](
            model_type="azure",
            model_name="gpt-4o",
            api_key="test-key",
            api_base_url="https://example.openai.azure.com",
            additional_params=params,
        )
    )

    provider.assert_called_once()
    kwargs = provider.call_args.kwargs
    assert kwargs["streaming"] is True
    assert kwargs["api_version"] == "2024-06-01"
    assert kwargs["deployment_name"] == "gpt-4o"
    assert kwargs["stream_usage"] is (True if stream_usage is None else stream_usage)


@pytest.fixture
def real_adapters():
    from langchain_community.llms import VLLMOpenAI

    from apps.ai_model.openai.llm import BaseChatOpenAI

    path = "apps/ai_model/model_factory.py"
    ns = {
        "BaseModel": BaseModel,
        "Dict": dict,
        "Optional": Optional,
        "Any": Any,
        "ABC": ABC,
        "abstractmethod": abstractmethod,
        "BaseChatModel": object,
        "VLLMOpenAI": VLLMOpenAI,
        "BaseChatOpenAI": BaseChatOpenAI,
    }
    for name in (
        "ModelOptionConflict",
        "LLMConfig",
        "BaseLLM",
        "OpenAIvLLM",
        "OpenAILLM",
    ):
        load_symbol(path, name, ns)
    return ns


def test_vllm_request_uses_form_fields_and_still_streams(real_adapters, monkeypatch):
    import httpx
    import openai

    requests = []

    def respond(request):
        requests.append(
            (
                str(request.url),
                request.headers["authorization"],
                json.loads(request.content),
            )
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content='data: {"choices":[{"text":"ok","index":0,"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        sdk_client = openai.OpenAI
        monkeypatch.setattr(
            openai,
            "OpenAI",
            lambda **kwargs: sdk_client(**{**kwargs, "http_client": client}),
        )
        config = real_adapters["LLMConfig"](
            model_type="vllm",
            model_name="form-model",
            api_key="form-key",
            api_base_url="https://form.invalid/v1",
            additional_params={
                "model": "form-model",
                "base_url": "https://form.invalid/v1",
                "api_key": "form-key",
                "temperature": 0,
                "streaming": False,
                "model_kwargs": {
                    "extra_body": {
                        "model": "form-model",
                        "stream": False,
                        "model_kwargs": {"model": "aux-model"},
                    }
                },
            },
        )
        assert "".join(real_adapters["OpenAIvLLM"](config).llm.stream("hello")) == "ok"

    assert len(requests) == 1
    url, authorization, payload = requests[0]
    assert url == "https://form.invalid/v1/completions"
    assert authorization == "Bearer form-key"
    assert payload["model"] == "form-model"
    assert payload["stream"] is True
    assert payload["temperature"] == 0
    assert payload["model_kwargs"] == {"model": "aux-model"}
    assert config.additional_params["model_kwargs"]["extra_body"]["stream"] is False


@pytest.fixture
def save_namespace(real_adapters):
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    ns = dict(
        real_adapters,
        AiModelCreator=object,
        AiModelEditor=object,
        AiModelConfigItem=object,
        Trans=object,
        HTTPException=HTTPException,
        SessionDep=object,
        json=json,
        get_timestamp=lambda: 1,
        select=Mock(),
        func=Mock(),
        AiModelDetail=SimpleNamespace(
            id=1, model_validate=lambda data: SimpleNamespace(**data)
        ),
        sqlbot_decrypt=AsyncMock(side_effect=["https://form.invalid/v1", "form-key"]),
    )
    load_symbol("common/utils/utils.py", "prepare_model_arg", ns)
    for name in (
        "model_options_from_form",
        "validated_model_options",
        "add_model",
        "update_model",
    ):
        load_symbol("apps/system/api/aimodel.py", name, ns)
    return ns


@pytest.mark.parametrize("entry", ["add_model", "update_model"])
def test_save_does_not_persist_equal_credential_aliases(save_namespace, entry):
    raw = [
        {"key": "api_key", "name": "duplicate key", "val": "form-key"},
        {"key": "temperature", "name": "temperature", "val": 0},
        {
            "key": "model_kwargs",
            "name": "SDK options",
            "val": '{"openai_api_key":"form-key","stream_usage":false}',
        },
    ]
    fields = {
        "id": "7",
        "api_domain": "encrypted-domain",
        "api_key": "encrypted-key",
        "base_model": "form-model",
        "protocol": 2,
        "config_list": raw,
    }
    info = SimpleNamespace(
        **{
            **fields,
            "config_list": [
                SimpleNamespace(**r, model_dump=lambda r=r, **_: r.copy()) for r in raw
            ],
        },
        model_dump=lambda **_: fields.copy(),
    )
    session = Mock()
    session.exec.return_value.one.return_value = 1
    row = session.get.return_value
    asyncio.run(save_namespace[entry](session, info, lambda key, **_: key))
    if entry == "add_model":
        data = vars(session.add.call_args.args[0])
    else:
        data = row.sqlmodel_update.call_args.args[0]
    assert data["api_key"] == "encrypted-key"
    assert "form-key" not in data["config"]
    rows = json.loads(data["config"])
    assert rows[0] == raw[1]
    assert rows[1]["name"] == "SDK options"
    assert json.loads(rows[1]["val"]) == {"stream_usage": False}


@pytest.mark.parametrize("entry", ["add_model", "update_model"])
@pytest.mark.parametrize(
    "key, value, expected",
    [
        ("streaming", False, "i18n_llm.model_streaming_required"),
        ("base_url", "", "i18n_llm.model_option_conflict"),
        ("base_url", None, "i18n_llm.model_option_conflict"),
    ],
)
def test_conflicting_options_are_rejected_before_save(
    save_namespace, entry, key, value, expected
):
    from fastapi import HTTPException

    info = SimpleNamespace(
        id=7,
        protocol=2,
        base_model="form-model",
        api_domain="encrypted-domain",
        api_key="encrypted-key",
        config_list=[SimpleNamespace(key=key, val=value)],
    )
    session = Mock()
    row = session.get.return_value
    with pytest.raises(HTTPException) as rejected:
        asyncio.run(save_namespace[entry](session, info, lambda key, **_: key))
    assert rejected.value.status_code == 400
    assert rejected.value.detail == expected
    row.sqlmodel_update.assert_not_called()
    session.add.assert_not_called()
    session.commit.assert_not_called()
