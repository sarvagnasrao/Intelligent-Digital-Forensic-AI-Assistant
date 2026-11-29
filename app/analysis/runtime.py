"""Decide whether the configured desktop tasks need a local model server."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.config import Config


def needs_ollama(config: Config) -> bool:
    """Cloud evidence analysis does not depend on chat or embeddings."""
    selection = config.ollama.case_chat_connection_id
    if selection is None:
        local_chat = config.ollama.provider != "openai" or any(
            item.provider == "ollama" and item.enabled and any(model.enabled for model in item.models)
            for item in config.ollama.chat_connections or []
        )
    else:
        local_chat = any(
            item.id == selection and item.provider == "ollama" and item.enabled
            and any(model.id == config.ollama.case_chat_model and model.enabled for model in item.models)
            for item in config.ollama.chat_connections or []
        )
    local_background = (
        config.analysis.enabled and config.analysis.llm_enabled and not config.analysis.cloud_enabled
        and config.ollama.provider != "openai"
    )
    return local_chat or local_background or config.embeddings.provider == "ollama"
