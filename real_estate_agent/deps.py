"""필요한 패키지 자동 설치: requirements.txt 를 읽어, 지금 실행 중인 파이썬에 없거나 버전이 낮은 것만 설치.

코드를 받은 뒤(최신으로 바꾸기·git pull) 새 패키지가 생겨도 'pip install -r requirements.txt' 를
따로 입력할 필요가 없게, 프로그램을 켤 때(main.py) 자동으로 확인합니다.
- 다 있으면 0.1초 안에 끝남 (설치된 목록만 봄, 인터넷 안 씀)
- 빠진 게 있으면 묻지 않고 그 파이썬에 설치 (VS Code F5 · 켜기.bat · 자동 실행 모두)
- 설치에 실패해도 꼭 필요한 패키지(웹 화면)만 있으면 프로그램은 켜지고, 무엇이 빠졌는지 알려 줌
이 파일은 외부 패키지를 쓰지 않습니다 (패키지가 하나도 없을 때도 돌아가야 하므로).
"""

from __future__ import annotations

import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from typing import Callable, Optional

REQUIREMENTS = Path(__file__).resolve().parent.parent / "requirements.txt"
# 이게 없으면 프로그램 자체가 켜지지 않음 (나머지는 없으면 그 기능만 안 됨)
CORE = {"pandas", "openpyxl", "python-dotenv", "requests", "flask", "waitress"}
_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(>=|==|~=)?\s*([0-9][0-9A-Za-z.]*)?")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_requirements(path: Path = REQUIREMENTS) -> list[tuple[str, str]]:
    """requirements.txt -> [(이름, 최소 버전)] ('#' 뒤 설명·빈 줄·옵션 줄은 건너뜀)."""
    out = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = _LINE.match(line)
        if m:
            out.append((m.group(1), m.group(3) or ""))
    return out


def _version_tuple(v: str) -> tuple:
    parts = []
    for p in re.split(r"[.+-]", v):
        m = re.match(r"\d+", p)
        if not m:
            break
        parts.append(int(m.group()))
    return tuple(parts)


def installed_version(name: str) -> Optional[str]:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None
    except Exception:
        return None


def problems(path: Path = REQUIREMENTS, version_of: Callable[[str], Optional[str]] = installed_version) -> list[str]:
    """설치가 필요한 패키지 설명 목록 (예: 'Pillow (없음)', 'flask (2.0 → 3.0 이상 필요)')."""
    out = []
    for name, minimum in parse_requirements(path):
        have = version_of(name)
        if have is None:
            out.append(f"{name} (없음)")
        elif minimum and _version_tuple(have) < _version_tuple(minimum):
            out.append(f"{name} ({have} → {minimum} 이상 필요)")
    return out


def ensure(path: Path = REQUIREMENTS, runner: Callable = subprocess.run,
           version_of: Callable[[str], Optional[str]] = installed_version, quiet: bool = False) -> bool:
    """빠진 패키지를 설치. 프로그램을 켜도 되면 True (꼭 필요한 패키지가 있으면 True)."""
    need = problems(path, version_of)
    if not need:
        return True
    say = (lambda *a: None) if quiet else print
    say("\n📦 필요한 패키지를 설치합니다 (새로 추가되었거나 버전이 낮음): " + ", ".join(need))
    say(f"   사용 중인 파이썬: {sys.executable}")
    say("   처음 한 번만 걸립니다 (1~3분, 인터넷 필요) …")
    r = runner([sys.executable, "-m", "pip", "install", "-r", str(path), "--disable-pip-version-check", "-q"])
    import importlib

    importlib.invalidate_caches()
    left = problems(path, version_of)
    if getattr(r, "returncode", 1) == 0 and not left:
        say("   ✅ 설치를 마쳤습니다.\n")
        return True
    if left:  # 한꺼번에 안 되면 하나씩 (하나가 막혀도 나머지는 설치)
        for item in left:
            name = item.split(" ", 1)[0]
            minimum = dict(parse_requirements(path)).get(name, "")
            runner([sys.executable, "-m", "pip", "install", f"{name}>={minimum}" if minimum else name,
                    "--disable-pip-version-check", "-q"])
        importlib.invalidate_caches()
        left = problems(path, version_of)
    if not left:
        say("   ✅ 설치를 마쳤습니다.\n")
        return True
    missing_core = [x for x in left if _norm(x.split(" ", 1)[0]) in {_norm(c) for c in CORE}]
    say("   ⚠ 설치하지 못한 패키지: " + ", ".join(left))
    say("     (인터넷 연결을 확인하세요. 다음에 켤 때 다시 시도합니다)")
    if missing_core:
        say(f'     직접 설치:  "{sys.executable}" -m pip install -r "{path}"')
        return False
    say("     프로그램은 켜지만, 이 패키지를 쓰는 기능은 설치될 때까지 동작하지 않습니다.\n")
    return True
