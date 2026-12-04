"""📱 휴대폰으로 이어 보기: 매물 상세(검색 결과)·관심 매물(AI 상담)·첫 화면의 QR + 휴대폰 매물 페이지."""

import re
import shutil
from pathlib import Path

import pytest

from real_estate_agent.config import Settings
from real_estate_agent.web.app import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "토지"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("REA_ADMIN_PASSWORD", raising=False)
    shutil.copytree(SAMPLE, tmp_path / "토지")
    a = create_app(Settings(data_dir=tmp_path / "토지", db_path=tmp_path / "w.db", log_dir=tmp_path / "l",
                            llm_providers=["rule"]))
    a.config["TESTING"] = True
    a.config["BIND_HOST"], a.config["BIND_PORT"] = "0.0.0.0", 8000  # 보통 켜기 (PC + 휴대폰)
    import real_estate_agent.mobile as mobile

    monkeypatch.setattr(mobile, "lan_addresses", lambda: ["192.168.0.12"])
    return a


def csrf(c, path="/"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(path).get_data(as_text=True)).group(1)


def test_home_has_qr_to_home(app):
    html = app.test_client().get("/").get_data(as_text=True)
    assert "이동 중에도 스마트폰으로 간편하게 매물 보기" in html and "<svg" in html
    assert 'data-share-url="http://192.168.0.12:8000/?src=share"' in html


def test_result_detail_qr_opens_that_listing_on_phone(app):
    c = app.test_client()
    html = c.post("/search", data={"q": "음성군 2억원대 땅", "csrf": csrf(c)}, follow_redirects=True).get_data(as_text=True)
    no = re.search(r'매물번호 <strong>([^<]+)</strong>', html).group(1)
    assert "스마트폰으로 스캔하고 현장 가는 길에 다시 보기·바로 문의하기" in html
    assert f'data-share-url="http://192.168.0.12:8000/m/{no}?src=share"' in html
    page = c.get(f"/m/{no}").get_data(as_text=True)
    assert f"매물번호 {no}" in page and "중개사에게 바로 전화" in page and "***" in page  # 지번은 가림
    assert "010-" not in page.split('id="inquiry"')[0]  # 소유자 연락처 없음
    assert f"매물번호 {no} 문의합니다." in page  # 아래 매물 접수 폼에 미리 채움
    assert 'class="mini-rank"' not in page  # 매물 하나면 순위 표시 없음
    assert c.get("/m/NO-SUCH").status_code == 404


def test_agent_shares_liked_or_last_listings(app):
    c = app.test_client()
    html = c.post("/agent/ask", data={"q": "음성군 땅 있어?", "csrf": csrf(c, "/agent")},
                  follow_redirects=True).get_data(as_text=True)
    assert "방금 보여드린 매물" in html and "/share?n=" in html
    pid = re.search(r'name="id" value="([^"]+)">\s*<input type="hidden" name="action" value="like"', html).group(1)
    c.post("/agent/listing-feedback", data={"id": pid, "action": "like", "csrf": csrf(c, "/agent")})
    html = c.get("/agent").get_data(as_text=True)
    assert "♡ 관심 매물 1건, 휴대폰으로 보기" in html
    url = re.search(r'data-share-url="http://192\.168\.0\.12:8000(/share\?n=[^"]+)"', html).group(1)
    page = c.get(url.replace("&amp;", "&")).get_data(as_text=True)
    assert "매물 1건" in page and "가족·지인에게 매물 링크 공유하기" in page


def test_no_qr_when_pc_only(app):
    app.config["BIND_HOST"] = "127.0.0.1"  # python main.py web --local
    html = app.test_client().get("/").get_data(as_text=True)
    assert "<svg" not in html and 'class="qr-box no-qr"' in html  # PC 화면에서는 칸을 숨기고, 휴대폰은 링크 공유만


def test_phone_visitor_gets_its_own_address(app):
    html = app.test_client().get("/", base_url="http://192.168.0.12:8000").get_data(as_text=True)
    assert 'data-share-url="http://192.168.0.12:8000/?src=share"' in html
