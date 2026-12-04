"""유입 현황 · 관리자 대시보드(왼쪽 메뉴·요약 카드) · 한 건씩 보기 설명이 손님 반응을 배워 씀."""

import re
import shutil
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pytest

from real_estate_agent import traffic
from real_estate_agent.config import Settings
from real_estate_agent.web.app import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data"
PHONE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Mobile Safari"
PC_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130"


def test_sources_and_privacy():
    assert traffic.source_of("https://m.blog.naver.com/limsook520/1", "", "x") == "네이버 블로그"
    assert traffic.source_of("https://search.naver.com/search?q=음성 땅", "", "x") == "네이버 검색"
    assert traffic.source_of("", "qr", "x") == "QR 코드" and traffic.source_of("", "", "x") == "직접"
    assert traffic.source_of("http://192.168.0.5:8000/listings", "", "192.168.0.5:8000") == "사이트 안 이동"
    con = sqlite3.connect(":memory:")
    now = datetime(2026, 12, 4, 10, 30)
    for vid, ua, ref in [("a", PHONE_UA, "https://blog.naver.com/limsook520"), ("a", PHONE_UA, ""), ("b", PC_UA, "")]:
        traffic.record(con, "phone_listing", "E-3001", ref, "", "h", vid, "secret", ua, now=now)
    assert not traffic.record(con, "index", "", "", "", "h", "c", "secret", "Googlebot/2.1", now=now)  # 로봇 제외
    cols = [r[1] for r in con.execute("PRAGMA table_info(visits)")]
    assert not any("ip" in c for c in cols)  # IP 를 저장하지 않음
    assert con.execute("SELECT visitor FROM visits").fetchone()[0] != "a"  # 방문자 코드는 되돌릴 수 없게
    rep = traffic.report(con, 7, today=date(2026, 12, 4))
    assert rep["views"] == 3 and rep["visitors"] == 2 and rep["devices"] == {"휴대폰": 2, "PC": 1}
    assert rep["listings"][0]["no"] == "E-3001" and rep["listings"][0]["views"] == 3
    assert {s["name"] for s in rep["sources"]} == {"네이버 블로그", "직접"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("REA_ADMIN_PASSWORD", "office-pass-1")
    shutil.copytree(SAMPLE, tmp_path / "매물")
    a = create_app(Settings(data_dir=tmp_path / "매물", db_path=tmp_path / "w.db", log_dir=tmp_path / "l", llm_providers=["rule"]))
    a.config["TESTING"] = True
    return a


def test_customer_pages_are_counted_admin_is_not(app):
    guest = app.test_client()
    guest.get("/?src=qr", headers={"User-Agent": PHONE_UA})
    guest.get("/m/E-3001", headers={"User-Agent": PHONE_UA, "Referer": "https://blog.naver.com/limsook520"})
    guest.get("/listings", headers={"User-Agent": PC_UA})
    guest.get("/static/style.css", headers={"User-Agent": PC_UA})  # 파일은 안 셈
    admin = app.test_client()
    tok = lambda: re.search(r'name="csrf" value="([^"]+)"', admin.get("/admin").get_data(as_text=True)).group(1)
    admin.post("/admin/login", data={"password": "office-pass-1", "csrf": tok()})
    admin.get("/", headers={"User-Agent": PC_UA})  # 관리자는 안 셈
    html = admin.get("/admin/traffic?days=7").get_data(as_text=True)
    assert "유입 현황" in html and "QR 코드" in html and "네이버 블로그" in html
    assert re.search(r"<span>조회</span><strong>3<small>", html)
    assert "<code>E-3001</code>" in html  # 많이 본 매물
    dash = admin.get("/admin").get_data(as_text=True)
    assert 'class="admin-nav"' in dash and "📈 유입 현황" in dash and "<h1>대시보드</h1>" in dash
    assert "전체 매물" in dash and "사진 없는 매물" in dash and "오늘 AI 사용" in dash
    assert app.test_client().get("/admin/traffic").status_code == 200  # 로그인 화면 (내용 없음)
    assert "유입 경로" not in app.test_client().get("/admin/traffic").get_data(as_text=True)


def test_explanation_uses_what_it_learned(app, monkeypatch):
    """한 건씩 보기: 손님이 '너무 비싸요' 하면 다음 설명에 그 반응을 넣어 AI 가 씀."""
    agent = app.config["AGENT"]
    sent = []

    class FakeLLM:
        available = True
        last_used = "openai"

        def complete(self, system, user, max_tokens=600, optional=False):
            sent.append(user)
            return "AI 설명"

        def __getattr__(self, name):
            return getattr(real, name)

    real = agent.llm
    c = app.test_client()
    tok = lambda p="/": re.search(r'name="csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)
    c.post("/search", data={"q": "음성군 2억원대 땅", "csrf": tok()})
    agent.llm = FakeLLM()
    first = c.get("/api/explain").get_json()
    assert first["text"] == "AI 설명" and first["learned"] == 0 and "학습한_내용" not in sent[-1]
    c.post("/action", data={"act": "next", "text": "너무 비싸요", "csrf": tok("/result")})
    second = c.get("/api/explain").get_json()
    assert second["learned"] == 1 and "학습한_내용" in sent[-1] and "너무 비싸요" in sent[-1]
    assert "010-" not in sent[-1]  # 개인정보 없음
    agent.llm = real
