"""와이파이 밖(인터넷)에서 접속할 때: 터널(Cloudflare Tunnel · Tailscale Funnel) 뒤에서 안전하게 동작.

터널 프로그램은 이 PC 안에서 돌기 때문에, 인터넷 손님의 요청도 이 프로그램에는 '이 PC(127.0.0.1)' 에서 온 것처럼 보임.
그대로 두면 '이 PC 에서만' 허용하던 것(처음 관리자 비밀번호 정하기, /metrics)이 인터넷에 열리고,
손님마다 세던 횟수 제한(매물 접수 10분 3건, 로그인 실패)이 모든 손님에게 하나로 묶임.

TunnelFix: 바로 앞 연결이 이 PC(터널)이고 터널이 붙이는 머리글(X-Forwarded-For · CF-Connecting-IP · X-Forwarded-Proto ·
X-Forwarded-Host)이 있거나, 공개 주소(REA_PUBLIC_URL)의 이름으로 들어온 요청만 '인터넷에서 온 요청' 으로 표시하고,
진짜 손님 주소·https 여부·공개 주소를 넣어 줌. 와이파이의 다른 기기는 바로 앞 주소가 192.168.x.x 라서 머리글을 꾸며도 무시됨.
"""

from __future__ import annotations

import ipaddress
from typing import Optional
from urllib.parse import urlparse

LOOPBACK = {"127.0.0.1", "::1"}
VIA_INTERNET = "rea.via_internet"


def _ip(value: str) -> Optional[str]:
    value = (value or "").strip()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


class TunnelFix:
    def __init__(self, app, public_url: str = ""):
        self.app = app
        self.public_host = (urlparse(public_url).hostname or "").lower() if public_url else ""

    def __call__(self, environ, start_response):
        peer = environ.get("REMOTE_ADDR", "")
        if peer in LOOPBACK:
            cf = environ.get("HTTP_CF_CONNECTING_IP", "")
            xff = environ.get("HTTP_X_FORWARDED_FOR", "")
            proto = environ.get("HTTP_X_FORWARDED_PROTO", "").split(",")[0].strip().lower()
            fhost = environ.get("HTTP_X_FORWARDED_HOST", "").split(",")[0].strip()
            host = (fhost or environ.get("HTTP_HOST", "")).split(":")[0].lower()
            forwarded = bool(cf or xff or proto or fhost or environ.get("HTTP_CF_RAY"))
            if forwarded or (self.public_host and host == self.public_host):
                environ[VIA_INTERNET] = True
                environ["rea.peer"] = peer
                client = _ip(cf) or _ip(xff.split(",")[0])
                environ["REMOTE_ADDR"] = client or "0.0.0.0"  # 손님 주소를 모르면 '이 PC' 로 두지 않음
                if proto in {"http", "https"}:
                    environ["wsgi.url_scheme"] = proto
                elif self.public_host and host == self.public_host:
                    environ["wsgi.url_scheme"] = "https"
                if fhost:
                    environ["HTTP_HOST"] = fhost
        elif peer and _ip(peer) and not ipaddress.ip_address(peer).is_private:
            environ[VIA_INTERNET] = True  # 공유기 포트 포워딩 등으로 바로 들어온 인터넷 손님
        return self.app(environ, start_response)


def via_internet(request) -> bool:
    return bool(request.environ.get(VIA_INTERNET))


def is_this_pc(request) -> bool:
    """이 PC 에서 직접 연 브라우저인지 (터널을 거친 인터넷 손님은 아님)."""
    return request.remote_addr in LOOPBACK and not via_internet(request)
