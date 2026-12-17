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

    def run(rows, *, protocol=1, provider=None):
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
            response = await handler(info, lambda key, **kwargs: kwargs.get("msg", key))
            assert isinstance(response, StreamingResponse)
            return [json.loads(chunk) async for chunk in response.body_iterator]

        expected = [{"content": "ok"}]
        if protocol == 2 and any(
            row["key"] == "streaming" and row["val"] is False for row in rows
        ):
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
        )
        == params
    )
    provider.assert_called_once_with(
        **constructor_options, **{streaming_key: protocol == 2, "temperature": 0}
    )


@pytest.mark.parametrize("stream_usage", [None, True, False])
def test_validation_defaults_stream_usage_without_overriding_configuration(
    validation, stream_usage
):
    provider = Mock()
    params = {} if stream_usage is None else {"stream_usage": stream_usage}
    assert (
        validation(
            [{"key": key, "val": value, "name": key} for key, value in params.items()],
            provider=provider,
        )
        == params
    )
    assert provider.call_args.kwargs["stream_usage"] is (
        True if stream_usage is None else stream_usage
    )


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("stream_usage", [False, True])
def test_openai_stream_usage_reaches_provider_request(asynchronous, stream_usage):
    import httpx

    from apps.ai_model.openai.llm import BaseChatOpenAI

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

    async def consume_async():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            llm = BaseChatOpenAI(
                model="test",
                api_key="test-key",
                base_url="https://example.test/v1",
                stream_usage=stream_usage,
                http_async_client=client,
            )
            return [chunk async for chunk in llm.astream("test")]

    if asynchronous:
        chunks = asyncio.run(consume_async())
    else:
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            llm = BaseChatOpenAI(
                model="test",
                api_key="test-key",
                base_url="https://example.test/v1",
                stream_usage=stream_usage,
                http_client=client,
            )
            chunks = list(llm.stream("test"))

    assert len(requests) == 1
    assert requests[0]["stream"] is True
    assert (
        requests[0].get("stream_options", {}).get("include_usage", False)
        is stream_usage
    )
    assert "".join(chunk.content for chunk in chunks) == "ok"
    usage = [chunk.usage_metadata for chunk in chunks if chunk.usage_metadata]
    assert [item["total_tokens"] for item in usage] == ([3] if stream_usage else [])


@pytest.fixture
def real_vllm():
    from langchain_community.llms import VLLMOpenAI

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
    }
    for name in ("ModelOptionConflict", "LLMConfig", "BaseLLM", "OpenAIvLLM"):
        load_symbol(path, name, ns)
    return ns


@pytest.mark.parametrize(
    "field",
    [
        "model",
        "base_url",
        "api_key",
        "model_kwargs.model",
        "extra_body.model",
        "model_kwargs.extra_body.model",
    ],
)
def test_vllm_rejects_fixed_alias_before_constructor(real_vllm, field):
    params = "different-synthetic-value"
    for part in reversed(field.split(".")):
        params = {part: params}
    config = real_vllm["LLMConfig"](
        model_type="vllm",
        model_name="form-model",
        api_key="form-key",
        api_base_url="https://form.invalid/v1",
        additional_params=params,
    )
    constructor = Mock()
    real_vllm["VLLMOpenAI"] = constructor
    with pytest.raises(real_vllm["ModelOptionConflict"]) as rejected:
        real_vllm["OpenAIvLLM"](config)
    assert rejected.value.option == field
    assert "different-synthetic-value" not in str(rejected.value)
    constructor.assert_not_called()


def test_vllm_request_uses_form_fields_and_still_streams(real_vllm, monkeypatch):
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
        config = real_vllm["LLMConfig"](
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
                    "extra_body": {"model": "form-model", "stream": False}
                },
            },
        )
        assert "".join(real_vllm["OpenAIvLLM"](config).llm.stream("hello")) == "ok"

    assert len(requests) == 1
    url, authorization, payload = requests[0]
    assert url == "https://form.invalid/v1/completions"
    assert authorization == "Bearer form-key"
    assert payload["model"] == "form-model"
    assert payload["stream"] is True
    assert payload["temperature"] == 0
    assert config.additional_params["model_kwargs"]["extra_body"]["stream"] is False


@pytest.mark.parametrize(
    "alias, value, expected",
    [
        ("base_url", "https://form.invalid/v1", None),
        ("base_url", "", "i18n_llm.model_option_conflict"),
        ("base_url", None, "i18n_llm.model_option_conflict"),
        ("temperature", None, None),
        ("api_key", "form-key", None),
        ("api_key", "different-synthetic-key", "i18n_llm.model_option_conflict"),
        ("streaming", "false", "i18n_llm.model_streaming_required"),
    ],
)
def test_save_validates_against_decrypted_form_options(
    real_vllm, alias, value, expected
):
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    ns = dict(
        real_vllm,
        AiModelCreator=object,
        AiModelConfigItem=object,
        Trans=object,
        HTTPException=HTTPException,
        sqlbot_decrypt=AsyncMock(side_effect=["https://form.invalid/v1", "form-key"]),
    )
    load_symbol("common/utils/utils.py", "prepare_model_arg", ns)
    load_symbol("apps/system/api/aimodel.py", "model_options_from_form", ns)
    validate = load_symbol("apps/system/api/aimodel.py", "validate_model_options", ns)
    info = SimpleNamespace(
        protocol=2,
        base_model="form-model",
        api_domain="encrypted-domain",
        api_key="encrypted-key",
        config_list=[SimpleNamespace(key=alias, val=value)],
    )
    if expected is None:
        asyncio.run(validate(info, lambda key, **_: key))
    else:
        with pytest.raises(HTTPException) as rejected:
            asyncio.run(validate(info, lambda key, **_: key))
        assert rejected.value.status_code == 400
        assert rejected.value.detail == expected
    assert info.api_key == "encrypted-key"
    assert info.api_domain == "encrypted-domain"


@pytest.mark.parametrize(
    "protocol, param, value, expected",
    [
        (2, "streaming", False, "i18n_llm.model_streaming_required"),
        (
            2,
            "model_kwargs",
            '{"extra_body":{"stream":false}}',
            "i18n_llm.model_streaming_required",
        ),
        (2, "streaming", True, None),
        (1, "streaming", False, None),
    ],
)
def test_model_edit_details_warn_before_save(
    real_vllm, protocol, param, value, expected
):
    from unittest.mock import AsyncMock

    row = SimpleNamespace(
        api_key="",
        api_domain="",
        protocol=protocol,
        base_model="test",
        config=json.dumps([{"key": param, "val": value, "name": param}]),
    )
    ns = dict(
        real_vllm,
        SessionDep=object,
        Trans=object,
        Path=lambda **_: 1,
        List=list,
        AiModelConfigItem=SimpleNamespace,
        AiModelEditDetail=SimpleNamespace,
        AiModelDetail=SimpleNamespace(
            model_validate=lambda item: SimpleNamespace(
                model_dump=lambda **_: vars(item).copy()
            )
        ),
        sqlbot_decrypt=AsyncMock(),
        json=json,
    )
    load_symbol("common/utils/utils.py", "prepare_model_arg", ns)
    load_symbol("apps/system/api/aimodel.py", "model_options_from_form", ns)
    read = load_symbol("apps/system/api/aimodel.py", "get_model_by_id", ns)
    result = asyncio.run(read(SimpleNamespace(get=lambda *_: row), lambda key: key, 1))
    assert getattr(result, "streaming_warning", None) == expected
    assert result.config_list[0].val == value
