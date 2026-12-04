"""매물 사진(위치 정보 지움) · 동네 지도 공개 · AI 없이 둘러보기(메뉴판·목록) · 블로그 링크."""

import io
import re
import shutil
from pathlib import Path

import pytest
from PIL import Image

from real_estate_agent import photos
from real_estate_agent.config import Settings
from real_estate_agent.web.app import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data"


def jpeg_with_gps() -> bytes:
    img = Image.new("RGB", (2400, 1600), (120, 160, 90))
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (36.0, 58.0, 30.0), 3: "E", 4: (127.0, 28.0, 10.0)}  # GPS
    exif[0x010F] = "PhoneMaker"
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("REA_ADMIN_PASSWORD", "office-pass-1")
    shutil.copytree(SAMPLE, tmp_path / "매물")
    a = create_app(Settings(data_dir=tmp_path / "매물", db_path=tmp_path / "w.db", log_dir=tmp_path / "l", llm_providers=["rule"]))
    a.config["TESTING"] = True
    return a


def csrf(c, path="/admin"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(path).get_data(as_text=True)).group(1)


def login(c):
    c.post("/admin/login", data={"password": "office-pass-1", "csrf": csrf(c)})


def test_photo_strips_gps_and_resizes(tmp_path):
    import sqlite3

    con = sqlite3.connect(":memory:")
    name = photos.add_photo(con, tmp_path / "w.db", "E-3001", jpeg_with_gps())
    saved = Image.open(photos.photo_dir(tmp_path / "w.db") / photos._folder("E-3001") / name)
    assert max(saved.size) == 1600 and not saved.getexif()  # 위치·촬영 정보 없음
    with pytest.raises(ValueError):
        photos.add_photo(con, tmp_path / "w.db", "E-3001", b"<?php echo 1; ?>")  # 그림이 아님
    assert photos.photo_file(tmp_path / "w.db", "../../etc", "passwd") is None


