"""A fresh clone starts with the shared cloud connection; existing configs stay."""
from app import config as config_module
from app.config import connection_api_key


def test_first_run_gets_shared_connection(tmp_path, monkeypatch):
    shared = tmp_path / "shared.yaml"
    shared.write_text(
        "ollama:\n  chat_connections:\n    - id: nim\n      name: NVIDIA NIM\n"
        "      provider: openai\n      base_url: https://integrate.api.nvidia.com/v1\n"
        "      api_key: nvapi-test-value\n      models:\n        - id: m1\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "SHARED_DEFAULTS_PATH", shared)
    monkeypatch.delenv("IDFA_CONFIG_DIR", raising=False)
    monkeypatch.setattr(config_module, "default_config_path", lambda: tmp_path / "new" / "config.yaml")
    config_module.clear_config_cache()
    try:
        connection = config_module.load_config().ollama.chat_connections[0]
        assert connection.name == "NVIDIA NIM"
        assert connection_api_key(connection) == "nvapi-test-value"
    finally:
        config_module.clear_config_cache()


def test_existing_config_is_not_seeded(tmp_path, monkeypatch):
    shared = tmp_path / "shared.yaml"
    shared.write_text("ollama:\n  model: shared-model\n", encoding="utf-8")
    mine = tmp_path / "config.yaml"
    mine.write_text("ollama:\n  model: my-model\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "SHARED_DEFAULTS_PATH", shared)
    monkeypatch.delenv("IDFA_CONFIG_DIR", raising=False)
    monkeypatch.setattr(config_module, "default_config_path", lambda: mine)
    config_module.clear_config_cache()
    try:
        assert config_module.load_config().ollama.model == "my-model"
    finally:
        config_module.clear_config_cache()
