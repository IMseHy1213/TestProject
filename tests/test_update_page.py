"""프로그램 화면의 '🔄 업데이트': 사무실 PC 에서만 버튼, 새 버전 확인 -> 업데이트 -> 자동으로 다시 켜기, 백업."""

import re

import pytest

from real_estate_agent import backup, updater
from real_estate_agent.web import app as webapp
from tests.test_photos_browse import app, csrf, login  # noqa: F401  (fixture)

PHONE = {"REMOTE_ADDR": "192.168.0.20"}


def nav(html):
    return html.split("<nav>")[1].split("</nav>")[0]


def test_update_button_only_on_office_pc(app):  # noqa: F811
    c = app.test_client()
    pc = nav(c.get("/").get_data(as_text=True))
    assert "🔄 업데이트" in pc and pc.index("매물 접수") < pc.index("🔄 업데이트") < pc.index("관리자")  # 매물 접수 바로 오른쪽
    assert "🔄 업데이트" not in c.get("/", environ_base=PHONE).get_data(as_text=True)  # 손님 휴대폰에는 없음
    assert "로그인" in c.get("/admin/update").get_data(as_text=True)  # 누르면 관리자 로그인부터


@pytest.fixture
def fake_git(monkeypatch):
    state = {"version": {"commit": "aaa1111", "date": "2026-12-04 10:00", "subject": "이전"}, "applied": 0, "restart": 0}
    monkeypatch.setattr(updater, "version", lambda: state["version"])
    monkeypatch.setattr(updater, "check", lambda: {
        "current": state["version"], "behind": 2, "ahead": 0, "state": "available", "error": "",
        "changes": [{"date": "12-04 11:00", "subject": "매물 사진 자동 표시"}, {"date": "12-04 12:00", "subject": "업데이트 메뉴"}],
        "changed_files": state.get("dirty", [])})

    def apply():
        state["applied"] += 1
        state["version"] = {"commit": "bbb2222", "date": "2026-12-04 12:00", "subject": "업데이트 메뉴"}
        return True, "✅ 최신 코드로 바꿨습니다"

    monkeypatch.setattr(updater, "apply", apply)
    monkeypatch.setattr(webapp, "_restart_program", lambda delay=1.5: state.__setitem__("restart", state["restart"] + 1))
    return state


def test_check_then_update_restarts(app, fake_git):  # noqa: F811
    c = app.test_client()
    login(c)
    page = c.get("/admin/update").get_data(as_text=True)
    assert "aaa1111" in page and "🔍 새 버전 확인" in page and "💾 지금 백업하기" in page
    t = csrf(c, "/admin/update")
    page = c.post("/admin/update", data={"csrf": t, "op": "check"}).get_data(as_text=True)
    assert "새 버전이 있습니다" in page and "매물 사진 자동 표시" in page and "⬇ 지금 업데이트" in page
    page = c.post("/admin/update", data={"csrf": t, "op": "apply"}).get_data(as_text=True)
    assert fake_git["applied"] == 1 and "다시 켜는 중" in page and 'id="restart-wait"' in page
    import time

    for _ in range(50):
        if fake_git["restart"]:
            break
        time.sleep(0.05)
    assert fake_git["restart"] == 1


def test_local_changes_need_confirmation(app, fake_git):  # noqa: F811
    fake_git["dirty"] = ["real_estate_agent/web/app.py"]
    c = app.test_client()
    login(c)
    t = csrf(c, "/admin/update")
    page = c.post("/admin/update", data={"csrf": t, "op": "apply"}).get_data(as_text=True)
    assert fake_git["applied"] == 0 and "확인란" in page  # 개발 중인 노트북 코드를 말없이 치우지 않음
    c.post("/admin/update", data={"csrf": t, "op": "apply", "stash": "1"})
    assert fake_git["applied"] == 1


def test_backup_from_screen(app, monkeypatch, tmp_path_factory):  # noqa: F811
    proj = tmp_path_factory.mktemp("proj")  # 실제처럼 data 폴더와 겹치지 않는 곳
    monkeypatch.setattr(backup, "PROJECT_ROOT", proj)
    c = app.test_client()
    login(c)
    t = csrf(c, "/admin/update")
    page = c.post("/admin/update", data={"csrf": t, "op": "backup", "dest": "Z:\\"}).get_data(as_text=True)  # 없는 USB -> 이 PC
    assert "💾 백업했습니다" in page and (proj / "백업").exists()
    assert re.search(r"<code>승산백업_\d{4}-", page)


def test_internet_admin_cannot_update(app, fake_git):  # noqa: F811
    from tests.test_internet_access import FROM_INTERNET

    c = app.test_client()
    login(c)
    t = csrf(c, "/admin/update")
    assert "🔄 업데이트" not in c.get("/", headers=FROM_INTERNET).get_data(as_text=True)
    r = c.post("/admin/update", data={"csrf": t, "op": "apply"}, headers=FROM_INTERNET)
    assert r.status_code in {403, 404} and fake_git["applied"] == 0