def test_admin_uploads_photo_customer_sees_it(app):
    c = app.test_client()
    login(c)
    r = c.post("/admin/listings/photos", data={"id": "E-3001", "csrf": csrf(c),
                                               "photos": [(io.BytesIO(jpeg_with_gps()), "a.jpg"), (io.BytesIO(b"x"), "b.jpg")]},
               content_type="multipart/form-data", follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "사진 1장을 올렸습니다" in html and "b.jpg" in html  # 깨진 파일은 알려 줌
    big = re.search(r'href="(/photos/[0-9a-f]{16}/[0-9a-f]{16}\.jpg)"', html).group(1)
    guest = app.test_client()
    page = guest.get("/m/E-3001").get_data(as_text=True)
    assert big in page and 'id="viewer-main"' in page  # 매물 상세: 큰 사진 보기
    assert guest.get(big).status_code == 200 and guest.get(big).mimetype == "image/jpeg"
    listing = guest.get("/listings").get_data(as_text=True)
    assert "/photos/" in listing  # 목록에 대표 사진


def test_hidden_listing_photo_not_public(app):
    c = app.test_client()
    login(c)
    c.post("/admin/listings/photos", data={"id": "E-3001", "csrf": csrf(c), "photos": [(io.BytesIO(jpeg_with_gps()), "a.jpg")]},
           content_type="multipart/form-data")
    url = re.search(r'href="(/photos/[^"]+)"', c.get("/admin/listings/edit?id=E-3001").get_data(as_text=True)).group(1)
    c.post("/admin/listings/state", data={"id": "E-3001", "op": "hide", "csrf": csrf(c)})
    assert app.test_client().get(url).status_code == 404  # 숨긴 매물 사진은 손님에게 안 보임
    assert c.get(url).status_code == 200  # 관리자는 봄


def test_no_map_anywhere(app):
    """지도는 사무실 보안 때문에 넣지 않음 (손님·관리자 화면 모두)."""
    c = app.test_client()
    login(c)
    for path in ("/m/E-3001", "/admin/listings/edit?id=E-3001", "/listings"):
        html = c.get(path).get_data(as_text=True)
        assert "map.naver.com" not in html and "map.kakao.com" not in html and "지도" not in html, path


def test_browse_menu_filters_and_blog(app):
    c = app.test_client()
    home = c.get("/").get_data(as_text=True)
    tabs = re.findall(r'class="kind-tab[^"]*">([^<]+)</a>', home)
    assert [t.strip() for t in tabs] == ["전체", "토지", "아파트", "공장/창고", "상가", "다가구/다세대", "원/투룸",
                                         "전원(단독)주택", "목장", "기타"]
    assert 'class="nav-browse"' not in home  # 위쪽 '매물 목록' 버튼은 뺌
    assert 'href="https://blog.naver.com/limsook520"' in home and "네이버 블로그" in home
    listing_page = c.get("/listings").get_data(as_text=True)
    assert [t.strip() for t in re.findall(r'class="kind-tab[^"]*">([^<]+)</a>', listing_page)] == [t.strip() for t in tabs]
    assert "<span>" not in home.split('class="menu-bar"')[1].split("</nav>")[0]  # 메뉴에 건수 없음
    n = lambda h: int(re.search(r"<strong>(\d+)</strong>건", h).group(1))
    all_n = n(listing_page)
    lease = c.get("/listings?kind=공장/창고&deal=임대").get_data(as_text=True)
    assert all_n > n(lease) > 0 and "임대" in lease
    apt = c.get("/listings?kind=아파트").get_data(as_text=True)
    assert "지금 등록된 아파트 매물이 없습니다." in apt and 'value="아파트" required checked' in apt  # 접수 폼에 미리 골라 둠
    cheap = c.get("/listings?kind=토지&pmax=20000&sort=price").get_data(as_text=True)
    prices = re.findall(r'class="browse-price"><span>([^<]+)</span>', cheap)
    assert prices and all("억" not in p or p.startswith("1억") for p in prices)
    assert "010-" not in listing_page and "***" in listing_page  # 손님 화면 규칙 (연락처·지번 없음)


def test_detail_page_info_and_next(app):
    c = app.test_client()
    lst = c.get("/listings?kind=토지&sort=price").get_data(as_text=True)
    first, second = re.findall(r'class="browse-item" href="([^"]+)"', lst)[:2]
    page = c.get(first.replace("&amp;", "&")).get_data(as_text=True)
    assert 'class="detail"' in page and "사진 준비 중입니다" in page  # 사진이 없으면 안내
    assert "<dt>지목</dt>" in page and "<dt>용도지역</dt>" in page and "📞 바로 전화" in page
    assert "다음 매물 2 / " in page and second in page  # 목록과 같은 순서로 다음 매물
    assert "← 매물 목록" in page and "010-" not in page.split('id="inquiry"')[0]


def test_detail_react_like_reject_and_admin_stats(app):
    c = app.test_client()
    lst = c.get("/listings?kind=토지").get_data(as_text=True)
    first = re.findall(r'class="browse-item" href="([^"]+)"', lst)[0].replace("&amp;", "&")
    page = c.get(first).get_data(as_text=True)
    assert "♡ 관심" in page and "✕ 별로예요" in page and "너무 비싸요" in page
    action = re.search(r'action="([^"]+/react)"', page).group(1)
    token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    r = c.post(action, data={"csrf": token, "action": "like", "kind": "토지"})
    assert r.status_code == 302 and "kind=" in r.headers["Location"] and r.headers["Location"].endswith("#react")
    page = c.get(r.headers["Location"].split("#")[0]).get_data(as_text=True)
    assert "관심 매물로 저장했습니다" in page and 'class="badge">♡ 관심 매물' in page
    # 다시 누르면 마지막 것만 (관심 -> 별로예요)
    c.post(action, data={"csrf": token, "action": "reject", "reason": "너무 비싸요"})
    page = c.get(first).get_data(as_text=True)
    assert "✕ 별로예요 · 너무 비싸요" in page
    assert c.post("/m/NOPE-999/react", data={"csrf": token, "action": "like"}).status_code == 404

    a = app.test_client()
    login(a)
    t = a.get("/admin/traffic").get_data(as_text=True)
    sec = t.split("♡ 관심 · ✕ 별로예요")[1]
    assert "관심 0 · 별로예요 1" in sec and "너무 비싸요 1" in sec and "매물 상세" in sec
    assert "010-" not in t
