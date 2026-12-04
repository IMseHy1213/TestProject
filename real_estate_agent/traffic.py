"""유입 현황: 손님이 어디서 들어와(유입 경로) 무엇을 봤는지(많이 본 매물) · 날짜별 조회.

개인정보를 남기지 않음
- IP 주소를 저장하지 않음. 방문자는 '날마다 바뀌는 열쇠'로 만든 되돌릴 수 없는 코드로만 셈 (같은 날 같은 브라우저 = 1명)
- 관리자·검색 로봇·사진/그림 파일 요청은 세지 않음
- 400일이 지난 기록은 지움
유입 경로: QR 코드(?src=qr) · 링크 공유(?src=share) · 네이버 블로그 · 네이버 검색 · 구글 · 다음 · 카카오톡 · 다른 사이트 · 직접(주소 입력·즐겨찾기)
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta
from typing import Optional
from urllib.parse import urlparse

SCHEMA = """
CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    day TEXT NOT NULL,
    page TEXT NOT NULL,
    listing TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    visitor TEXT NOT NULL,
    device TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_visits_day ON visits(day);
"""
KEEP_DAYS = 400
PAGES = {"index": "첫 화면", "browse": "매물 목록", "phone_listing": "매물 상세", "phone_share": "공유 매물",
         "result": "추천 결과(한 건씩)", "agent_page": "AI 상담"}
_BOT = re.compile(r"bot|crawl|spider|slurp|preview|monitor|curl|wget|python-requests|headless", re.I)
SOURCES = {"qr": "QR 코드", "share": "링크 공유", "blog": "네이버 블로그"}


def ensure_table(conn) -> None:
    conn.executescript(SCHEMA)


def source_of(referrer: str, src: str, own_host: str) -> str:
    if src in SOURCES:
        return SOURCES[src]
    host = (urlparse(referrer or "").hostname or "").lower()
    if not host:
        return "직접"
    if own_host and host == own_host.split(":")[0].lower():
        return "사이트 안 이동"
    if "blog.naver.com" in host:
        return "네이버 블로그"
    if "naver.com" in host:
        return "네이버 검색" if "search" in host else "네이버"
    if "google." in host:
        return "구글"
    if "daum.net" in host:
        return "다음"
    if "kakao" in host:
        return "카카오톡"
    return "다른 사이트"


def visitor_code(secret: str, visitor_id: str, day: str) -> str:
    return hashlib.sha256(f"{secret}|{day}|{visitor_id}".encode("utf-8")).hexdigest()[:16]


def is_bot(user_agent: str) -> bool:
    return not user_agent or bool(_BOT.search(user_agent))


def record(conn, page: str, listing: str, referrer: str, src: str, own_host: str, visitor_id: str, secret: str,
           user_agent: str, now: Optional[datetime] = None) -> bool:
    if is_bot(user_agent):
        return False
    now = now or datetime.now()
    day = now.strftime("%Y-%m-%d")
    device = "휴대폰" if re.search(r"Mobi|Android|iPhone", user_agent or "") else "PC"
    ensure_table(conn)
    conn.execute("INSERT INTO visits (ts, day, page, listing, source, visitor, device) VALUES (?,?,?,?,?,?,?)",
                 (now.isoformat(timespec="seconds"), day, page, (listing or "")[:40],
                  source_of(referrer, src, own_host), visitor_code(secret, visitor_id, day), device))
    if now.minute == 0 and now.second < 5:  # 가끔 오래된 기록 정리
        conn.execute("DELETE FROM visits WHERE day < ?", ((now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d"),))
    conn.commit()
    return True


def report(conn, days: int = 30, today: Optional[date] = None) -> dict:
    ensure_table(conn)
    today = today or date.today()
    start = today - timedelta(days=days - 1)
    prev_start = start - timedelta(days=days)
    args = (start.isoformat(), today.isoformat())
    q = lambda sql, a=args: conn.execute(sql, a).fetchall()  # noqa: E731
    views = q("SELECT COUNT(*) FROM visits WHERE day BETWEEN ? AND ?")[0][0]
    prev = conn.execute("SELECT COUNT(*) FROM visits WHERE day BETWEEN ? AND ?",
                        (prev_start.isoformat(), (start - timedelta(days=1)).isoformat())).fetchone()[0]
    visitors = q("SELECT COUNT(DISTINCT day || visitor) FROM visits WHERE day BETWEEN ? AND ?")[0][0]
    sources = q("SELECT source, COUNT(*) FROM visits WHERE day BETWEEN ? AND ? AND source != '사이트 안 이동' "
                "GROUP BY source ORDER BY COUNT(*) DESC")
    entries = sum(n for _, n in sources)
    per_day = dict(q("SELECT day, COUNT(*) FROM visits WHERE day BETWEEN ? AND ? GROUP BY day"))
    daily = [((start + timedelta(days=i)).isoformat(), per_day.get((start + timedelta(days=i)).isoformat(), 0))
             for i in range(days)]
    listings = q("SELECT listing, COUNT(*), COUNT(DISTINCT day || visitor) FROM visits WHERE day BETWEEN ? AND ? "
                 "AND listing != '' GROUP BY listing ORDER BY COUNT(*) DESC LIMIT 10")
    top_src = {}
    for lst, src, n in q("SELECT listing, source, COUNT(*) FROM visits WHERE day BETWEEN ? AND ? AND listing != '' "
                         "AND source != '사이트 안 이동' GROUP BY listing, source ORDER BY COUNT(*) DESC"):
        top_src.setdefault(lst, src)
    listings_out = [{"no": no, "views": n, "visitors": v, "source": top_src.get(no, "")} for no, n, v in listings]
    pages = q("SELECT page, COUNT(*) FROM visits WHERE day BETWEEN ? AND ? GROUP BY page ORDER BY COUNT(*) DESC")
    devices = dict(q("SELECT device, COUNT(*) FROM visits WHERE day BETWEEN ? AND ? GROUP BY device"))
    for r in listings_out:
        r["source"] = r["source"] or "사이트 안 이동"  # 목록·추천에서 눌러 들어옴
    return {"days": days, "start": start.isoformat(), "end": today.isoformat(), "views": views, "prev_views": prev,
            "change": (round((views - prev) / prev * 100) if prev else None), "visitors": visitors,
            "sources": [{"name": s, "count": n, "pct": round(n / entries * 100) if entries else 0} for s, n in sources],
            "top_source": sources[0][0] if sources else "",
            "daily": daily, "max_daily": max([n for _, n in daily] + [1]),
            "listings": listings_out,
            "pages": [{"name": PAGES.get(p, p), "count": n} for p, n in pages],
            "devices": devices,
            "today": per_day.get(today.isoformat(), 0)}


# ---------------------------------------------------------------------- ♡ 관심 / ✕ 별로예요 통계
REACTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS listing_reactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    day TEXT NOT NULL,
    listing TEXT NOT NULL,
    action TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    visitor TEXT NOT NULL,
    place TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reactions_day ON listing_reactions(day);
"""
PLACES = {"detail": "매물 상세", "agent": "AI 상담"}


