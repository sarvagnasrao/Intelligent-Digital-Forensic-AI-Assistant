"""Focused regressions for case model visibility and background provider safety."""
import asyncio
from types import SimpleNamespace

from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel

from app.analysis.llm import AnalysisLLM
from app.config import Config
from app.ui.pages.ai_analysis_page import AIAnalysisPage


def test_missing_cloud_key_does_not_fall_back_to_local(monkeypatch):
    config = Config()
    config.ollama.provider = "openai"
    config.ollama.cloud_api_key = ""
    monkeypatch.setattr("app.config.cloud_api_key", lambda _config: "")
    result = asyncio.run(AnalysisLLM(config)._ask("synthetic text"))
    assert result.provider == "cloud"
    assert "key" in result.error.lower()
    assert AnalysisLLM(config).describe().startswith("cloud model")


def test_clean_chat_hides_the_settings_only_model_selection(qt_app):
    model = QComboBox()
    hint = QLabel()
    for widget in (model, hint):
        widget.show()
    mode = QComboBox()
    mode.addItem("Search evidence", "analysis")
    graph = QCheckBox()
    graph.setChecked(True)
    page = SimpleNamespace(model_combo=model, model_source_hint=hint, mode_combo=mode,
                           graph_expansion_check=graph)
    AIAnalysisPage._apply_clean_ui(page)
    assert model.isHidden()
    assert hint.isHidden()
    assert mode.isHidden()
    assert not graph.isChecked()
