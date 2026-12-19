from functools import lru_cache
import json
from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, Type

from langchain.chat_models.base import BaseChatModel
from pydantic import BaseModel
from sqlmodel import Session, select

from apps.ai_model.openai.llm import BaseChatOpenAI
from apps.system.models.system_model import AiModelDetail
from common.core.db import engine
from common.error import SingleMessageError
from common.utils.locale import I18n
from common.utils.crypto import sqlbot_decrypt
from common.utils.utils import prepare_model_arg
from langchain_community.llms import VLLMOpenAI
from langchain_openai import AzureChatOpenAI


# from langchain_community.llms import Tongyi, VLLM

class ModelOptionConflict(ValueError):
    def __init__(self, option: str):
        self.option = option
        super().__init__(f"Advanced parameter conflicts with model configuration: {option}")

    @property
    def message_key(self) -> str:
        if self.option.rsplit(".", 1)[-1] in {"api_key", "openai_api_key"}:
            return "i18n_llm.model_credential_conflict"
        if self.option == "streaming":
            return "i18n_llm.model_streaming_required"
        return "i18n_llm.model_option_conflict"


class LLMConfig(BaseModel):
    """Base configuration class for large language models"""
    model_id: Optional[int] = None
    model_type: str  # Model type: openai/tongyi/vllm etc.
    model_name: str  # Specific model name
    api_key: Optional[str] = None
    api_base_url: Optional[str] = None
    additional_params: Dict[str, Any] = {}

    class Config:
        frozen = True

    def __hash__(self):
        if hasattr(self, 'additional_params') and isinstance(self.additional_params, dict):
            hashable_params = frozenset((k, tuple(v) if isinstance(v, (list, dict)) else v)
                                        for k, v in self.additional_params.items())
        else:
            hashable_params = None

        return hash((
            self.model_id,
            self.model_type,
            self.model_name,
            self.api_key,
            self.api_base_url,
            hashable_params
        ))

    @staticmethod
    def fixed_option_fields() -> dict[str, str]:
        return {
            "model": "model_name",
            "model_name": "model_name",
            "base_url": "api_base_url",
            "openai_api_base": "api_base_url",
            "api_key": "api_key",
            "openai_api_key": "api_key",
        }

    def ignores_streaming_option(self) -> bool:
        if self.model_type != "vllm":
            return False
        return any(
            key in params and str(params[key]).strip().lower()
            not in {"true", "1", "yes", "on", "t", "y"}
            for params, _, _, keys in self.option_layers()
            for key in keys
        )

    def option_layers(self):
        # The SDK merges model_kwargs into constructor/request options, and
        # extra_body into the HTTP payload. Objects inside that payload are opaque.
        root = self.additional_params
        kwargs = root.get("model_kwargs")
        yield root, "", self.fixed_option_fields(), ("streaming", "stream")
        if isinstance(kwargs, dict):
            yield kwargs, "model_kwargs.", self.fixed_option_fields(), ("streaming", "stream")
        for parent, prefix in ((root, ""), (kwargs, "model_kwargs.")):
            body = parent.get("extra_body") if isinstance(parent, dict) else None
            if isinstance(body, dict):
                yield body, f"{prefix}extra_body.", {"model": "model_name"}, ("stream",)

    def checked_options(self, *, saving: bool = False) -> dict[str, Any]:
        if saving and self.ignores_streaming_option():
            raise ModelOptionConflict("streaming")

        options = dict(self.additional_params)
        for params, prefix, fields, streaming_keys in self.option_layers():
            cleaned = dict(params) if prefix else options
            for key, field in fields.items():
                if key in cleaned:
                    expected = getattr(self, field)
                    if field == "api_key":
                        expected = expected or "Empty"
                    if cleaned[key] != expected:
                        raise ModelOptionConflict(f"{prefix}{key}")
                    del cleaned[key]
            if self.model_type == "vllm":
                for key in streaming_keys:
                    cleaned.pop(key, None)
            if prefix == "model_kwargs.":
                options["model_kwargs"] = cleaned
            elif prefix == "extra_body.":
                options["extra_body"] = cleaned
            elif prefix == "model_kwargs.extra_body.":
                options["model_kwargs"]["extra_body"] = cleaned
        return options


