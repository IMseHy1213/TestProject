"""백업 · 사무소 정보(대표자·등록번호·보유 기간) · 개인정보 처리방침 · AI 안내 문구."""

import re
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from real_estate_agent import backup, inquiries, office_profile
from real_estate_agent.config import Settings
from real_estate_agent.web.app import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "토지"


def test_backup_copies_listings_and_db_and_keeps_10(tmp_path, monkeypatch):
    data, db = tmp_path / "매물", tmp_path / "data" / "agent.db"
    shutil.copytree(SAMPLE, data)
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (42)")
    con.commit()  # 열어 둔 채로 백업 (프로그램이 켜져 있는 상황)
    (db.parent / "agent_filecache.json").write_text("{}")
    monkeypatch.setattr(backup, "PROJECT_ROOT", tmp_path)
    (tmp_path / "my_api_key.py").write_text('OPENAI_API_KEY = ""\n')
    s = Settings(data_dir=data, db_path=db, log_dir=tmp_path / "l", llm_providers=["rule"])
    t0 = datetime(2026, 12, 1, 9, 0, 0)
    for i in range(12):
        target = backup.run_backup(s, now=t0 + timedelta(minutes=i))
    assert sqlite3.connect(target / "data" / "agent.db").execute("SELECT x FROM t").fetchone() == (42,)
    assert not (target / "data" / "agent_filecache.json").exists()  # 다시 만들 수 있는 것은 뺌
    assert any((target / "매물").rglob("*.xlsx")) and (target / "my_api_key.py").exists()
    assert len([p for p in (tmp_path / "백업").iterdir() if p.name.startswith("승산백업_")]) == 10
    con.close()


def test_backup_to_missing_usb_fails_clearly(tmp_path):
    s = Settings(data_dir=tmp_path, db_path=tmp_path / "w.db", log_dir=tmp_path / "l", llm_providers=["rule"])
    assert backup.main(s, str(tmp_path / "없는드라이브")) == 1


def test_profile_save_validate_and_purge(tmp_path):
    db = tmp_path / "w.db"
    assert office_profile.load(db) == {"ceo": "임미숙", "reg_no": "43770-2026-00008", "biz_no": "270-31-01882",
                                       "retention_months": 12}  # 받은 사무소 정보가 기본값
    office_profile.save(db, "홍길동", "43770-2020-00012", "6")
    assert office_profile.load(db)["retention_months"] == 6
    for bad in (("<script>", "1", "12"), ("홍길동", "1", "0"), ("홍길동", "1", "abc"), ("홍길동", "1234", "12", "12-34")):
        try:
            office_profile.save(db, *bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    inquiries.save(con, {"kind": "토지", "name": "오래됨", "phone": "010-1111-2222", "message": "x"})
    con.execute("UPDATE inquiries SET created=?", ((datetime.now() - timedelta(days=400)).isoformat(),))
    inquiries.save(con, {"kind": "토지", "name": "새것", "phone": "010-3333-4444", "message": "y"})
    assert office_profile.purge_expired_inquiries(con, 12) == 1
    assert [r["name"] for r in con.execute("SELECT name FROM inquiries")] == ["새것"]


def test_footer_privacy_and_admin_box(tmp_path, monkeypatch):
    monkeypatch.setenv("REA_ADMIN_PASSWORD", "office-pass-1")
    shutil.copytree(SAMPLE, tmp_path / "토지")
    app = create_app(Settings(data_dir=tmp_path / "토지", db_path=tmp_path / "w.db", log_dir=tmp_path / "l",
                              llm_providers=["rule"]))
    app.config["TESTING"] = True
    c = app.test_client()
    tok = lambda p="/admin": re.search(r'name="csrf" value="([^"]+)"', c.get(p).get_data(as_text=True)).group(1)
    home = c.get("/").get_data(as_text=True)
    assert "AI 상담의 답변·추천 이유·'건축 가능' 표시는 참고용입니다" in home  # 3) AI 안내
    assert "접수일로부터 12개월 동안 보관한 뒤 지웁니다" in home and 'href="/privacy"' in home
    assert "연락을 위해 <strong>이름·전화번호·문의 내용</strong>을 받는 것에 동의합니다." in home  # 정한 문장 그대로
    legal = home.split('class="office-legal"')[1][:500]
    for fact in ("상호 승산공인중개사무소", "대표 임미숙", "중개사무소 등록번호 43770-2026-00008", "사업자등록번호 270-31-01882",
                 "충북 음성군 대소읍 오태로 137번길 13 102호", "043-877-5242"):
        assert fact in legal, fact  # 받은 사무소 정보 (관리자에서 따로 넣지 않아도)
    c.post("/admin/login", data={"password": "office-pass-1", "csrf": tok()})
    assert "🏢 사무소 정보" in c.get("/admin").get_data(as_text=True)
    c.post("/admin/office-profile", data={"ceo": "홍길동", "reg_no": "43770-2020-00012", "retention_months": "6", "csrf": tok()})
    home = c.get("/").get_data(as_text=True)
    assert "대표 홍길동" in home and "중개사무소 등록번호 43770-2020-00012" in home  # 관리자에서 고치면 그 값
    assert "<title>승산공인중개사무소</title>" in home  # 사무소 이름은 그대로
    p = c.get("/privacy").get_data(as_text=True)
    assert "접수일로부터 <strong>6개월</strong>" in p and "대표 홍길동 (승산공인중개사무소)" in p
