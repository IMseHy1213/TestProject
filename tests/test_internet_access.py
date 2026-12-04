"""와이파이 밖(인터넷 터널)에서 열 때: 진짜 손님 주소 · 관리자는 사무실에서만 · https 쿠키 · 공개 주소 QR · 하루 AI 상한."""

import re
import shutil
from pathlib import Path

import pytest

from real_estate_agent.config import Settings
from real_estate_agent.llm.base import LLMClient, LLMUnavailable
from real_estate_agent.llm.router import LLMRouter
from real_estate_agent.web.app import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "토지"
TUNNEL = {"REMOTE_ADDR": "127.0.0.1"}  # 터널 프로그램(cloudflared)은 이 PC 안에서 돎
FROM_INTERNET = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "seungsan.example",
                 "CF-Connecting-IP": "203.0.113.7"}


@pytest.fixture
def make(tmp_path, monkeypatch):
    def _make(public_url="", password="office-pass-1"):
        monkeypatch.setenv("REA_ADMIN_PASSWORD", password)
        monkeypatch.setenv("REA_PUBLIC_URL", public_url)
        monkeypatch.delenv("REA_ADMIN_FROM_INTERNET", raising=False)
        data = tmp_path / "토지"
        if not data.exists():
            shutil.copytree(SAMPLE, data)
        app = create_app(Settings(data_dir=data, db_path=tmp_path / "w.db", log_dir=tmp_path / "l", llm_providers=["rule"]))
        app.config["TESTING"] = True
        app.config["BIND_HOST"], app.config["BIND_PORT"] = "0.0.0.0", 8000
        return app
    return _make


def test_office_name_everywhere(make):
    c = make().test_client()
    html = c.get("/").get_data(as_text=True)
    assert "<title>승산공인중개사무소</title>" in html and "승산공인중개사무소<small>" in html
    assert "토지·공장 매물 추천" not in html
    assert "<title>추천 결과 · 승산공인중개사무소</title>" in c.post(
        "/search", data={"q": "음성군 땅", "csrf": re.search(r'name="csrf" value="([^"]+)"', html).group(1)},
        follow_redirects=True).get_data(as_text=True)
    assert c.get("/manifest.webmanifest").get_json()["name"] == "승산공인중개사무소"


def test_admin_blocked_from_internet_but_open_in_office(make):
    app = make()
    c = app.test_client()
    r = c.get("/admin", headers=FROM_INTERNET, environ_base=TUNNEL)
    assert r.status_code == 403 and "사무실 와이파이" in r.get_data(as_text=True)
    assert 'href="/admin"' not in c.get("/", headers=FROM_INTERNET, environ_base=TUNNEL).get_data(as_text=True)
    assert c.get("/admin", environ_base={"REMOTE_ADDR": "192.168.0.20"}).status_code == 200  # 사무실 와이파이
    assert c.get("/admin", environ_base=TUNNEL).status_code == 200  # 이 PC
    # 와이파이의 다른 기기가 머리글을 꾸며도 '인터넷/다른 사람' 으로 속일 수 없음 (바로 앞 주소가 192.168.x.x)
    assert c.get("/admin", headers=FROM_INTERNET, environ_base={"REMOTE_ADDR": "192.168.0.20"}).status_code == 200


def test_internet_request_is_not_this_pc(make):
    """터널로 온 손님은 '이 PC' 가 아님: /metrics 와 '처음 관리자 비밀번호 정하기' 가 인터넷에 열리지 않음."""
    app = make()
    c = app.test_client()
    assert c.get("/metrics", headers=FROM_INTERNET, environ_base=TUNNEL).status_code == 403
    assert c.get("/metrics", environ_base=TUNNEL).status_code == 200


