"""OpenAI 연동 테스트 (실제 API 를 부르지 않고 가짜 클라이언트로 검사)."""

from types import SimpleNamespace

import httpx2 as httpx  # openai SDK 가 쓰는 HTTP 라이브러리
import openai
import pytest

from real_estate_agent.llm.base import LLMUnavailable
from real_estate_agent.llm.openai_client import OpenAILLM, pick_model
from real_estate_agent.setup_tools import update_env_file

REQ = httpx.Request("POST", "https://api.openai.com/v1/responses")


def _err(cls, status, msg):
    return cls(msg, response=httpx.Response(status, request=REQ), body=None)


class FakeResponses:
    def __init__(self, script):
        self.script = list(script)  # 순서대로 돌려줄 응답 또는 예외
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(output_text=item, status="completed")


class FakeClient:
    def __init__(self, script, models=("gpt-4.1", "gpt-5", "gpt-5.1", "gpt-5.1-mini", "gpt-5-2025-08-07")):
        self.responses = FakeResponses(script)
        self.models = SimpleNamespace(list=lambda: [SimpleNamespace(id=m) for m in models])


def test_pick_model():
    models = ["gpt-4.1", "gpt-5", "gpt-5.1", "gpt-5.1-mini", "gpt-5-2025-08-07", "gpt-4o-audio-preview", "o3"]
    assert pick_model(models, "gpt-5.1") == "gpt-5.1"
    assert pick_model(models, "gpt-5.6-luna") == "gpt-5.1"  # 없으면 최신 기본 모델
    assert pick_model(models + ["gpt-5.6-luna-2026-09-01"], "gpt-5.6-luna") == "gpt-5.6-luna-2026-09-01"
    assert pick_model(["o3", "dall-e-3"], "gpt-5") is None
    assert pick_model(models + ["gpt-6-luna-20260922"], "gpt-6-luna-20260922") == "gpt-6-luna-20260922"


def test_default_model_is_gpt6_luna(monkeypatch):
    from real_estate_agent.config import Settings

    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    assert Settings().openai_model == "gpt-6-luna-20260922"


def test_json_request_and_parameters():
    fake = FakeClient(['{"regions": ["음성군"], "budget_max": 29999}'])
    llm = OpenAILLM("gpt-5.1", client=fake)
    assert llm.complete_json("sys", "음성군 2억원대") == {"regions": ["음성군"], "budget_max": 29999}
    call = fake.responses.calls[0]
    assert call["model"] == "gpt-5.1"
    assert call["text"] == {"format": {"type": "json_object"}}
    assert call["reasoning"] == {"effort": "low"}
    assert 2000 < call["max_output_tokens"] <= 4000  # 추론 여유는 두되 분당 토큰 한도를 아끼도록 작게


def test_unknown_model_is_replaced():
    fake = FakeClient([_err(openai.NotFoundError, 404, "model not found"), "안녕하세요"])
    llm = OpenAILLM("gpt-5.6-luna", client=fake)
    assert llm.complete("sys", "hi") == "안녕하세요"
    assert llm.model == "gpt-5.1"
    assert [c["model"] for c in fake.responses.calls] == ["gpt-5.6-luna", "gpt-5.1"]


def test_retry_without_reasoning_for_older_models():
    fake = FakeClient([_err(openai.BadRequestError, 400, "Unsupported parameter: 'reasoning'"), "ok"])
    llm = OpenAILLM("gpt-4.1", client=fake)
    assert llm.complete("sys", "hi") == "ok"
    assert "reasoning" not in fake.responses.calls[1]


def test_errors_become_llm_unavailable():
    llm = OpenAILLM("gpt-5", client=FakeClient([_err(openai.AuthenticationError, 401, "bad key")]))
    with pytest.raises(LLMUnavailable) as e:
        llm.complete("s", "u")
    assert e.value.permanent  # 키 오류는 이번 실행 동안 GPT 비활성화
    llm = OpenAILLM("gpt-5", client=FakeClient([""]))
    with pytest.raises(LLMUnavailable):
        llm.complete("s", "u")


