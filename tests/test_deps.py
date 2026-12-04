"""켤 때 requirements.txt 기준으로 빠진 패키지 자동 설치 (pip install 을 따로 칠 필요 없게)."""

from types import SimpleNamespace

from real_estate_agent import deps


def req(tmp_path, text):
    p = tmp_path / "requirements.txt"
    p.write_text(text, encoding="utf-8")
    return p


def test_parse_and_problems(tmp_path):
    p = req(tmp_path, "# 설명\npandas>=2.0\nPillow>=10.0           # 사진\n\n-e .\nuvicorn[standard]>=0.29\nqrcode\n")
    assert deps.parse_requirements(p) == [("pandas", "2.0"), ("Pillow", "10.0"), ("uvicorn", "0.29"), ("qrcode", "")]
    have = {"pandas": "2.2.3", "Pillow": "9.5.0", "uvicorn": "0.30.1"}
    assert deps.problems(p, have.get) == ["Pillow (9.5.0 → 10.0 이상 필요)", "qrcode (없음)"]


def test_real_requirements_all_listed_and_fast_when_installed():
    names = [n for n, _ in deps.parse_requirements()]
    assert "Pillow" in names and "flask" in names and "qrcode" in names
    assert deps.problems() == []  # 이 환경에는 다 있음 -> 켤 때 아무것도 안 함


def test_ensure_installs_missing_without_asking(tmp_path):
    p = req(tmp_path, "flask>=3.0\nPillow>=10.0\n")
    installed = {"flask": "3.1"}
    calls = []

    def pip(cmd, **k):
        calls.append(cmd)
        installed["Pillow"] = "11.0"
        return SimpleNamespace(returncode=0)

    assert deps.ensure(p, runner=pip, version_of=installed.get, quiet=True) is True
    assert calls[0][1:5] == ["-m", "pip", "install", "-r"] and calls[0][5] == str(p)
    calls.clear()
    assert deps.ensure(p, runner=pip, version_of=installed.get, quiet=True) is True and calls == []  # 다 있으면 설치 안 함


def test_ensure_offline_optional_vs_core(tmp_path):
    fail = lambda cmd, **k: SimpleNamespace(returncode=1)  # noqa: E731
    p = req(tmp_path, "flask>=3.0\nPillow>=10.0\n")
    # 부가 패키지(사진)만 못 깔면: 프로그램은 켜짐
    assert deps.ensure(p, runner=fail, version_of={"flask": "3.1"}.get, quiet=True) is True
    # 웹 화면 패키지가 없으면: 켜지 않고 직접 설치 안내
    assert deps.ensure(p, runner=fail, version_of={}.get, quiet=True) is False
