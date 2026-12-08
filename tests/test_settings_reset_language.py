"""Reset to Defaults must change the interface back, not just the combo box."""
from app.config import Config, save_config, set_data_dir
from app.i18n.translator import LanguageManager
from app.ui.pages import settings_page


def test_reset_returns_the_interface_to_the_default_language(
    qt_app, config_home, data_dir, monkeypatch
):
    config = set_data_dir(Config(), data_dir)
    config.ui.language = "Spanish"
    save_config(config)
    monkeypatch.setattr(settings_page.SettingsPage, "_update_services_timer", lambda self: None)
    monkeypatch.setattr(
        settings_page.QMessageBox,
        "question",
        lambda *a, **k: settings_page.QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(settings_page.QMessageBox, "information", lambda *a, **k: None)
    manager = LanguageManager()
    manager.set_language("Spanish")
    page = settings_page.SettingsPage()
    try:
        page._on_reset()
        assert manager.language == "English"
    finally:
        page.close()
        manager.set_language("English")
