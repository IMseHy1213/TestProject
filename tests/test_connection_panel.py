"""관리자 '연결 상태' 칸: AI 연결 상태 + 네트워크·서버 상태 + [지금 연결 확인]."""

import re
import shutil
import time
from pathlib import Path

from real_estate_agent import netcheck
from real_estate_agent.config import Settings
from real_estate_agent.llm.base import LLMClient, LLMUnavailable
from real_estate_agent.llm.router import LLMRouter
from real_estate_agent.web.app import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "토지"


class FakeGPT(LLMClient):
    name, model, via, base_url = "openai", "openai/gpt-6-luna-20260922", "openrouter", "https://openrouter.ai/api/v1"

    def __init__(self, fail=None):
        self.fail = fail

    def complete(self, system, user, max_tokens=2000):
        if self.fail:
            raise self.fail
        return "확인"

    def complete_json(self, system, user, max_tokens=2000):
        return {}


def router_with(client):
    r = LLMRouter(["rule"])
    r.clients = [client]
    r.unavailable = {"anthropic": "ANTHROPIC_API_KEY 가 없습니다"}
    return r


def test_health_states():
    r = router_with(FakeGPT())
    rows = {x["name"]: x for x in r.health()}
    assert rows["GPT"]["state"] == "ready" and rows["GPT"]["via"] == "OpenRouter" and rows["Claude"]["state"] == "none"
    r.complete("s", "u")
    g = r.health()[0]
    assert g["state"] == "ok" and g["uses"] == 1 and g["last_ok"]
    r.clients[0].fail = LLMUnavailable("OpenRouter 응답 시간 초과", retry_after=20, kind="timeout")
    try:
        r.complete("s", "u")
    except LLMUnavailable:
        pass
    g = r.health()[0]
    assert g["state"] == "cooling" and 0 < g["wait"] <= 21 and "시간 초과" in g["error"]
    r2 = router_with(FakeGPT(LLMUnavailable("OpenRouter API 키가 올바르지 않거나 만료되었습니다", permanent=True)))
    try:
        r2.complete("s", "u")
    except LLMUnavailable:
        pass
    off = {x["name"]: x for x in r2.health()}["GPT"]
    assert off["state"] == "off" and "키가 올바르지 않거나" in off["error"]


def test_ai_hosts_follow_endpoint():
    assert netcheck.ai_hosts(router_with(FakeGPT())) == [("GPT (OpenRouter)", "openrouter.ai")]
    assert netcheck.ai_hosts(LLMRouter(["rule"])) == [("인터넷", "openrouter.ai")]


def test_admin_panel_and_check_button(tmp_path, monkeypatch):
    monkeypatch.setenv("REA_ADMIN_PASSWORD", "office-pass-1")
    shutil.copytree(SAMPLE, tmp_path / "토지")
    app = create_app(Settings(data_dir=tmp_path / "토지", db_path=tmp_path / "w.db", log_dir=tmp_path / "l",
                              llm_providers=["rule"]))
    agent = app.config["AGENT"]
    agent.llm = router_with(FakeGPT())
    monkeypatch.setattr(type(agent), "maybe_reconnect_llm", lambda self: None)
    c = app.test_client()
    tok = lambda: re.search(r'name="csrf" value="([^"]+)"', c.get("/admin").get_data(as_text=True)).group(1)
    c.post("/admin/login", data={"password": "office-pass-1", "csrf": tok()})
    html = c.get("/admin").get_data(as_text=True)
    assert "🔌 연결 상태" in html and "openai/gpt-6-luna-20260922" in html and "OpenRouter" in html
    assert "설정됨 (아직 물어본 적 없음)" in html and "키 없음 (선택)" in html
    assert "웹 서버" in html and "매물 저장소" in html and "지금 연결 확인" in html
    # 연결 상태 칸은 AI 연결과 같은 순서(o6): 휴대폰에서 AI 연결 바로 아래
    assert 'class="panel o6 conn-panel"' in html

    monkeypatch.setattr(netcheck, "tcp_check", lambda host, port=443, timeout=4.0: {"host": host, "ok": True, "ms": 42})
    assert c.post("/admin/connection-check", data={"csrf": tok()}).status_code == 302
    html = c.get("/admin").get_data(as_text=True)
    assert "방금 확인한 결과" in html and "openrouter.ai" in html and "연결됨 (42ms)" in html
    assert "GPT(openai/gpt-6-luna-20260922) 연결 성공: 확인" in html
    assert "— 연결됨" in html and "설정됨 (아직 물어본 적 없음)" not in html  # 확인 결과가 위쪽 AI 상태에도 반영
    assert "방금 확인한 결과" not in c.get("/admin").get_data(as_text=True)  # 결과는 한 번만
    anon = app.test_client()
    assert anon.post("/admin/connection-check", data={"csrf": "x"}).status_code in {400, 403}


def test_tcp_check_reports_unreachable():
    r = netcheck.tcp_check("no-such-host.invalid", timeout=1.0)
    assert r["ok"] is False and "주소를 찾지 못함" in r["error"]
