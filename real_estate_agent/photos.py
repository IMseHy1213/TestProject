"""매물 사진 (관리자가 올림).

사진
- 관리자 매물 수정 화면에서 여러 장을 올림 -> 손님 매물 상세·목록·추천 카드에 보임
- 올릴 때 다시 저장: 긴 변 1600px, 작은 그림(목록용) 480px, JPEG.
  사진 속 위치 정보(GPS)·촬영 정보(EXIF)는 지움 -> 사진으로 정확한 지번이 드러나지 않게
- 그림 파일인지 내용으로 확인 (JPEG·PNG·WEBP 만, 장당 15MB, 매물당 20장까지)
- 파일은 data/listing_photos/ (GitHub 에 올라가지 않음), 매물 열쇠 = 손님에게 보이는 매물번호

매물 폴더 속 사진 (자동)
- '매물 하나 = 폴더 하나' 인 매물 폴더 안의 '매물 사진' · '매물사진' · '현장 사진' · '현장사진'
  (.png/.jpg/.jpeg, 대소문자 무관, '매물 사진 (2)' · '매물사진2' 처럼 번호가 붙어도 됨)을
  매물을 읽을 때 자동으로 가져와 손님 매물 상세 사진으로 보임 (위와 똑같이 위치 정보를 지운 사본)
- 폴더의 사진을 바꾸거나 지우면 다음에 매물을 읽을 때 따라 바뀜. 원본 파일은 건드리지 않음
- '위치도' · '위성사진' 은 정확한 위치가 드러나므로 가져오지 않음 (사무실 보안)

"""

from __future__ import annotations

import hashlib
import io
import re
import secrets
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Optional

MAX_BYTES = 15 * 1024 * 1024
MAX_PER_LISTING = 20
BIG, SMALL = 1600, 480

SCHEMA = """
CREATE TABLE IF NOT EXISTS listing_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    file TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_listing_photos_key ON listing_photos(key);
"""
FOLDER_PHOTO_NAMES = ("매물사진", "현장사진")  # 이 순서로 앞에 보임
FOLDER_PHOTO_EXT = {".png", ".jpg", ".jpeg"}
# 폴더 사진(source 있음)을 먼저, 그다음 관리자가 올린 사진
_ORDER = "ORDER BY CASE WHEN source != '' THEN 0 ELSE 1 END, id"


def ensure_tables(conn) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(listing_photos)")}
    if "source" not in cols:  # 매물 폴더에서 가져온 사진: 원본 경로 + 바뀜 확인용 서명
        conn.execute("ALTER TABLE listing_photos ADD COLUMN source TEXT NOT NULL DEFAULT ''")
        conn.execute("ALTER TABLE listing_photos ADD COLUMN sig TEXT NOT NULL DEFAULT ''")
        conn.commit()


def listing_key(listing) -> str:
    from .agent import public_office_no

    return public_office_no(listing.office_no) or listing.listing_id


def photo_dir(db_path) -> Path:
    return Path(db_path).with_name("listing_photos")


