"""매물 폴더 속 '매물 사진'·'현장 사진' 파일 -> 손님 매물 상세 사진 (위치도·위성사진은 넣지 않음)."""

import io
import os
import re

from pathlib import Path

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


def _app(data, tmp_path):
    a = create_app(Settings(data_dir=data, db_path=tmp_path / "w.db", log_dir=tmp_path / "l", llm_providers=["rule"]))
    a.config["TESTING"] = True
    return a


def test_office_layout_only_site_photo(tmp_path, monkeypatch):
    """사무실 폴더 그대로: 매물사진.PNG · 위성.PNG · 토지목록.PNG · 엑셀 -> 매물사진만."""
    monkeypatch.setenv("REA_ADMIN_PASSWORD", "office-pass-1")
    data = tmp_path / "매물"
    d = data / "공장" / "매매" / "진천군" / "진천군 이월면 미잠리 97-1 외 3필지"
    rows = parcel_list_rows()
    rows[0][0] = "진천군 이월면 미잠리 97-1 외 3필지 물건 정보"
    rows.insert(2, ["매물번호", "Y.260730", None, None, None])
    write_xlsx(d / "진천군 이월면 미잠리 97-1 외 3필지.xlsx", rows)
    for n, c in [("매물사진.PNG", (200, 50, 50)), ("위성.PNG", (0, 0, 90)), ("토지목록.PNG", (90, 90, 90)),
                 ("위치도.png", (1, 1, 1)), ("위성 사진.jpg", (2, 2, 2))]:
        (d / n).write_bytes(img("PNG", c))
    app = _app(data, tmp_path)
    agent = app.config["AGENT"]
    key = photos.listing_key(agent.customer_listings()[0])
    rows = photos.photos(agent.storage.conn, key)
    assert len(rows) == 1  # 매물사진만
    f = photos.photo_file(tmp_path / "w.db", rows[0]["folder"], rows[0]["file"])
    assert Image.open(f).convert("RGB").getpixel((10, 10))[0] > 150  # 빨간 매물사진 (위성·토지목록 아님)
    assert agent.photo_status["listings"] == 1 and not agent.photo_status["unmatched"]


def test_ledger_listing_matched_by_parcel_and_nfd_name(tmp_path, monkeypatch):
    """장부(엑셀 한 줄 = 매물 1건)에 있는 매물도, 폴더 이름의 '…리 지번' 이 주소와 같으면 그 폴더 사진을 씀."""
    import shutil
    import unicodedata

    monkeypatch.setenv("REA_ADMIN_PASSWORD", "office-pass-1")
    data = tmp_path / "매물"
    shutil.copytree(Path(__file__).resolve().parent.parent / "sample_data", data)
    app = _app(data, tmp_path)
    agent = app.config["AGENT"]
    counts = {}
    for l in agent.customer_listings():
        counts.setdefault(photos.parcel_key(l.address), []).append(l)
    target = next(ls[0] for k, ls in counts.items() if k and len(ls) == 1)
    folder = data / "사진" / f"{target.address.split()[-2]} {target.address.split()[-1]} (현장)"
    folder.mkdir(parents=True)
    (folder / unicodedata.normalize("NFD", "현장 사진.jpg")).write_bytes(img("JPEG"))  # 풀어 쓴 한글 이름
    (folder / "모르는곳 1-1").mkdir()
    (data / "사진" / "청룡리 999-9").mkdir()
    (data / "사진" / "청룡리 999-9" / "매물사진.png").write_bytes(img("PNG"))  # 맞는 매물 없음 -> 알림
    agent.sync()
    assert len(photos.photos(agent.storage.conn, photos.listing_key(target))) == 1
    assert agent.photo_status["unmatched"] == ["청룡리 999-9"]
    a = app.test_client()
    a.post("/admin/login", data={"password": "office-pass-1",
                                 "csrf": re.search(r'name="csrf" value="([^"]+)"', a.get("/admin").get_data(as_text=True)).group(1)})
    assert "청룡리 999-9" in a.get("/admin").get_data(as_text=True)


def test_missing_pillow_is_reported(tmp_path, monkeypatch):
    import builtins

    real = builtins.__import__

    def no_pil(name, *a, **k):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("no PIL")
        return real(name, *a, **k)

    (tmp_path / "매물 사진.png").write_bytes(img("PNG"))
    import sqlite3

    conn = sqlite3.connect(":memory:")
    monkeypatch.setattr(builtins, "__import__", no_pil)
    r = photos.sync_folder_photos(conn, tmp_path / "w.db", {"K-1": [tmp_path / "매물 사진.png"]})
    assert r["added"] == 0 and r["failed"] == 1 and "Pillow" in r["errors"][0]


def test_ensure_pillow_installs_into_running_python(monkeypatch):
    import sys
    from types import SimpleNamespace

    assert photos.ensure_pillow() == (True, "")  # 이미 있으면 아무것도 안 함
    state = {"ok": False}
    monkeypatch.setattr(photos, "pillow_ok", lambda: state["ok"])
    seen = []

    def fake_pip(cmd, **k):
        seen.append(cmd)
        state["ok"] = True
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    assert photos.ensure_pillow(runner=fake_pip)[0] is True
    assert seen[0][:4] == [sys.executable, "-m", "pip", "install"]  # 지금 실행 중인 파이썬에 설치
    state["ok"] = False
    ok, msg = photos.ensure_pillow(runner=lambda cmd, **k: SimpleNamespace(returncode=1, stdout="", stderr="offline"))
    assert not ok and "requirements.txt" in msg and "offline" in msg