def test_rate_limit_counts_each_internet_visitor(make):
    from real_estate_agent.web.netaccess import TunnelFix

    seen = {}

    def inner(environ, start_response):
        seen.update(addr=environ["REMOTE_ADDR"], scheme=environ["wsgi.url_scheme"], host=environ["HTTP_HOST"])
        return []

    fix = TunnelFix(inner)
    fix({"REMOTE_ADDR": "127.0.0.1", "HTTP_X_FORWARDED_FOR": "203.0.113.9, 10.0.0.1", "HTTP_X_FORWARDED_PROTO": "https",
         "HTTP_X_FORWARDED_HOST": "seungsan.example", "HTTP_HOST": "localhost:8000", "wsgi.url_scheme": "http"}, None)
    assert seen == {"addr": "203.0.113.9", "scheme": "https", "host": "seungsan.example"}
    fix({"REMOTE_ADDR": "192.168.0.5", "HTTP_X_FORWARDED_FOR": "1.2.3.4", "HTTP_HOST": "x", "wsgi.url_scheme": "http"}, None)
    assert seen["addr"] == "192.168.0.5"  # 와이파이 기기의 꾸민 머리글은 무시


def test_https_cookie_through_tunnel(make):
    c = make().test_client()
    r = c.get("/", headers=FROM_INTERNET, environ_base=TUNNEL)
    cookies = r.headers.getlist("Set-Cookie")
    assert cookies and all("Secure" in ck for ck in cookies)
    r = make().test_client().get("/", environ_base={"REMOTE_ADDR": "192.168.0.20"})
    assert all("Secure" not in ck for ck in r.headers.getlist("Set-Cookie"))  # 와이파이(http)는 그대로


def test_qr_uses_public_address(make):
    app = make(public_url="https://seungsan.example")
    html = app.test_client().get("/").get_data(as_text=True)
    assert 'data-share-url="https://seungsan.example/?src=share"' in html
    # 공개 주소를 안 적어도 터널로 들어오면 그 주소
    html = make().test_client().get("/", headers=FROM_INTERNET, environ_base=TUNNEL).get_data(as_text=True)
    assert 'data-share-url="https://seungsan.example/?src=share"' in html


class Fake(LLMClient):
    name, model = "openai", "m"

    def complete(self, system, user, max_tokens=2000):
        return "확인"

    def complete_json(self, system, user, max_tokens=2000):
        return {}


def test_daily_ai_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("REA_AI_DAILY_LIMIT", "2")
    r = LLMRouter(["rule"])
    r.clients = [Fake()]
    r.usage_file = tmp_path / "ai_usage.json"
    r.complete("s", "u")
    r.complete("s", "u")
    with pytest.raises(LLMUnavailable) as e:
        r.complete("s", "u")
    assert "오늘 AI 사용 상한(2회)" in str(e.value) and r.last_used == "rule"
    again = LLMRouter(["rule"])  # 껐다 켜도 오늘 사용량은 이어서 셈
    again.usage_file = r.usage_file
    assert again.today_count() == 2
    monkeypatch.setenv("REA_AI_DAILY_LIMIT", "0")  # 0 = 제한 없음
    free = LLMRouter(["rule"])
    free.clients, free.usage_file = [Fake()], r.usage_file
    assert free.complete("s", "u") == "확인"


def test_inquiry_form_placement(make):
    c = make().test_client()
    tok = lambda p="/": re.search(r'name="csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)
    html = c.post("/search", data={"q": "음성군 2억원대 땅", "csrf": tok()}, follow_redirects=True).get_data(as_text=True)
    assert "1순위" in html and '<div class="inquiry-pop">' in html and html.count('id="inquiry"') == 1  # 매물이 있으면 접어 둠
    html = c.post("/search", data={"q": "여주에 창고 지을 땅 50000평 이상", "csrf": tok()},
                  follow_redirects=True).get_data(as_text=True)
    card = html[html.index('class="card empty"'):html.index("</article>", html.index('class="card empty"'))]
    assert "해당 조건에 맞는 매물이 없습니다." in card and 'id="inquiry"' in card  # 없으면 그 칸 안에
    assert "inquiry-pop" not in html and html.count('id="inquiry"') == 1
    html = c.post("/agent/ask", data={"q": "음성군 땅 있어?", "csrf": tok("/agent")}, follow_redirects=True).get_data(as_text=True)
    assert '<div class="inquiry-pop">' in html and "혹시 마음에 드시는 매물이 없으신가요?" in html  # AI 상담: ▶ 로 펼침
