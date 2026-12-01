"""서버·통신 장애로 매물을 못 찾으면: 이유 + [다시 찾으시겠습니까?] -> 누르면 같은 질문으로 다시 찾음."""

import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from real_estate_agent.agent import RealEstateAgent
from real_estate_agent.config import Settings
from real_estate_agent.failures import failure_message, failure_reason
from real_estate_agent.web.app import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "토지"


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.delenv("REA_ADMIN_PASSWORD", raising=False)
    shutil.copytree(SAMPLE, tmp_path / "토지")
    app = create_app(Settings(data_dir=tmp_path / "토지", db_path=tmp_path / "w.db", log_dir=tmp_path / "l",
                              llm_providers=["rule"]))
    app.config["TESTING"] = False  # 실제 운영처럼 (오류를 테스트로 올리지 않고 화면으로)
    app.config["PROPAGATE_EXCEPTIONS"] = False
    return app


def csrf(c, path="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(path).get_data(as_text=True)).group(1)


def test_reasons_are_plain_korean():
    assert "다른 작업이 쓰고 있어" in failure_reason(sqlite3.OperationalError("database is locked"))
    assert "통신이 잠시 끊겼습니다" in failure_reason(ConnectionResetError())
    assert "시간이 초과" in failure_reason(TimeoutError())
    assert failure_message(RuntimeError("x")).endswith("그래서 매물을 찾지 못했습니다.")
    assert "RuntimeError" not in failure_message(RuntimeError("x"))  # 기술 용어는 손님에게 안 보임


def test_search_failure_shows_reason_and_retry(web, monkeypatch):
    c = web.test_client()
    calls = {"n": 0}
    real = RealEstateAgent.recommend

    def flaky(self, req, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return real(self, req, *a, **k)

    monkeypatch.setattr(RealEstateAgent, "recommend", flaky)
    r = c.post("/search", data={"q": "음성군 2억원대 땅", "csrf": csrf(c)})
    html = r.get_data(as_text=True)
    assert r.status_code == 503 and "매물 저장소를 다른 작업이 쓰고 있어" in html and "다시 찾으시겠습니까?" in html
    assert 'name="q" value="음성군 2억원대 땅"' in html  # 같은 질문으로 다시
    r = c.post("/search", data={"q": "음성군 2억원대 땅", "csrf": csrf(c)}, follow_redirects=True)
    assert "1순위" in r.get_data(as_text=True)  # 다시 찾기 성공


def test_agent_failure_shows_reason_and_retry(web, monkeypatch):
    from real_estate_agent.tool_agent.loop import ToolAgent

    c = web.test_client()
    calls = {"n": 0}
    real = ToolAgent.run

    def flaky(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionResetError("reset")
        return real(self, *a, **k)

    monkeypatch.setattr(ToolAgent, "run", flaky)
    html = c.post("/agent/ask", data={"q": "음성군 땅 있어?", "csrf": csrf(c, "/agent")},
                  follow_redirects=True).get_data(as_text=True)
    assert "서버와의 통신이 잠시 끊겼습니다. 그래서 매물을 찾지 못했습니다." in html
    assert "다시 찾으시겠습니까?" in html and 'name="retry" value="1"' in html
    html = c.post("/agent/ask", data={"q": "음성군 땅 있어?", "retry": "1", "csrf": csrf(c, "/agent")},
                  follow_redirects=True).get_data(as_text=True)
    assert "그래서 매물을 찾지 못했습니다" not in html and "음성군" in html and 'class="mini' in html


def test_agent_stream_error_event_has_reason_and_retry(web, monkeypatch):
    import json

    from real_estate_agent.tool_agent.loop import ToolAgent

    monkeypatch.setattr(ToolAgent, "run", lambda self, *a, **k: (_ for _ in ()).throw(TimeoutError()))
    c = web.test_client()
    body = c.post("/agent/stream", data={"q": "음성군 땅", "csrf": csrf(c, "/agent")},
                  headers={"X-CSRF-Token": csrf(c, "/agent")}).get_data(as_text=True)
    events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
    err = next(e for e in events if e["type"] == "error")
    assert err["retry"] and "시간이 초과" in err["message"] and "Error" not in err["message"]


def test_unexpected_server_error_page(web, monkeypatch):
    c = web.test_client()
    monkeypatch.setattr(RealEstateAgent, "customer_listings", lambda self: (_ for _ in ()).throw(RuntimeError("boom")))
    r = c.get("/")
    html = r.get_data(as_text=True)
    assert r.status_code == 500 and "서버에 일시적인 문제가 생겼습니다" in html and "다시 시도하기" in html
    assert "boom" not in html and "Traceback" not in html
