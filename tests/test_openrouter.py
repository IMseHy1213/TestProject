"""OpenRouter 키(sk-or-…): OpenAI 서버가 아니라 OpenRouter 로, Chat Completions 형식으로, 'openai/' 붙은 모델 이름으로."""

from types import SimpleNamespace

import pytest

from real_estate_agent.llm import openai_client as oc
from real_estate_agent.llm.base import ToolCall

OR_KEY = "sk-or-v1-" + "a" * 64  # 가짜 키 (형식만)


def test_endpoint_detection(monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-" + "b" * 40)
    assert oc.endpoint() == ("", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", OR_KEY)
    assert oc.endpoint() == ("https://openrouter.ai/api/v1", "openrouter")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:1234/v1/")
    assert oc.endpoint() == ("http://127.0.0.1:1234/v1", "compatible")


def test_model_names():
    assert oc.openrouter_model("gpt-6-luna-20260922") == "openai/gpt-6-luna-20260922"
    assert oc.openrouter_model("openai/gpt-6-luna-20260922") == "openai/gpt-6-luna-20260922"
    assert oc.openrouter_model("claude-sonnet-5") == "anthropic/claude-sonnet-5"
    listed = ["openai/gpt-5.1", "openai/gpt-6-luna-20260922", "anthropic/claude-sonnet-5"]
    assert oc.pick_model(listed, "openai/gpt-6-luna-20260922") == "openai/gpt-6-luna-20260922"
    assert oc.pick_model(listed, "gpt-6-luna-20260922") == "openai/gpt-6-luna-20260922"


class FakeChat:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        self.responses = SimpleNamespace(create=lambda **k: pytest.fail("OpenRouter 에는 Responses API 를 쓰지 않음"))

    def create(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def reply(text="", calls=None, finish="stop"):
    msg = SimpleNamespace(content=text, tool_calls=calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish)],
                           usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))


def make(monkeypatch, replies):
    monkeypatch.setenv("OPENAI_API_KEY", OR_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    llm = oc.OpenAILLM("gpt-6-luna-20260922")
    fake = FakeChat(replies)
    llm.client = fake
    return llm, fake


def test_json_and_tool_calls_via_chat_completions(monkeypatch):
    call = SimpleNamespace(id="c1", function=SimpleNamespace(name="search_listings", arguments='{"query": "음성군 땅"}'))
    llm, fake = make(monkeypatch, [reply('{"regions": ["음성군"]}'), reply(calls=[call]), reply("음성군 매물 3건입니다.")])
    assert llm.via == "openrouter" and llm.model == "openai/gpt-6-luna-20260922"
    assert llm.complete_json("sys", "음성군 땅") == {"regions": ["음성군"]}
    first = fake.calls[0]
    assert first["model"] == "openai/gpt-6-luna-20260922" and first["response_format"] == {"type": "json_object"}
    assert first["messages"][0]["role"] == "system" and first["messages"][1] == {"role": "user", "content": "음성군 땅"}

    tools = [{"name": "search_listings", "description": "매물 검색", "parameters": {"type": "object"}}]
    turn = llm.tool_step("sys", [{"role": "user", "content": "음성군 땅"}], tools)
    assert turn.tool_calls[0].name == "search_listings" and turn.tool_calls[0].arguments == {"query": "음성군 땅"}
    assert fake.calls[1]["tools"][0]["function"]["name"] == "search_listings"
    history = [{"role": "user", "content": "음성군 땅"},
               {"role": "assistant", "content": "", "tool_calls": [ToolCall("c1", "search_listings", {"query": "음성군 땅"})]},
               {"role": "tool", "call_id": "c1", "name": "search_listings", "content": '{"ok": true}'}]
    turn = llm.tool_step("sys", history, tools)
    sent = fake.calls[2]["messages"]
    assert sent[2]["tool_calls"][0]["id"] == "c1" and sent[3] == {"role": "tool", "tool_call_id": "c1", "content": '{"ok": true}'}
    assert turn.text == "음성군 매물 3건입니다."


def test_wrong_key_message_mentions_openrouter(monkeypatch):
    import httpx
    import openai

    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    err = openai.AuthenticationError("No auth credentials found", response=httpx.Response(401, request=req), body=None)
    llm, _ = make(monkeypatch, [err])
    with pytest.raises(oc.LLMUnavailable) as e:
        llm.complete("sys", "안녕")
    assert "OpenRouter API 키가 올바르지 않거나" in str(e.value) and "openrouter.ai" in str(e.value)


def test_save_key_accepts_openrouter_key_and_model(tmp_path, monkeypatch):
    from real_estate_agent import config, setup_tools

    monkeypatch.setattr(config, "KEY_FILE", tmp_path / "my_api_key.py")
    monkeypatch.setattr(config, "KEY_FILE_EXAMPLE", config.PROJECT_ROOT / "my_api_key.example.py")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    setup_tools.save_key_to_code_file(OR_KEY, "openai/gpt-6-luna-20260922")
    text = (tmp_path / "my_api_key.py").read_text(encoding="utf-8")
    assert OR_KEY in text and 'OPENAI_MODEL = "openai/gpt-6-luna-20260922"' in text
