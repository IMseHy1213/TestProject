"""매물 사진 (관리자가 올림) + 손님에게 지도로 보여 줄 범위.

사진
- 관리자 매물 수정 화면에서 여러 장을 올림 -> 손님 매물 상세·목록·추천 카드에 보임
- 올릴 때 다시 저장: 긴 변 1600px, 작은 그림(목록용) 480px, JPEG.
  사진 속 위치 정보(GPS)·촬영 정보(EXIF)는 지움 -> 사진으로 정확한 지번이 드러나지 않게
- 그림 파일인지 내용으로 확인 (JPEG·PNG·WEBP 만, 장당 15MB, 매물당 20장까지)
- 파일은 data/listing_photos/ (GitHub 에 올라가지 않음), 매물 열쇠 = 손님에게 보이는 매물번호

지도
- 기본: 손님 화면은 지금처럼 시/군까지만 (지번·읍면리 숨김) -> 지도도 보여 주지 않음
- 관리자가 매물마다 '읍·면·리까지 지도 공개' 를 켜면 그 동네(지번 없이)를 지도에서 볼 수 있음
"""

from __future__ import annotations

import hashlib
import io
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote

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
CREATE TABLE IF NOT EXISTS listing_map (
    key TEXT PRIMARY KEY,
    show_area INTEGER NOT NULL DEFAULT 0
);
"""


def ensure_tables(conn) -> None:
    conn.executescript(SCHEMA)


def listing_key(listing) -> str:
    from .agent import public_office_no

    return public_office_no(listing.office_no) or listing.listing_id


def photo_dir(db_path) -> Path:
    return Path(db_path).with_name("listing_photos")


def _folder(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def add_photo(conn, db_path, key: str, data: bytes) -> str:
    """사진 한 장 저장 -> 파일 이름. 그림이 아니거나 너무 크면 ValueError."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not data:
        raise ValueError("빈 파일입니다.")
    if len(data) > MAX_BYTES:
        raise ValueError("사진이 너무 큽니다 (한 장 15MB 까지).")
    ensure_tables(conn)
    if conn.execute("SELECT COUNT(*) FROM listing_photos WHERE key=?", (key,)).fetchone()[0] >= MAX_PER_LISTING:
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
    conn.execute("INSERT INTO listing_photos (key, file, created) VALUES (?,?,?)",
                 (key, name, datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    return name


def photos(conn, key: str) -> list[dict]:
    ensure_tables(conn)
    rows = conn.execute("SELECT id, file FROM listing_photos WHERE key=? ORDER BY id", (key,)).fetchall()
    return [{"id": r[0], "file": r[1], "folder": _folder(key)} for r in rows]


def first_photos(conn) -> dict[str, dict]:
    """매물 열쇠 -> 대표(첫) 사진 (목록·카드용)."""
    ensure_tables(conn)
    out: dict[str, dict] = {}
    for key, pid, file in conn.execute("SELECT key, id, file FROM listing_photos ORDER BY id"):
        out.setdefault(key, {"id": pid, "file": file, "folder": _folder(key)})
    return out


def delete_photo(conn, db_path, photo_id: int) -> bool:
    ensure_tables(conn)
    row = conn.execute("SELECT key, file FROM listing_photos WHERE id=?", (photo_id,)).fetchone()
    if not row:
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


# ---------------------------------------------------------------------- 지도 공개 범위
def show_area(conn, key: str) -> bool:
    ensure_tables(conn)
    row = conn.execute("SELECT show_area FROM listing_map WHERE key=?", (key,)).fetchone()
    return bool(row and row[0])


def set_show_area(conn, key: str, on: bool) -> None:
    ensure_tables(conn)
    conn.execute("INSERT INTO listing_map (key, show_area) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET show_area=excluded.show_area",
                 (key, 1 if on else 0))
    conn.commit()


_AREA_END = re.compile(r".+(?:도|시|군|구|읍|면|동|리|가)$")
_SIDO_SHORT = {"서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북", "충남",
               "전북", "전남", "경북", "경남", "제주"}


def area_address(address: str) -> str:
    """지번 없이 동네까지: '충청북도 음성군 대소면 오류리 55' -> '충청북도 음성군 대소면 오류리'."""
    out = []
    for tok in (address or "").split():
        if tok in _SIDO_SHORT:
            out.append(tok)
            continue
        if re.search(r"\d", tok) or tok.startswith("산") and len(tok) <= 2 or not _AREA_END.fullmatch(tok):
            break
        out.append(tok)
    return " ".join(out)


def map_links(query: str) -> dict[str, str]:
    q = quote(query)
    return {"naver": f"https://map.naver.com/p/search/{q}", "kakao": f"https://map.kakao.com/?q={q}"}