class BaseLLM(ABC):
    """Abstract base class for large language models"""

    def __init__(self, config: LLMConfig):
        self.config = config
        self._llm = self._init_llm()

    @abstractmethod
    def _init_llm(self) -> BaseChatModel:
        """Initialize specific large language model instance"""
        pass

    @property
    def llm(self) -> BaseChatModel:
        """Return the langchain LLM instance"""
        return self._llm


class OpenAIvLLM(BaseLLM):
    def _init_llm(self) -> VLLMOpenAI:
        options = {
            **self.config.checked_options(),
            "openai_api_key": self.config.api_key or 'Empty',
            "openai_api_base": self.config.api_base_url,
            "model_name": self.config.model_name,
            "streaming": True,
        }
        return VLLMOpenAI(**options)


class OpenAIAzureLLM(BaseLLM):
    def _init_llm(self) -> AzureChatOpenAI:
        api_version = self.config.additional_params.get("api_version")
        deployment_name = self.config.additional_params.get("deployment_name")
        if api_version:
            self.config.additional_params.pop("api_version")
        if deployment_name:
            self.config.additional_params.pop("deployment_name")
        options = {"stream_usage": True, **self.config.additional_params}
        return AzureChatOpenAI(
            azure_endpoint=self.config.api_base_url,
            api_key=self.config.api_key or 'Empty',
            model_name=self.config.model_name,
            api_version=api_version,
            deployment_name=deployment_name,
            streaming=True,
            **options,
        )


class OpenAILLM(BaseLLM):
    def _init_llm(self) -> BaseChatModel:
        options = {
            "stream_usage": True,
            **self.config.checked_options(),
            "model": self.config.model_name,
            "api_key": self.config.api_key or 'Empty',
            "base_url": self.config.api_base_url,
        }
        return BaseChatOpenAI(**options)

    def generate(self, prompt: str) -> str:
        return self.llm.invoke(prompt)


class LLMFactory:
    """Large Language Model Factory Class"""

    _llm_types: Dict[str, Type[BaseLLM]] = {
        "openai": OpenAILLM,
        "tongyi": OpenAILLM,
        "vllm": OpenAIvLLM,
        "azure": OpenAIAzureLLM,
    }

    @classmethod
    @lru_cache(maxsize=32)
    def create_llm(cls, config: LLMConfig) -> BaseLLM:
        llm_class = cls._llm_types.get(config.model_type)
        if not llm_class:
            raise ValueError(f"Unsupported LLM type: {config.model_type}")
        return llm_class(config)

    @classmethod
    def register_llm(cls, model_type: str, llm_class: Type[BaseLLM]):
        """Register new model type"""
        cls._llm_types[model_type] = llm_class


#  todo
""" def get_llm_config(aimodel: AiModelDetail) -> LLMConfig:
    config = LLMConfig(
        model_type="openai",
        model_name=aimodel.name,
        api_key=aimodel.api_key,
        api_base_url=aimodel.endpoint,
        additional_params={"temperature": aimodel.temperature}
    )
    return config """


async def get_default_config(custom_model_id: Optional[int] = None, *, trans=None) -> LLMConfig:
    with Session(engine) as session:
        db_model: AiModelDetail | None = None
        if custom_model_id:
            db_model = session.get(AiModelDetail, custom_model_id)
            if db_model is None:
                raise SingleMessageError((trans or I18n()())('i18n_llm.model_unavailable'))
        else:
            db_model = session.exec(
                select(AiModelDetail).where(AiModelDetail.default_model == True)
            ).first()
        if not db_model:
            raise Exception("The system default model has not been set")

        additional_params = {}
        if db_model.config:
            try:
                config_raw = json.loads(db_model.config)
                additional_params = {item["key"]: prepare_model_arg(item.get('val')) for item in config_raw if
                                     "key" in item and "val" in item}
            except Exception:
                pass
        if not db_model.api_domain.startswith("http"):
            db_model.api_domain = await sqlbot_decrypt(db_model.api_domain)
            if db_model.api_key:
                db_model.api_key = await sqlbot_decrypt(db_model.api_key)

        # 构造 LLMConfig
        config = LLMConfig(
            model_id=db_model.id,
            model_type="openai" if db_model.protocol == 1 else "vllm",
            model_name=db_model.base_model,
            api_key=db_model.api_key,
            api_base_url=db_model.api_domain,
            additional_params=additional_params,
        )
        try:
            config.checked_options()
        except ModelOptionConflict as error:
            raise SingleMessageError(
                (trans or I18n()())(error.message_key, option=error.option)
            ) from None
        return config