def ensure_reactions(conn) -> None:
    conn.executescript(REACTION_SCHEMA)


def react(conn, listing: str, action: str, reason: str, visitor_id: str, secret: str, place: str,
          now: Optional[datetime] = None) -> None:
    """손님 한 명이 한 매물에 남긴 반응 (같은 손님이 다시 누르면 마지막 것으로 바뀜). 개인정보 없이 코드로만."""
    if action not in {"like", "reject"} or not listing:
        return
    now = now or datetime.now()
    ensure_reactions(conn)
    who = hashlib.sha256(f"{secret}|reaction|{visitor_id}".encode("utf-8")).hexdigest()[:16]
    conn.execute("DELETE FROM listing_reactions WHERE listing=? AND visitor=?", (listing[:40], who))
    conn.execute("INSERT INTO listing_reactions (ts, day, listing, action, reason, visitor, place) VALUES (?,?,?,?,?,?,?)",
                 (now.isoformat(timespec="seconds"), now.strftime("%Y-%m-%d"), listing[:40], action,
                  (reason or "")[:40], who, place if place in PLACES else "detail"))
    conn.commit()


def my_reaction(conn, listing: str, visitor_id: str, secret: str) -> Optional[dict]:
    ensure_reactions(conn)
    who = hashlib.sha256(f"{secret}|reaction|{visitor_id}".encode("utf-8")).hexdigest()[:16]
    row = conn.execute("SELECT action, reason FROM listing_reactions WHERE listing=? AND visitor=?",
                       (listing, who)).fetchone()
    return {"action": row[0], "reason": row[1]} if row else None


def reaction_report(conn, days: int = 30, today: Optional[date] = None) -> dict:
    ensure_reactions(conn)
    today = today or date.today()
    args = ((today - timedelta(days=days - 1)).isoformat(), today.isoformat())
    rows = conn.execute("SELECT listing, action, reason, place FROM listing_reactions WHERE day BETWEEN ? AND ?",
                        args).fetchall()
    per: dict[str, dict] = {}
    reasons: dict[str, int] = {}
    for listing, action, reason, place in rows:
        r = per.setdefault(listing, {"no": listing, "like": 0, "reject": 0, "reasons": {}, "places": set()})
        r[action] += 1
        r["places"].add(PLACES.get(place, place))
        if action == "reject" and reason:
            r["reasons"][reason] = r["reasons"].get(reason, 0) + 1
            reasons[reason] = reasons.get(reason, 0) + 1
    items = sorted(per.values(), key=lambda r: (-(r["like"] + r["reject"]), -r["like"]))[:15]
    for r in items:
        r["top_reasons"] = " · ".join(f"{k} {v}" for k, v in sorted(r["reasons"].items(), key=lambda kv: -kv[1])[:3])
        r["places"] = " · ".join(sorted(r["places"]))
    return {"likes": sum(r["like"] for r in per.values()), "rejects": sum(r["reject"] for r in per.values()),
            "items": items, "reasons": sorted(reasons.items(), key=lambda kv: -kv[1])[:6]}