def test_update_env_file_keeps_other_lines(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# 주석\nREA_DATA_DIR=E:\\매물\nOPENAI_API_KEY=\n", encoding="utf-8")
    update_env_file({"OPENAI_API_KEY": "sk-test", "OPENAI_MODEL": "gpt-5"}, env)
    text = env.read_text(encoding="utf-8")
    assert "# 주석" in text and "REA_DATA_DIR=E:\\매물" in text
    assert "OPENAI_API_KEY=sk-test" in text and "OPENAI_MODEL=gpt-5" in text


# ---------------- 일시적 오류 후 자동 복구 ----------------
from real_estate_agent.llm.base import LLMClient  # noqa: E402
from real_estate_agent.llm.router import LLMRouter  # noqa: E402


def test_timeout_is_temporary_not_permanent():
    llm = OpenAILLM("gpt-5", client=FakeClient([openai.APITimeoutError(request=REQ)]))
    with pytest.raises(LLMUnavailable) as e:
        llm.complete("s", "u")
    assert not e.value.permanent and e.value.retry_after  # 시간 초과는 잠깐만 쉼
    llm = OpenAILLM("gpt-5", client=FakeClient([openai.APIConnectionError(request=REQ)]))
    with pytest.raises(LLMUnavailable) as e:
        llm.complete("s", "u")
    assert not e.value.permanent and e.value.retry_after == 60


class Flaky(LLMClient):
    name = "openai"
    model = "gpt-test"

    def __init__(self, script):
        self.script = list(script)

    def complete(self, system, user, max_tokens=2000):
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_router_recovers_after_cooldown(monkeypatch):
    import real_estate_agent.llm.router as router_mod

    now = [1000.0]
    monkeypatch.setattr(router_mod.time, "time", lambda: now[0])
    r = LLMRouter(["rule"])
    r.clients = [Flaky([LLMUnavailable("timeout", retry_after=20), "다시 연결됨"])]
    assert r.mode() == "ai"
    with pytest.raises(LLMUnavailable):
        r.complete("s", "u")
    assert r.available and r.mode() == "cooling" and r.seconds_until_retry() == 21  # 꺼지지 않고 잠깐 쉼
    with pytest.raises(LLMUnavailable):
        r.complete("s", "u")  # 쉬는 동안은 기다리지 않고 바로 규칙 기반으로
    now[0] += 21
    assert r.mode() == "ai" and r.complete("s", "u") == "다시 연결됨"  # 자동 복구


def test_router_permanent_error_disables():
    r = LLMRouter(["rule"])
    r.clients = [Flaky([LLMUnavailable("bad key", permanent=True)])]
    with pytest.raises(LLMUnavailable):
        r.complete("s", "u")
    assert not r.available and r.mode() == "off" and "openai" in r.unavailable


def test_rate_limit_uses_retry_after_header_and_reason():
    from real_estate_agent.llm.router import LLMRouter

    resp = httpx.Response(429, request=REQ, headers={"retry-after": "7"})
    err = openai.RateLimitError("Rate limit reached for requests", response=resp, body=None)
    r = LLMRouter(["rule"])
    r.clients = [OpenAILLM("gpt-5.1", client=FakeClient([err]))]
    with pytest.raises(LLMUnavailable):
        r.complete("s", "u")
    assert r.mode() == "cooling" and r.seconds_until_retry() <= 8
    assert "분당" in r.cooling_reason()


def test_insufficient_quota_is_reported_as_credit():
    err = openai.RateLimitError("You exceeded your current quota", response=httpx.Response(429, request=REQ),
                                body={"code": "insufficient_quota"})
    llm = OpenAILLM("gpt-5.1", client=FakeClient([err]))
    with pytest.raises(LLMUnavailable) as e:
        llm.complete("s", "u")
    assert e.value.kind == "quota" and e.value.retry_after >= 300 and "크레딧" in str(e.value)


def test_truncated_answer_is_retried_with_bigger_limit():
    class Resp(FakeResponses):
        def create(self, **kw):
            self.calls.append(dict(kw))
            if len(self.calls) == 1:
                return SimpleNamespace(output_text="", status="incomplete",
                                       incomplete_details=SimpleNamespace(reason="max_output_tokens"))
            return SimpleNamespace(output_text="완성된 답", status="completed")

    fake = FakeClient([])
    fake.responses = Resp([])
    assert OpenAILLM("gpt-5.1", client=fake).complete("s", "u", max_tokens=600) == "완성된 답"
    first, second = fake.responses.calls
    assert second["max_output_tokens"] == first["max_output_tokens"] * 2


def test_optional_calls_have_a_per_minute_budget():
    from real_estate_agent.llm.router import LLMRouter

    class Count(LLMClient):
        name = "count"
        n = 0

        def complete(self, system, user, max_tokens=2000):
            Count.n += 1
            return "ok"

    r = LLMRouter(["rule"])
    r.clients = [Count()]
    r.optional_per_min = 3
    for _ in range(3):
        assert r.complete("s", "u", optional=True) == "ok"
    with pytest.raises(LLMUnavailable):  # 설명·학습 같은 부가 호출은 예산을 넘으면 건너뜀
        r.complete("s", "u", optional=True)
    assert r.complete("s", "u") == "ok"  # 검색 문장 이해는 계속 AI 로
    assert Count.n == 4 and r.mode() == "ai"


class Named(LLMClient):
    def __init__(self, name, fail=None):
        self.name, self.fail, self.n = name, list(fail or []), 0

    def complete(self, system, user, max_tokens=2000):
        self.n += 1
        if self.fail:
            raise self.fail.pop(0)
        return self.name


def _two(monkeypatch, strategy="balance"):
    from real_estate_agent.llm.router import LLMRouter

    monkeypatch.setenv("LLM_STRATEGY", strategy)
    r = LLMRouter(["rule"])
    gpt, claude = Named("openai"), Named("anthropic")
    r.clients = [gpt, claude]
    return r, gpt, claude


def test_balance_uses_gpt_and_claude_evenly(monkeypatch):
    r, gpt, claude = _two(monkeypatch)
    answers = [r.complete("s", "u") for _ in range(10)]
    assert gpt.n == 5 and claude.n == 5  # 골고루
    assert answers[0] != answers[1]  # 번갈아
    assert r.names() == "GPT + Claude" and "골고루" in r.status()


def test_balance_falls_back_when_one_is_rate_limited(monkeypatch):
    r, gpt, claude = _two(monkeypatch)
    gpt.fail = [LLMUnavailable("한도", retry_after=30, kind="rate_limit")]
    assert {r.complete("s", "u") for _ in range(4)} == {"anthropic"}  # GPT 가 쉬는 동안 Claude 가 받음
    assert r.mode() == "ai"  # 한쪽만 쉬면 화면은 계속 'AI 사용 중'


def test_order_strategy_keeps_priority(monkeypatch):
    r, gpt, claude = _two(monkeypatch, "order")
    assert [r.complete("s", "u") for _ in range(3)] == ["openai"] * 3 and claude.n == 0


def test_optional_budget_is_per_provider(monkeypatch):
    r, gpt, claude = _two(monkeypatch)
    r.optional_per_min = 2
    for _ in range(4):
        r.complete("s", "u", optional=True)  # GPT 2번 + Claude 2번
    with pytest.raises(LLMUnavailable):
        r.complete("s", "u", optional=True)
    assert gpt.n == 2 and claude.n == 2
