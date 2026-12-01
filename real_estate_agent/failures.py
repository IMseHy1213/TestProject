"""서버·통신 장애로 매물을 찾지 못했을 때 손님에게 보여 줄 이유 (기술 용어 없이).

화면에는 "<이유> 그래서 매물을 찾지 못했습니다." 와 함께 [다시 찾으시겠습니까?] 버튼이 나옵니다.
자세한 오류(종류·위치)는 손님 화면이 아니라 서버 로그(logs/)에만 남깁니다.
"""

from __future__ import annotations

import concurrent.futures
import socket
import sqlite3

RETRY_LABEL = "다시 찾으시겠습니까?"


def failure_reason(exc: BaseException) -> str:
    """예외 -> 손님에게 보여 줄 한 문장."""
    from .llm.base import LLMUnavailable

    busy_msg = getattr(exc, "status", None) in {429, 503} and str(exc)
    if busy_msg:  # 상담이 몰림 / 너무 잦은 질문: 이미 손님용 문장
        return str(exc)
    if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc).lower():
        return "매물 저장소를 다른 작업이 쓰고 있어 잠시 막혔습니다."
    if isinstance(exc, sqlite3.Error):
        return "매물 저장소를 읽는 중에 문제가 생겼습니다."
    if isinstance(exc, (TimeoutError, socket.timeout, concurrent.futures.TimeoutError)):
        return "서버의 응답이 너무 늦어 시간이 초과되었습니다."
    if isinstance(exc, LLMUnavailable):
        return "AI 서버와의 통신이 잠시 끊겼습니다."
    if _is_network(exc):
        return "서버와의 통신이 잠시 끊겼습니다."
    return "서버에 일시적인 문제가 생겼습니다."


def _is_network(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionError, socket.gaierror)):
        return True
    name = type(exc).__module__ + "." + type(exc).__name__
    return any(k in name for k in ("requests.exceptions", "httpx.", "urllib3.exceptions")) or (
        isinstance(exc, OSError) and getattr(exc, "errno", None) in {101, 104, 110, 111, 113, 10054, 10060, 10061})


def failure_message(exc: BaseException) -> str:
    return f"{failure_reason(exc)} 그래서 매물을 찾지 못했습니다."
