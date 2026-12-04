"""사무소 정보 (관리자 화면에서 입력): 대표 공인중개사 성명 · 중개사무소 등록번호 · 개인정보 보유 기간.

- 인터넷에 매물을 보여 주면 공인중개사법의 '중개대상물 표시·광고' 가 되어 사무소 명칭·소재지·연락처·등록번호·
  대표자 성명을 표시해야 함 -> 화면 아래 사무소 안내에 함께 나옴 (값을 넣기 전에는 그 줄만 안 보임)
- 사무소 이름은 여기서 바꾸지 않음 (web/app.py 의 OFFICE_INFO['name'] - 사장님 지시로만 바꿈)
- 매물 접수(이름·전화번호·문의)는 보유 기간이 지나면 자동으로 지움 (개인정보 처리방침에 적은 대로)
값은 DB 옆 office_profile.json 에 저장 (GitHub 에 올라가지 않는 data 폴더).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT = {"ceo": "", "reg_no": "", "retention_months": 12}
MAX_MONTHS = 60


def path_for(db_path) -> Path:
    return Path(db_path).with_name("office_profile.json")


def load(db_path) -> dict[str, Any]:
    out = dict(DEFAULT)
    try:
        saved = json.loads(path_for(db_path).read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            out.update({k: saved[k] for k in DEFAULT if k in saved})
    except (OSError, ValueError):
        pass
    try:
        out["retention_months"] = min(max(int(out["retention_months"]), 1), MAX_MONTHS)
    except (TypeError, ValueError):
        out["retention_months"] = DEFAULT["retention_months"]
    return out


def save(db_path, ceo: str, reg_no: str, retention_months: str) -> dict[str, Any]:
    ceo, reg_no = (ceo or "").strip(), (reg_no or "").strip()
    if ceo and not re.fullmatch(r"[가-힣A-Za-z ·]{2,20}", ceo):
        raise ValueError("대표 공인중개사 성명은 한글·영문 2~20자로 적어 주세요.")
    if reg_no and not re.fullmatch(r"[0-9가-힣A-Za-z\-–— ()]{4,40}", reg_no):
        raise ValueError("등록번호 형식을 확인해 주세요 (예: 43770-2020-00012).")
    try:
        months = int(retention_months)
    except (TypeError, ValueError):
        raise ValueError("보유 기간은 개월 수(숫자)로 적어 주세요.") from None
    if not 1 <= months <= MAX_MONTHS:
        raise ValueError(f"보유 기간은 1~{MAX_MONTHS}개월 사이로 정해 주세요.")
    data = {"ceo": ceo, "reg_no": reg_no, "retention_months": months}
    p = path_for(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def purge_expired_inquiries(conn, months: int, now: datetime | None = None) -> int:
    """보유 기간(접수일로부터 N개월)이 지난 매물 접수를 지움. 지운 건수."""
    from . import inquiries

    inquiries.ensure_table(conn)
    cutoff = ((now or datetime.now()) - timedelta(days=int(months) * 30)).isoformat(timespec="seconds")
    cur = conn.execute("DELETE FROM inquiries WHERE created < ?", (cutoff,))
    conn.commit()
    return cur.rowcount or 0
