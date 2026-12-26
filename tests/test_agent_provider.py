from app import agent


def test_configures_openai_compatible_provider_and_disables_openai_tracing(monkeypatch):
    calls = []
    client = object()
    configured_model = object()
    monkeypatch.setattr(agent, "_compatible_client", lambda api_key, base_url: client)
    def make_model(model, openai_client):
        calls.append(("model", model, openai_client))
        return configured_model
    monkeypatch.setattr(agent, "OpenAIChatCompletionsModel", make_model)
    monkeypatch.setattr(agent, "set_tracing_disabled", lambda disabled: calls.append(("tracing", disabled)))

    result = agent._configure_model_provider("groq-test-key", "https://api.groq.com/openai/v1/", "openai/gpt-oss-120b")

    assert calls == [("tracing", True), ("model", "openai/gpt-oss-120b", client)]
    assert result is configured_model


def test_configures_standard_openai_provider(monkeypatch):
    calls = []
    monkeypatch.setattr(agent, "set_default_openai_key", lambda api_key: calls.append(("key", api_key)))
    monkeypatch.setattr(agent, "set_default_openai_api", lambda api: calls.append(("api", api)))
    monkeypatch.setattr(agent, "set_tracing_disabled", lambda disabled: calls.append(("tracing", disabled)))

    result = agent._configure_model_provider("openai-test-key", None, "gpt-4.1-mini")

    assert calls == [("key", "openai-test-key"), ("api", "responses"), ("tracing", False)]
    assert result == "gpt-4.1-mini"
