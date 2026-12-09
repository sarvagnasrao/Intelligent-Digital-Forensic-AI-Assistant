"""Settings > General chooses how much of the Ask AI input is shown."""
from app.config import Config
from app.ui.pages import ai_analysis_page
from app.ui.pages.ai_analysis_page import AIAnalysisPage


def test_minimal_hides_options_and_keeps_consent(qt_app, monkeypatch):
    config = Config()
    monkeypatch.setattr(ai_analysis_page, "get_config", lambda: config)
    monkeypatch.setattr(AIAnalysisPage, "_refresh_models", lambda self: None)
    page = AIAnalysisPage()
    page.cloud_consent_check.show()
    page.show()
    optional = (page.model_combo, page.mode_combo, page.graph_expansion_check,
                page.clear_context_btn)

    config.ui.ask_ai_composer = "minimal"
    page.apply_composer_style()
    assert not any(w.isVisible() for w in optional)
    assert page.input_edit.isVisible() and page.send_btn.isVisible()
    assert page.cloud_consent_check.isVisible()

    config.ui.ask_ai_composer = "detailed"
    page.apply_composer_style()
    assert all(w.isVisible() for w in optional)
    page.close()
