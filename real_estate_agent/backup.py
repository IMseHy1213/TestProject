"""백업: 매물 폴더 · data 폴더(접수 내역·관리자 비밀번호·학습 기록) · 키 파일을 날짜별 폴더로 복사.

    python main.py backup            # 프로젝트의 '백업' 폴더에
    python main.py backup E:\\        # USB(E 드라이브)에
    (바탕화면 '매물 추천 백업하기' 또는 백업하기.bat 더블클릭)

- DB(*.db)는 프로그램이 켜져 있어도 안전하게 복사 (SQLite 백업 기능).
- 다시 만들 수 있는 것(엑셀 읽기 기억 파일, logs)은 빼고, 최근 10개만 남기고 오래된 백업은 지움.
- 백업에는 소유자 연락처·API 키가 들어 있으니 USB 는 사무실에 안전하게 보관 (프로젝트의 '백업' 폴더는 GitHub 에 올라가지 않음).
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PREFIX = "승산백업_"
KEEP = 10
SKIP = re.compile(r"(_filecache\.json|\.db-wal|\.db-shm|\.db-journal|\.tmp)$|^~\$")


def _copy_db(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        d = sqlite3.connect(dst)
        try:
            s.backup(d)
        finally:
            d.close()
    finally:
        s.close()


def _copy_tree(src: Path, dst: Path) -> int:
    n = 0
    for f in src.rglob("*"):
        if not f.is_file() or SKIP.search(f.name):
            continue
        target = dst / f.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        if f.suffix.lower() == ".db":
            _copy_db(f, target)
        else:
            shutil.copy2(f, target)
        n += 1
    return n


def run_backup(settings, dest: Optional[str] = None, now: Optional[datetime] = None) -> Path:
    root = Path(dest) if dest else PROJECT_ROOT / "백업"
    if dest and not root.exists():
        raise FileNotFoundError(f"백업할 곳을 찾지 못했습니다: {root} (USB 가 꽂혀 있는지 확인하세요)")
    target = root / f"{PREFIX}{(now or datetime.now()).strftime('%Y-%m-%d_%H%M%S')}"
    target.mkdir(parents=True, exist_ok=False)
    counts = {}
    data_dir = Path(settings.data_dir)
    if data_dir.exists():
        counts["매물"] = _copy_tree(data_dir, target / "매물")
    db_dir = Path(settings.db_path).parent
    if db_dir.exists():
        counts["data"] = _copy_tree(db_dir, target / "data")
    for name in ("my_api_key.py", ".env"):
        f = PROJECT_ROOT / name
        if f.exists():
            shutil.copy2(f, target / name)
            counts[name] = 1
    (target / "백업_안내.txt").write_text(
        "승산공인중개사무소 매물 추천 프로그램 백업\n"
        f"만든 시각: {(now or datetime.now()).strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        "되살리기: 프로그램을 끈 뒤 이 폴더의 '매물'·'data' 폴더와 my_api_key.py·.env 를\n"
        "프로젝트 폴더에 그대로 덮어쓰고 다시 켜세요.\n"
        "※ 소유자 연락처·API 키가 들어 있습니다. 다른 사람에게 보내지 마세요.\n", encoding="utf-8")
    _prune(root)
    target.joinpath(".counts").write_text(repr(counts), encoding="utf-8")
    return target


def _prune(root: Path, keep: int = KEEP) -> None:
    olds = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith(PREFIX))
    for p in olds[:-keep]:
        shutil.rmtree(p, ignore_errors=True)


def main(settings, dest: Optional[str] = None) -> int:
    try:
        target = run_backup(settings, dest)
    except (OSError, sqlite3.Error) as e:
        print(f"❌ 백업 실패: {e}")
        return 1
    files = sum(1 for f in target.rglob("*") if f.is_file())
    print(f"✅ 백업했습니다: {target}  (파일 {files}개)")
    print("   소유자 연락처·API 키가 들어 있으니 USB 는 사무실에 안전하게 보관하세요. 최근 10개만 남깁니다.")
    return 0


def removable_drives() -> list[str]:
    """꽂혀 있는 USB 같은 이동식 드라이브 (윈도만, 예: ['E:\\']). 다른 운영체제는 빈 목록."""
    import sys

    if not sys.platform.startswith("win"):
        return []
    try:
        import ctypes

        get_type = ctypes.windll.kernel32.GetDriveTypeW
    except (ImportError, AttributeError, OSError):
        return []
    out = []
    for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
        root = f"{letter}:\\"
        try:
            if get_type(root) == 2 and Path(root).exists():  # 2 = 이동식(USB)
                out.append(root)
        except OSError:
            continue
    return out


def recent_backups(dest: Optional[str] = None, limit: int = 5) -> list[dict]:
    root = Path(dest) if dest else PROJECT_ROOT / "백업"
    if not root.exists():
        return []
    items = sorted((p for p in root.iterdir() if p.is_dir() and p.name.startswith(PREFIX)), reverse=True)[:limit]
    return [{"name": p.name, "path": str(p)} for p in items]
