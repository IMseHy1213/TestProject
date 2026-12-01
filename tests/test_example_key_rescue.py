"""my_api_key.example.py(GitHub 에 올라가는 견본)에 키를 넣어도 -> my_api_key.py 로 옮기고 견본은 비움."""

from pathlib import Path

from real_estate_agent import config

ROOT = Path(__file__).resolve().parent.parent
FAKE = "sk-or-v1-" + "f" * 40  # 가짜 키


def test_committed_example_has_no_values():
    text = (ROOT / "my_api_key.example.py").read_text(encoding="utf-8")
    for name in config.KEY_NAMES:
        assert f'{name} = ""' in text, name  # 저장소의 견본에는 값이 없어야 함


def test_rescue_moves_key_and_blanks_example(tmp_path, monkeypatch, capsys):
    ex, key = tmp_path / "my_api_key.example.py", tmp_path / "my_api_key.py"
    src = (ROOT / "my_api_key.example.py").read_text(encoding="utf-8")
    ex.write_text(src.replace('\nOPENAI_API_KEY = ""', f'\nOPENAI_API_KEY = "{FAKE}"')
                     .replace('\nOPENAI_MODEL = ""', '\nOPENAI_MODEL = "gpt-6-luna-20260922"')
                     .replace("예) OPENAI_API_KEY", f"예) {FAKE}"), encoding="utf-8")
    monkeypatch.setattr(config, "KEY_FILE_EXAMPLE", ex)
    monkeypatch.setattr(config, "KEY_FILE", key)
    for name in config.KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    config.load_keys()
    assert FAKE not in ex.read_text(encoding="utf-8") and 'OPENAI_API_KEY = ""' in ex.read_text(encoding="utf-8")
    assert config.read_key_file()["OPENAI_API_KEY"] == FAKE and config.read_key_file()["OPENAI_MODEL"] == "gpt-6-luna-20260922"
    out = capsys.readouterr().out
    assert "my_api_key.py 로 옮기고" in out and FAKE not in out  # 키 값은 화면에 찍지 않음


def test_existing_key_file_value_wins(tmp_path, monkeypatch):
    ex, key = tmp_path / "ex.py", tmp_path / "my.py"
    ex.write_text(f'OPENAI_API_KEY = "{FAKE}"\nOPENAI_MODEL = ""\n', encoding="utf-8")
    key.write_text('OPENAI_API_KEY = "sk-or-v1-' + "k" * 40 + '"\nOPENAI_MODEL = ""\n', encoding="utf-8")
    monkeypatch.setattr(config, "KEY_FILE_EXAMPLE", ex)
    monkeypatch.setattr(config, "KEY_FILE", key)
    assert config.rescue_example_keys() == ["OPENAI_API_KEY"]
    assert "k" * 40 in key.read_text(encoding="utf-8") and FAKE not in key.read_text(encoding="utf-8")
    assert FAKE not in ex.read_text(encoding="utf-8")
