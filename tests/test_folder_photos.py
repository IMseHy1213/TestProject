"""매물 폴더 속 '매물 사진'·'현장 사진' 파일 -> 손님 매물 상세 사진 (위치도·위성사진은 넣지 않음)."""

import io
import os
import re

from PIL import Image

from real_estate_agent import photos
from real_estate_agent.config import Settings
from real_estate_agent.web.app import create_app
from tests.test_listing_folder import NAME, listing_dir, parcel_list_rows, write_xlsx


def img(fmt: str, color=(120, 160, 200), gps: bool = False) -> bytes:
    im = Image.new("RGB", (900, 600), color)
    b = io.BytesIO()
    if gps:
        exif = Image.Exif()
        exif[0x8825] = {2: (37.0, 30.0, 0.0)}
        im.save(b, fmt, exif=exif)
    else:
        im.save(b, fmt)
    return b.getvalue()


def test_name_rules(tmp_path):
    ok = ["매물 사진.PNG", "매물사진.png", "매물 사진.jpg", "매물사진.JPEG", "현장 사진.png", "현장사진.jpg",
          "매물 사진 (2).png", "매물사진2.jpg", "매물_사진.png"]
    no = ["위치도.PNG", "위성사진.png", "위성 사진.jpg", "진천군 광혜원면 금곡리 395-1.pdf", "매물 사진.pdf",
          "매물 사진.xlsx", "~$매물사진.png"]
    assert all(photos.is_folder_photo(tmp_path / n) for n in ok)
    assert not any(photos.is_folder_photo(tmp_path / n) for n in no)
    for n in ["현장사진.jpg", "매물 사진 (2).png", "위치도.PNG", "매물 사진.PNG"]:
        (tmp_path / n).write_bytes(b"x")
    assert [p.name for p in photos.folder_photo_files(tmp_path)] == ["매물 사진.PNG", "매물 사진 (2).png", "현장사진.jpg"]


def make_app(tmp_path):
    data = tmp_path / "매물"
    d = listing_dir(data)
    rows = parcel_list_rows()
    rows.insert(2, ["매물번호", "F-1001", None, None, None])
    write_xlsx(d / f"{NAME}.xlsx", rows)
    (d / "매물 사진.PNG").write_bytes(img("PNG"))
    (d / "현장사진.jpg").write_bytes(img("JPEG", gps=True))
    (d / "위치도.PNG").write_bytes(img("PNG", (10, 10, 10)))
    os.environ["REA_ADMIN_PASSWORD"] = "office-pass-1"
    a = create_app(Settings(data_dir=data, db_path=tmp_path / "w.db", log_dir=tmp_path / "l", llm_providers=["rule"]))
    a.config["TESTING"] = True
    return a, d


def test_folder_photos_show_on_detail(tmp_path, monkeypatch):
    monkeypatch.setenv("REA_ADMIN_PASSWORD", "office-pass-1")
    app, d = make_app(tmp_path)
    agent = app.config["AGENT"]
    conn = agent.storage.conn
    key = photos.listing_key(agent.customer_listings()[0])
    rows = photos.photos(conn, key)
    assert len(rows) == 2 and all(r["from_folder"] for r in rows)  # 매물 사진 + 현장사진, 위치도는 없음

    c = app.test_client()
    lst = c.get("/listings").get_data(as_text=True)
    link = re.findall(r'class="browse-item" href="([^"]+)"', lst)[0].replace("&amp;", "&")
    assert "/photos/" in lst  # 목록 대표 사진
    page = c.get(link).get_data(as_text=True)
    srcs = re.findall(r'src="(/photos/[^"?]+)', page)
    assert srcs and "사진 준비 중입니다" not in page
    r = c.get(srcs[0])
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    for row in rows:  # 저장된 사본에는 위치 정보(GPS) 없음
        f = photos.photo_file(tmp_path / "w.db", row["folder"], row["file"])
        assert 0x8825 not in Image.open(f).getexif()

    # 다시 읽어도 늘지 않음 · 파일을 지우면 사진도 빠짐 · 바꾸면 새 것으로
    agent.sync()
    assert len(photos.photos(conn, key)) == 2
    (d / "현장사진.jpg").unlink()
    agent.sync()
    assert len(photos.photos(conn, key)) == 1
    old = photos.photos(conn, key)[0]["file"]
    (d / "매물 사진.PNG").write_bytes(img("PNG", (200, 100, 50)) + b"")
    os.utime(d / "매물 사진.PNG", ns=(1, 1))
    agent.sync()
    now = photos.photos(conn, key)
    assert len(now) == 1 and now[0]["file"] != old
    # 폴더 사진은 관리자 화면에서 지울 수 없음 (폴더에서 지우는 것)
    assert photos.delete_photo(conn, tmp_path / "w.db", now[0]["id"]) is False
