"""OpenAI (GPT) 클라이언트.

API 키: 환경변수 OPENAI_API_KEY  (.env 파일에 넣으세요. 코드나 GitHub 에는 절대 넣지 마세요)
모델  : 환경변수 OPENAI_MODEL (기본 gpt-6-luna-20260922)

- OpenRouter 키(sk-or-…)면 OpenRouter(https://openrouter.ai/api/v1) 로 보냄. OpenAI 서버에 보내면
  'API 키가 올바르지 않습니다'(401) 가 남. OpenRouter 는 Chat Completions 형식, 모델 이름은 'openai/gpt-…'.
  다른 OpenAI 호환 서버는 OPENAI_BASE_URL 로 주소를 지정.
- 지정한 모델 이름이 계정에 없으면, 계정에서 쓸 수 있는 GPT 모델 목록을 조회해 가장 알맞은 것을
  자동으로 고르고 화면/로그에 알려줍니다. (`python main.py llm-check` 로 미리 확인 가능)
- GPT-5 계열은 답을 쓰기 전에 내부 추론에 토큰을 쓰므로, 출력 토큰 한도를 넉넉히 잡고
  추론 강도는 낮게(low) 요청합니다. 추론 옵션을 지원하지 않는 모델이면 옵션 없이 다시 요청합니다.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

from .base import LLMClient, LLMUnavailable, ToolCall, ToolTurn, extract_json, parse_arguments, record_usage

log = logging.getLogger(__name__)

# 출력 토큰 한도 = 답변 길이 + 추론 여유.
# OpenAI 는 요청한 한도만큼을 '분당 토큰 한도(TPM)' 에서 미리 떼어 두므로 너무 크게 잡으면
# 버튼을 몇 번만 빨리 눌러도 한도 초과(429)가 납니다. 그래서 작게 잡고, 답이 잘리면 그때만 늘려 다시 요청.
REASONING_ALLOWANCE = 1000
MIN_OUTPUT_TOKENS = 1500
MAX_OUTPUT_TOKENS = 8000
RATE_LIMIT_WAIT = 30      # 429 응답에 기다릴 시간 안내가 없을 때
QUOTA_WAIT = 600          # 크레딧 부족: 금방 풀리지 않으므로 10분 쉼


def _retry_after(e: Exception, default: float) -> float:
    """429 응답 헤더(retry-after / x-ratelimit-reset-*)에 적힌 대기 시간. 없으면 default."""
    headers = getattr(getattr(e, "response", None), "headers", None) or {}
    for name in ("retry-after", "x-ratelimit-reset-tokens", "x-ratelimit-reset-requests"):
        value = headers.get(name)
        if not value:
            continue
        m = re.fullmatch(r"\s*(?:(\d+)m)?\s*(\d+(?:\.\d+)?)?(ms|s)?\s*", str(value))
        if not m or not (m.group(1) or m.group(2)):
            continue
        sec = int(m.group(1) or 0) * 60 + float(m.group(2) or 0) / (1000 if m.group(3) == "ms" else 1)
        return min(max(sec, 3.0), 120.0)
    return default


def _is_quota_error(e: Exception) -> bool:
    code = getattr(e, "code", None) or ""
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        inner = body.get("error") if isinstance(body.get("error"), dict) else body
        code = code or inner.get("code") or ""
    return code == "insufficient_quota" or "insufficient_quota" in str(e) or "exceeded your current quota" in str(e)


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def endpoint() -> tuple[str, str]:
    """(보낼 주소, 종류: 'openai' / 'openrouter' / 'compatible'). 주소가 '' 이면 OpenAI 기본 주소."""
    import os

    base = os.getenv("OPENAI_BASE_URL", "").strip().rstrip("/")
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not base and key.startswith("sk-or-"):  # OpenRouter 키 -> OpenRouter 로 (OpenAI 로 보내면 401)
        base = OPENROUTER_BASE_URL
    if not base:
        return "", "openai"
    return base, ("openrouter" if "openrouter.ai" in base else "compatible")


def openrouter_model(model: str) -> str:
    """OpenRouter 모델 이름은 '제공사/모델' ('gpt-6-luna-20260922' -> 'openai/gpt-6-luna-20260922')."""
    model = model.strip()
    if "/" in model or not model:
        return model
    prefix = "anthropic/" if model.startswith("claude") else "google/" if model.startswith("gemini") else "openai/"
    return prefix + model


def pick_model(available: list[str], wanted: str) -> Optional[str]:
    """계정에서 쓸 수 있는 모델 중 wanted 와 가장 가까운 채팅용 GPT 모델을 고름."""
    short = lambda m: m.split("/")[-1]  # OpenRouter: 'openai/gpt-5' -> 'gpt-5'
    chat = [m for m in available if short(m).startswith("gpt-")
            and not re.search(r"(audio|realtime|transcribe|tts|image|search|embedding|instruct)", m)]
    if not chat:
        return None
    if wanted in chat:
        return wanted
    same = [m for m in chat if short(m) == short(wanted)]
    if same:
        return same[0]
    wanted_l = short(wanted).lower()
    # 1) 'luna' 처럼 이름 일부가 같은 모델
    for token in re.split(r"[-_.\s]+", wanted_l):
        if token and not token.isdigit() and token not in {"gpt"}:
            hits = [m for m in chat if token in m.lower()]
            if hits:
                return sorted(hits, key=_version_key, reverse=True)[0]
    # 2) 가장 최신 버전 (날짜가 붙은 스냅샷·mini/nano 보다 기본 모델 우선)
    base = [m for m in chat if not re.search(r"(mini|nano|\d{4}-\d{2}-\d{2})", m)] or chat
    return sorted(base, key=_version_key, reverse=True)[0]


def _version_key(model: str) -> tuple:
    nums = [int(n) for n in re.findall(r"\d+", model.split("-20")[0])][:3]
    return tuple(nums + [0] * (3 - len(nums))) + (-len(model),)


class OpenAILLM(LLMClient):
    name = "openai"

    def __init__(self, model: str, client: Any = None):
        """openai 패키지는 무거워서(불러오는 데 1~3초) 키가 있을 때만, 처음 쓸 때(또는 뒤에서 미리) 불러옴."""
        import importlib.util
        import os
        import threading

        if client is None:
            if importlib.util.find_spec("openai") is None:
                raise LLMUnavailable("openai 패키지가 없습니다 (pip install openai)")
            if not os.getenv("OPENAI_API_KEY"):
                raise LLMUnavailable("OPENAI_API_KEY 가 설정되지 않았습니다 (.env 확인)", permanent=True)
        self._client = client
        self._sdk = None
        self._load_lock = threading.Lock()
        self.base_url, self.via = endpoint() if client is None else ("", "openai")
        if self.via == "openrouter":
            model = openrouter_model(model)
        self.chat_api = self.via != "openai"  # OpenRouter·호환 서버는 Chat Completions
        self.model = model
        self.requested_model = model
        self._use_reasoning = True
        self._model_resolved = False

    # ------------------------------------------------------------------ 패키지는 필요할 때 불러옴
    @property
    def _openai(self):
        if self._sdk is None:
            with self._load_lock:
                if self._sdk is None:
                    import openai

                    self._sdk = openai
        return self._sdk

    @property
    def client(self):
        if self._client is None:
            sdk = self._openai
            with self._load_lock:
                if self._client is None:
                    kwargs: dict[str, Any] = {"timeout": 90.0, "max_retries": 1}
                    if self.base_url:
                        kwargs["base_url"] = self.base_url
                    if self.via == "openrouter":  # 선택 항목: OpenRouter 사용 기록에 보이는 앱 이름
                        kwargs["default_headers"] = {"HTTP-Referer": "http://localhost:8000",
                                                     "X-Title": "Real Estate Recommendation Agent"}
                    try:
                        self._client = sdk.OpenAI(**kwargs)
                    except Exception as e:  # 키가 잘못된 형식 등
                        raise LLMUnavailable(f"OpenAI 클라이언트 생성 실패: {e}", permanent=True) from e
        return self._client

    @client.setter
    def client(self, value) -> None:
        self._client = value

    def warm_up(self) -> None:
        """웹 화면을 먼저 띄우고 뒤에서 미리 불러 둠 (첫 질문이 느리지 않게)."""
        self.client  # noqa: B018

    # ------------------------------------------------------------------ 공개 API
    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str:
        return self._call(system, user, max_tokens, json_mode=False)

    def complete_json(self, system: str, user: str, max_tokens: int = 2000) -> dict[str, Any]:
        text = self._call(system + "\n\n반드시 JSON 객체 하나만 출력하세요.", user, max_tokens, json_mode=True)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return extract_json(text)

    def available_models(self) -> list[str]:
        return sorted(m.id for m in self.client.models.list())

    # ------------------------------------------------------------------ 도구 호출 (Function calling)
    def tool_step(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int = 1500) -> ToolTurn:
        if self.chat_api:
            chat = [{"role": "system", "content": system}] + to_chat_messages(messages)
            params = {"messages": chat, "max_tokens": min(max(max_tokens + REASONING_ALLOWANCE, MIN_OUTPUT_TOKENS),
                                                          MAX_OUTPUT_TOKENS)}
            if tools:
                params["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                                     "parameters": t["parameters"]}} for t in tools]
            return from_chat_response(self._chat_request(params, json_mode=False))
        params: dict[str, Any] = {
            "instructions": system,
            "input": to_openai_input(messages),
            "max_output_tokens": min(max(max_tokens + REASONING_ALLOWANCE, MIN_OUTPUT_TOKENS), MAX_OUTPUT_TOKENS),
        }
        if tools:
            params["tools"] = [{"type": "function", "name": t["name"], "description": t["description"],
                                "parameters": t["parameters"]} for t in tools]
        resp = self._request(params, json_mode=False)
        return from_openai_response(resp)

    # ------------------------------------------------------------------ 내부
    def _call(self, system: str, user: str, max_tokens: int, json_mode: bool) -> str:
        if self.chat_api:
            params = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                      "max_tokens": min(max(max_tokens + REASONING_ALLOWANCE, MIN_OUTPUT_TOKENS), MAX_OUTPUT_TOKENS)}
            resp = self._chat_request(params, json_mode)
            text = _chat_text(resp)
            if not text.strip():
                raise LLMUnavailable(f"{self._who()} 빈 응답")
            return text
        params: dict[str, Any] = {
            "instructions": system,
            "input": user,
            "max_output_tokens": min(max(max_tokens + REASONING_ALLOWANCE, MIN_OUTPUT_TOKENS), MAX_OUTPUT_TOKENS),
        }
        if json_mode:
            params["text"] = {"format": {"type": "json_object"}}
        resp = self._request(params, json_mode)
        text = getattr(resp, "output_text", "") or ""
        if not text.strip():
            status = getattr(resp, "status", "")
            raise LLMUnavailable(f"OpenAI 빈 응답 (status={status})")
        return text

    def _request(self, params: dict[str, Any], json_mode: bool) -> Any:
        """responses.create + 재시도/모델 교체/오류 분류 (일반 답변·도구 호출 공통)."""
        o = self._openai
        for _attempt in range(4):
            if self._use_reasoning:
                params["reasoning"] = {"effort": "low"}
            else:
                params.pop("reasoning", None)
            try:
                resp = self.client.responses.create(model=self.model, **params)
                record_usage(resp)  # v1.1: 토큰 수 (잘려서 다시 보내면 둘 다 더함)
                if _truncated(resp) and params["max_output_tokens"] < MAX_OUTPUT_TOKENS:
                    # 추론하느라 한도를 다 써서 답이 잘림 -> 이번만 한도를 늘려 다시
                    params["max_output_tokens"] = min(params["max_output_tokens"] * 2, MAX_OUTPUT_TOKENS)
                    continue
                return resp
            except o.NotFoundError as e:
                if not self._resolve_model():
                    raise LLMUnavailable(f"OpenAI 모델 '{self.model}' 을 찾을 수 없습니다 (OPENAI_MODEL 확인)",
                                         permanent=True) from e
            except o.BadRequestError as e:
                msg = str(e).lower()
                if self._use_reasoning and "reasoning" in msg and "item" not in msg:
                    self._use_reasoning = False  # 추론 옵션을 지원하지 않는 모델 (예: gpt-4.1)
                    continue
                if json_mode and ("json" in msg or "format" in msg):
                    json_mode = False
                    params.pop("text", None)
                    continue
                raise LLMUnavailable(f"OpenAI 요청 오류: {e}") from e
            except o.AuthenticationError as e:
                raise LLMUnavailable("OpenAI API 키가 올바르지 않거나 만료되었습니다", permanent=True) from e
            except o.PermissionDeniedError as e:
                raise LLMUnavailable(f"OpenAI 권한 없음 (모델 접근 권한/결제 확인): {e}", permanent=True) from e
            except o.RateLimitError as e:
                if _is_quota_error(e):
                    raise LLMUnavailable("OpenAI 크레딧(잔액) 부족 - platform.openai.com 의 Billing 에서 충전하세요",
                                         retry_after=QUOTA_WAIT, kind="quota") from e
                raise LLMUnavailable("OpenAI 분당 요청 한도 초과 (짧은 시간에 요청이 몰림)",
                                     retry_after=_retry_after(e, RATE_LIMIT_WAIT), kind="rate_limit") from e
            except o.APITimeoutError as e:  # 응답이 늦음 (APIConnectionError 의 한 종류라 먼저 처리)
                raise LLMUnavailable("OpenAI 응답 시간 초과 - 잠시 후 다시 시도합니다", retry_after=20,
                                     kind="timeout") from e
            except o.APIConnectionError as e:
                # 인터넷이 잠깐 끊긴 경우: 매번 기다리지 않도록 1분만 쉬고, 그 뒤 자동으로 다시 시도
                raise LLMUnavailable("OpenAI 서버에 연결할 수 없습니다 (인터넷/방화벽 확인)", retry_after=60,
                                     kind="connection") from e
            except o.InternalServerError as e:
                raise LLMUnavailable(f"OpenAI 서버 오류 - 잠시 후 다시 시도합니다: {e}", retry_after=20,
                                     kind="server") from e
            except o.OpenAIError as e:
                raise LLMUnavailable(f"OpenAI 호출 실패: {e}") from e
        raise LLMUnavailable("OpenAI 요청 재시도 실패")

    def _who(self) -> str:
        return "OpenRouter" if self.via == "openrouter" else "OpenAI"

    def _chat_request(self, params: dict[str, Any], json_mode: bool) -> Any:
        """chat.completions.create (OpenRouter·OpenAI 호환 서버) + 재시도/모델 교체/오류 분류."""
        o = self._openai
        for _attempt in range(4):
            if json_mode:
                params["response_format"] = {"type": "json_object"}
            else:
                params.pop("response_format", None)
            try:
                resp = self.client.chat.completions.create(model=self.model, **params)
                record_usage(resp)
                choice = (getattr(resp, "choices", None) or [None])[0]
                if choice is not None and getattr(choice, "finish_reason", "") == "length" \
                        and params["max_tokens"] < MAX_OUTPUT_TOKENS:
                    params["max_tokens"] = min(params["max_tokens"] * 2, MAX_OUTPUT_TOKENS)
                    continue
                return resp
            except o.NotFoundError as e:
                if not self._resolve_model():
                    raise LLMUnavailable(f"{self._who()} 에 모델 '{self.model}' 이 없습니다 "
                                         f"(관리자 화면 'AI 연결' 의 모델 이름 확인)", permanent=True) from e
            except o.BadRequestError as e:
                msg = str(e).lower()
                if json_mode and ("json" in msg or "response_format" in msg or "format" in msg):
                    json_mode = False
                    continue
                if ("model" in msg and ("not a valid" in msg or "not found" in msg or "invalid" in msg)) \
                        and self._resolve_model():
                    continue
                raise LLMUnavailable(f"{self._who()} 요청 오류: {e}") from e
            except o.OpenAIError as e:
                raise self._classify(e) from e
        raise LLMUnavailable(f"{self._who()} 요청 재시도 실패")

    def _classify(self, e: Exception) -> LLMUnavailable:
        """인증·권한·한도·시간 초과·연결·서버 오류 -> 화면에 보여 줄 이유."""
        o, who = self._openai, self._who()
        if isinstance(e, o.AuthenticationError):
            hint = ""
            key = __import__("os").getenv("OPENAI_API_KEY", "")
            if self.via == "openai" and key and not key.startswith("sk-"):
                hint = " - OpenAI 키 형식(sk-…)이 아닙니다. 받은 키가 맞는지 확인하세요"
            elif self.via == "openrouter":
                hint = " - openrouter.ai 의 Keys 에서 키가 살아 있는지 확인하세요"
            return LLMUnavailable(f"{who} API 키가 올바르지 않거나 만료되었습니다{hint}", permanent=True)
        if isinstance(e, o.PermissionDeniedError):
            return LLMUnavailable(f"{who} 권한 없음 (모델 접근 권한/결제 확인): {e}", permanent=True)
        if getattr(e, "status_code", None) == 402:  # OpenRouter: 크레딧 부족
            return LLMUnavailable(f"{who} 크레딧(잔액) 부족 - 충전 또는 결제 설정을 확인하세요",
                                  retry_after=QUOTA_WAIT, kind="quota")
        if isinstance(e, o.RateLimitError):
            if _is_quota_error(e):
                return LLMUnavailable(f"{who} 크레딧(잔액) 부족 - 충전 또는 결제 설정을 확인하세요",
                                      retry_after=QUOTA_WAIT, kind="quota")
            return LLMUnavailable(f"{who} 분당 요청 한도 초과 (짧은 시간에 요청이 몰림)",
                                  retry_after=_retry_after(e, RATE_LIMIT_WAIT), kind="rate_limit")
        if isinstance(e, o.APITimeoutError):
            return LLMUnavailable(f"{who} 응답 시간 초과 - 잠시 후 다시 시도합니다", retry_after=20, kind="timeout")
        if isinstance(e, o.APIConnectionError):
            return LLMUnavailable(f"{who} 서버에 연결할 수 없습니다 (인터넷/방화벽 확인)", retry_after=60,
                                  kind="connection")
        if isinstance(e, o.InternalServerError):
            return LLMUnavailable(f"{who} 서버 오류 - 잠시 후 다시 시도합니다: {e}", retry_after=20, kind="server")
        return LLMUnavailable(f"{who} 호출 실패: {e}")

    def _resolve_model(self) -> bool:
        """지정 모델이 없을 때 한 번만, 계정에서 쓸 수 있는 모델로 교체."""
        if self._model_resolved:
            return False
        self._model_resolved = True
        try:
            choice = pick_model(self.available_models(), self.requested_model)
        except Exception as e:
            log.warning("OpenAI 모델 목록 조회 실패: %s", e)
            return False
        if not choice or choice == self.model:
            return False
        log.warning("OpenAI 모델 '%s' 이 없어 '%s' 로 대신 사용합니다. (.env 의 OPENAI_MODEL 을 바꾸면 고정됩니다)",
                    self.requested_model, choice)
        self.model = choice
        return True


def _truncated(resp: Any) -> bool:
    details = getattr(resp, "incomplete_details", None)
    reason = getattr(details, "reason", None) or (details.get("reason") if isinstance(details, dict) else None)
    return getattr(resp, "status", "") == "incomplete" and reason == "max_output_tokens"


# ---------------------------------------------------------------------- 공통 대화 형식 <-> Responses API
def _dump(item: Any) -> dict:
    if isinstance(item, dict):
        return item
    if hasattr(item, "model_dump"):
        return item.model_dump(exclude_none=True)
    return {k: v for k, v in vars(item).items() if not k.startswith("_")}


def to_openai_input(messages: list[dict]) -> list[dict]:
    items: list[dict] = []
    for m in messages:
        role = m["role"]
        if role == "user":
            items.append({"role": "user", "content": m["content"]})
        elif role == "assistant":
            raw = (m.get("raw") or {}).get("openai")
            if raw:  # GPT 가 만든 응답이면 그대로 (추론 항목과 함께 돌려줘야 하는 모델이 있음)
                items.extend(raw)
                continue
            if m.get("content"):
                items.append({"role": "assistant", "content": m["content"]})
            for c in m.get("tool_calls") or []:
                items.append({"type": "function_call", "call_id": c.id, "name": c.name,
                              "arguments": json.dumps(c.arguments, ensure_ascii=False)})
        elif role == "tool":
            items.append({"type": "function_call_output", "call_id": m["call_id"], "output": m["content"]})
    return items


def from_openai_response(resp: Any) -> ToolTurn:
    output = list(getattr(resp, "output", None) or [])
    calls = []
    for item in output:
        if (getattr(item, "type", None) or (item.get("type") if isinstance(item, dict) else None)) != "function_call":
            continue
        get = (lambda k: item.get(k)) if isinstance(item, dict) else (lambda k: getattr(item, k, None))
        args, err = parse_arguments(get("arguments"))
        calls.append(ToolCall(id=get("call_id") or get("id") or f"call_{len(calls)}", name=get("name") or "",
                              arguments=args, parse_error=err))
    text = getattr(resp, "output_text", "") or ""
    if not calls and not text.strip():
        raise LLMUnavailable(f"OpenAI 빈 응답 (status={getattr(resp, 'status', '')})")
    return ToolTurn(text=text, tool_calls=calls, raw={"openai": [_dump(i) for i in output]}, provider="openai")


# ---------------------------------------------------------------------- 공통 대화 형식 <-> Chat Completions (OpenRouter)
def to_chat_messages(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for m in messages:
        role = m["role"]
        if role == "user":
            out.append({"role": "user", "content": m["content"]})
        elif role == "assistant":
            item: dict[str, Any] = {"role": "assistant", "content": m.get("content") or None}
            calls = m.get("tool_calls") or []
            if calls:
                item["tool_calls"] = [{"id": c.id, "type": "function",
                                       "function": {"name": c.name,
                                                    "arguments": json.dumps(c.arguments, ensure_ascii=False)}}
                                      for c in calls]
            if item["content"] is None and not calls:
                item["content"] = ""
            out.append(item)
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": m["call_id"], "content": m["content"]})
    return out


def _chat_text(resp: Any) -> str:
    choices = getattr(resp, "choices", None) or []
    msg = getattr(choices[0], "message", None) if choices else None
    return (getattr(msg, "content", None) or "") if msg is not None else ""


def from_chat_response(resp: Any) -> ToolTurn:
    choices = getattr(resp, "choices", None) or []
    msg = getattr(choices[0], "message", None) if choices else None
    calls = []
    for i, c in enumerate(getattr(msg, "tool_calls", None) or []):
        fn = getattr(c, "function", None)
        args, err = parse_arguments(getattr(fn, "arguments", None))
        calls.append(ToolCall(id=getattr(c, "id", None) or f"call_{i}", name=getattr(fn, "name", "") or "",
                              arguments=args, parse_error=err))
    text = _chat_text(resp)
    if not calls and not text.strip():
        raise LLMUnavailable("OpenRouter 빈 응답")
    return ToolTurn(text=text, tool_calls=calls, raw={}, provider="openai")