def _folder(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def add_photo(conn, db_path, key: str, data: bytes, source: str = "", sig: str = "") -> str:
    """사진 한 장 저장 -> 파일 이름. 그림이 아니거나 너무 크면 ValueError."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not data:
        raise ValueError("빈 파일입니다.")
    if len(data) > MAX_BYTES:
        raise ValueError("사진이 너무 큽니다 (한 장 15MB 까지).")
    ensure_tables(conn)
    if conn.execute("SELECT COUNT(*) FROM listing_photos WHERE key=? AND (source='') = ?",
                    (key, not source)).fetchone()[0] >= MAX_PER_LISTING:
        raise ValueError(f"매물 하나에 사진은 {MAX_PER_LISTING}장까지입니다.")
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in {"JPEG", "PNG", "WEBP", "MPO"}:
            raise ValueError("JPG·PNG·WEBP 사진만 올릴 수 있습니다.")
        img.load()
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError("사진 파일이 아니거나 손상된 파일입니다.") from e
    img = ImageOps.exif_transpose(img)  # 휴대폰 사진 방향 바로잡기 (그 뒤 EXIF 는 버림)
    img = img.convert("RGB")
    name = secrets.token_hex(8) + ".jpg"
    folder = photo_dir(db_path) / _folder(key)
    folder.mkdir(parents=True, exist_ok=True)
    big = img.copy()
    big.thumbnail((BIG, BIG))
    big.save(folder / name, "JPEG", quality=85, optimize=True)  # exif 를 넘기지 않음 = 위치 정보 없음
    small = img.copy()
    small.thumbnail((SMALL, SMALL))
    small.save(folder / ("t_" + name), "JPEG", quality=80, optimize=True)
    conn.execute("INSERT INTO listing_photos (key, file, created, source, sig) VALUES (?,?,?,?,?)",
                 (key, name, datetime.now().isoformat(timespec="seconds"), source, sig))
    conn.commit()
    return name


def photos(conn, key: str) -> list[dict]:
    ensure_tables(conn)
    rows = conn.execute(f"SELECT id, file, source FROM listing_photos WHERE key=? {_ORDER}", (key,)).fetchall()
    return [{"id": r[0], "file": r[1], "folder": _folder(key), "from_folder": bool(r[2])} for r in rows]


def first_photos(conn) -> dict[str, dict]:
    """매물 열쇠 -> 대표(첫) 사진 (목록·카드용)."""
    ensure_tables(conn)
    out: dict[str, dict] = {}
    for key, pid, file in conn.execute(f"SELECT key, id, file FROM listing_photos {_ORDER}"):
        out.setdefault(key, {"id": pid, "file": file, "folder": _folder(key)})
    return out


def delete_photo(conn, db_path, photo_id: int, allow_folder: bool = False) -> bool:
    """관리자가 올린 사진 지우기. 매물 폴더에서 가져온 사진은 폴더에서 지워야 함 (False)."""
    ensure_tables(conn)
    row = conn.execute("SELECT key, file, source FROM listing_photos WHERE id=?", (photo_id,)).fetchone()
    if not row or (row[2] and not allow_folder):
        return False
    folder = photo_dir(db_path) / _folder(row[0])
    for name in (row[1], "t_" + row[1]):
        try:
            (folder / name).unlink()
        except OSError:
            pass
    conn.execute("DELETE FROM listing_photos WHERE id=?", (photo_id,))
    conn.commit()
    return True


def photo_file(db_path, folder: str, file: str) -> Optional[Path]:
    """주소로 요청한 사진 파일 (이름 형식이 맞을 때만 - 다른 파일을 읽지 못하게)."""
    if not re.fullmatch(r"[0-9a-f]{16}", folder) or not re.fullmatch(r"(t_)?[0-9a-f]{16}\.jpg", file):
        return None
    p = photo_dir(db_path) / folder / file
    return p if p.is_file() else None


# ---------------------------------------------------------------------- 매물 폴더 속 '매물 사진' 자동 가져오기
def is_folder_photo(path: Path) -> bool:
    """'매물 사진.PNG' · '매물사진.jpg' · '현장 사진 (2).jpeg' · '매물_사진2.png' -> True. 위치도·위성사진 -> False."""
    name = unicodedata.normalize("NFC", path.name)  # 맥·압축 파일에서 온 '풀어 쓴 한글' 이름도
    if Path(name).suffix.lower() not in FOLDER_PHOTO_EXT or name.startswith(("~$", ".")):
        return False
    return re.sub(r"[\s_\-.()\[\]0-9]", "", Path(name).stem) in FOLDER_PHOTO_NAMES


def folder_photo_files(folder: Path) -> list[Path]:
    try:
        files = [p for p in folder.iterdir() if p.is_file() and is_folder_photo(p)]
    except OSError:
        return []

    def order(p: Path):
        stem = re.sub(r"[\s_\-.()\[\]]", "", unicodedata.normalize("NFC", p.stem))
        num = re.sub(r"\D", "", stem)
        return (0 if stem.startswith("매물") else 1, int(num) if num else 0, p.name)

    return sorted(files, key=order)[:MAX_PER_LISTING]


def _sig(path: Path) -> str:
    st = path.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


def sync_folder_photos(conn, db_path, wanted: dict[str, list[Path]], log=None) -> dict:
    """매물 열쇠 -> 폴더 사진 목록 에 맞춰 가져옴 (새 것·바뀐 것만 다시 저장, 없어진 것은 지움)."""
    ensure_tables(conn)
    want = {}
    for key, paths in wanted.items():
        for p in paths:
            try:
                want[(key, str(p))] = _sig(p)
            except OSError:
                continue
    have = {(k, src): (pid, sig) for pid, k, src, sig in
            conn.execute("SELECT id, key, source, sig FROM listing_photos WHERE source != ''")}
    out = {"added": 0, "removed": 0, "failed": 0, "errors": []}
    for (k, src), (pid, sig) in have.items():
        if want.get((k, src)) != sig:  # 폴더에서 지워졌거나 바뀜 -> 지우고(바뀐 것은 아래에서 다시 가져옴)
            delete_photo(conn, db_path, pid, allow_folder=True)
            out["removed"] += 1
    for (k, src), sig in want.items():
        if have.get((k, src), (0, None))[1] == sig:
            continue
        try:
            add_photo(conn, db_path, k, Path(src).read_bytes(), source=src, sig=sig)
            out["added"] += 1
        except ImportError:  # 사진 도구(Pillow)가 아직 설치되지 않음 -> 더 해 봐야 모두 실패
            out["failed"] += len(want)
            out["errors"].append("사진 도구(Pillow)가 설치되어 있지 않습니다. '최신으로 바꾸기' 를 다시 실행하거나 "
                                 "pip install -r requirements.txt 를 실행한 뒤 프로그램을 다시 켜세요.")
            break
        except Exception as e:  # 한 장이 깨져도 나머지는 계속
            out["failed"] += 1
            out["errors"].append(f"{Path(src).parent.name}/{Path(src).name}: {e}")
            if log:
                log.warning("매물 사진 가져오기 실패 %s: %s", src, e)
    out["removed"] -= sum(1 for key in have if key in want and have[key][1] != want[key])  # 바뀐 것은 '교체'
    return out


def find_photo_folders(data_dir: Path) -> list[Path]:
    """매물 폴더 전체에서 '매물 사진'·'현장 사진' 파일이 든 폴더 (교체 전 보관본 '_백업…' 은 뺌)."""
    root = Path(data_dir)
    out: set[Path] = set()
    if not root.exists():
        return []
    for p in root.rglob("*"):
        if p.is_file() and is_folder_photo(p):
            try:
                rel = p.relative_to(root).parts
            except ValueError:
                continue
            if not any(part.startswith(("_백업", ".")) for part in rel):
                out.add(p.parent)
    return sorted(out)


_PARCEL = re.compile(r"([가-힣]+(?:리|동|가))\s*(산\s*)?(\d+(?:-\d+)?)")


def parcel_key(text: str) -> str:
    """'진천군 이월면 미잠리 97-1 외 3필지' -> '미잠리97-1' (주소와 폴더 이름을 맞춰 볼 때)."""
    m = _PARCEL.search(unicodedata.normalize("NFC", text or ""))
    return f"{m.group(1)}{'산' if m.group(2) else ''}{m.group(3)}" if m else ""


def pillow_ok() -> bool:
    try:
        import PIL  # noqa: F401

        return True
    except ImportError:
        return False


def ensure_pillow(install: bool = True, runner=None) -> tuple[bool, str]:
    """사진 도구(Pillow)가 지금 프로그램을 실행하는 파이썬에 있는지. 없으면 그 파이썬에 설치를 시도."""
    import subprocess
    import sys

    if pillow_ok():
        return True, ""
    msg = f"사진 도구(Pillow)가 이 파이썬에 없습니다: {sys.executable}"
    if not install:
        return False, msg
    print(f"\n📷 {msg}\n   매물 사진을 보여 주려면 필요해서 지금 설치합니다 (1분 정도, 인터넷 필요) …")
    run = runner or subprocess.run
    r = run([sys.executable, "-m", "pip", "install", "Pillow>=10.0", "--disable-pip-version-check", "-q"],
            capture_output=True, text=True)
    import importlib

    importlib.invalidate_caches()
    if getattr(r, "returncode", 1) == 0 and pillow_ok():
        print("   ✅ 사진 도구를 설치했습니다.")
        return True, ""
    err = ((getattr(r, "stderr", "") or "") + (getattr(r, "stdout", "") or "")).strip()[-300:]
    return False, (msg + " - 자동 설치에 실패했습니다. 터미널에서 직접:  "
                   f'"{sys.executable}" -m pip install -r requirements.txt' + (f"\n   ({err})" if err else ""))


def status_lines(agent) -> list[str]:
    """시작 화면·photos-check 용: 매물 폴더 사진 가져오기 결과."""
    st = getattr(agent, "photo_status", {}) or {}
    lines = [f"📷 매물 사진: 사진 폴더 {st.get('folders', 0)}곳 → 매물 {st.get('listings', 0)}건에 연결"
             + (f", 이번에 새로 {st['added']}장" if st.get("added") else "")
             + (f", 실패 {st['failed']}장" if st.get("failed") else "")]
    for e in (st.get("errors") or [])[:5]:
        lines.append(f"   ⚠ {e}")
    if st.get("unmatched"):
        lines.append(f"   ⚠ 어느 매물인지 못 찾은 사진 폴더 {len(st['unmatched'])}곳: " + ", ".join(st["unmatched"][:5]))
    return lines
