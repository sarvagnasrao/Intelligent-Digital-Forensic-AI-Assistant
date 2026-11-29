from types import SimpleNamespace as NS

import pytest

from app.ui.pages import ai_analysis_page as page


def test_connection_selector_filters_and_keeps_connection_identity(monkeypatch):
    connections = [
        NS(id="a", name="First", provider="openai", enabled=True, models=[NS(id="same", enabled=True), NS(id="off", enabled=False)]),
        NS(id="b", name="Second", provider="ollai", enabled=True, models=[NS(id="bad", enabled=True)]),
        NS(id="c", name="Third", provider="ollama", enabled=True, models=[NS(id="same", enabled=True)]),
        NS(id="d", name="Disabled", provider="openai", enabled=False, models=[NS(id="hidden", enabled=True)]),
    ]
    monkeypatch.setattr(page, "get_config", lambda: NS(ollama=NS(chat_connections=connections), embeddings=NS(provider="ollama")))
    monkeypatch.setattr(page, "connection_api_key", lambda connection: "secret")

    class Combo:
        def __init__(self): self.items = []; self.index = 0
        def blockSignals(self, value): pass
        def clear(self): self.items.clear()
        def addItem(self, text, data): self.items.append((text, data))
        def count(self): return len(self.items)
        def itemData(self, i): return self.items[i][1]
        def setCurrentIndex(self, i): self.index = i
        def currentData(self): return self.itemData(self.index)
        def setToolTip(self, text): pass

    combo = Combo()
    widget = NS(model_combo=combo, case_privacy_btn=NS(setVisible=lambda v: None),
                cloud_consent_action=NS(isChecked=lambda: False),
                _model_shutting_down=False, _model_selection=None,
                _update_write_controls=lambda: None, _apply_clean_ui=lambda: None,
                nav=None)
    widget._remember_model_selection = lambda: setattr(widget, "_model_selection", combo.currentData())
    page.AIAnalysisPage._refresh_models(widget)
    assert combo.items == [("First — same", ("a", "same")), ("Third — same", ("c", "same"))]


def test_cloud_consent_and_explicit_endpoint_without_network(monkeypatch):
    config = NS(ollama=NS(provider="ollama", model="default", cloud_model="default", host="http://localhost:11434",
                          max_tokens=100, context_window_tokens=1024, timeout_seconds=10, temperature=0),
                search=NS(max_context_chunks=1, max_context_chars=1000), worker=NS(url="http://worker", timeout_seconds=10))
    monkeypatch.setattr(page, "get_config", lambda: config)
    sent = []
    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, json):
            sent.append(json)
            return NS(status_code=200, json=lambda: {"success": True, "answer": "ok"})
    monkeypatch.setattr(page.httpx, "Client", Client)
    worker = page.AskWorker(1, "hello", 1, conversation=True, provider="openai", model="m")
    results = []
    worker.finished.connect(results.append)
    worker.run()
    assert not sent and "consent" in results[-1]["error"]
    worker.cloud_consent = True
    worker.run()
    # The worker resolves cloud endpoint/key from trusted config; secrets are
    # never present in the request payload.
    assert sent[-1]["provider"] == "openai"
    assert "api_key" not in sent[-1] and "api_base_url" not in sent[-1]
    local = page.AskWorker(1, "hello", 2, conversation=True, provider="ollama", model="m",
                           api_base_url="http://other:11434", api_key="private")
    local.finished.connect(results.append)
    local.run()
    assert len(sent) == 1 and "cannot yet route" in results[-1]["error"]


def test_saved_case_chat_does_not_fall_back_to_legacy_worker(monkeypatch):
    calls = []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def post(self, url, json):
            calls.append((url, json))
            return NS(status_code=404)

    monkeypatch.setattr(page.httpx, "Client", Client)
    worker = page.AskWorker(1, "synthetic", 1, provider="openai",
                            model="nim/synthetic-chat", connection_id="nimo")
    with pytest.raises(RuntimeError, match="Restart the updated IDFA worker"):
        worker._generate([], mode="conversation")
    assert len(calls) == 1
    url, payload = calls[0]
    assert url.endswith("/generate/case-chat")
    assert (payload["case_chat_connection_id"], payload["model"]) == ("nimo", "nim/synthetic-chat")
    assert "api_key" not in payload and "api_base_url" not in payload
