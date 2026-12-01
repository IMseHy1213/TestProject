"""관리자 '연결 상태' 칸의 [지금 연결 확인]: 이 PC 에서 AI 서버까지 인터넷이 닿는지 + AI 에 실제로 한 번 물어봄.

- 인터넷 확인은 각 AI 서버 주소(예: openrouter.ai)의 443번(HTTPS) 포트에 연결만 해 보고 바로 끊습니다 (키를 보내지 않음).
- AI 확인은 'python main.py llm-check' 와 같이 GPT·Claude 에 짧은 질문을 한 번씩 보냅니다 (AI 사용량이 아주 조금 듦).
"""

from __future__ import annotations

import socket
import time
from typing import Any
from urllib.parse import urlparse


def tcp_check(host: str, port: int = 443, timeout: float = 4.0) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except socket.gaierror:
        return {"host": host, "ok": False, "error": "주소를 찾지 못함 (인터넷 연결 또는 DNS 확인)"}
    except (socket.timeout, TimeoutError):
        return {"host": host, "ok": False, "error": "응답 없음 (방화벽 또는 인터넷 연결 확인)"}
    except OSError as e:
        return {"host": host, "ok": False, "error": f"연결 실패 ({e.__class__.__name__})"}
    return {"host": host, "ok": True, "ms": round((time.perf_counter() - started) * 1000)}


def ai_hosts(router) -> list[tuple[str, str]]:
    """(표시 이름, 서버 주소) - 설정된 AI 가 실제로 보내는 곳."""
    out: list[tuple[str, str]] = []
    for c in list(router.clients):
        if c.name == "anthropic":
            out.append(("Claude", "api.anthropic.com"))
        else:
            base = getattr(c, "base_url", "") or "https://api.openai.com/v1"
            out.append(("GPT" + (" (OpenRouter)" if getattr(c, "via", "") == "openrouter" else ""),
                        urlparse(base).hostname or "api.openai.com"))
    if not out:  # AI 가 하나도 설정되지 않았으면 인터넷만 확인
        out.append(("인터넷", "openrouter.ai"))
    return list(dict.fromkeys(out))


def run_check(agent) -> dict[str, Any]:
    nets = [{"label": label, **tcp_check(host)} for label, host in ai_hosts(agent.llm)]
    ai = [{"ok": ok, "text": text} for ok, text in agent.test_llm_each()] if agent.llm.clients else []
    return {"at": time.strftime("%H:%M:%S"), "net": nets, "ai": ai}
