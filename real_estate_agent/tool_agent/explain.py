"""AI 상담 답의 매물 카드마다 '추천 이유' + 가장 추천하는 매물(⭐ AI 추천).

한 건씩 보는 화면(추천 결과)이 매물마다 설명을 붙이듯, AI 상담에서도 고른 매물마다 왜 권하는지 1~2문장으로 씀.
- AI(GPT/Claude) 를 쓸 수 있으면: 손님 질문 + 매물 정보(손님 화면에 보이는 것만: 지번·연락처 없음)로 AI 가 씀
- AI 를 쓸 수 없거나 하루 상한을 넘으면: 추천 점수의 이유(희망 지역 일치, 예산 내 …)로 규칙 기반 문장
AI 가 주어진 매물이 아닌 id 를 쓰거나, 정보에 없는 말을 지어내지 않도록 id 를 검사하고 길이를 자름.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

log = logging.getLogger(__name__)

CARDS_SYSTEM = """당신은 충북 음성의 토지·공장 공인중개사무소 상담 보조 AI 입니다.
손님 질문과, 상담 중 찾아 보여 드린 매물들의 정보(JSON)를 받습니다.
1) 매물마다 손님 질문에 비추어 '왜 이 매물을 권하는지' 1~2문장 (손님 조건과 맞는 점을 먼저, 확인이 필요한 점은 솔직하게).
2) 그중 손님에게 가장 권하는 매물 하나와 그 이유 한 문장.
규칙
- 주어진 매물 정보에 있는 사실만 쓰세요. 개발 호재·시세·주변 시설처럼 정보에 없는 내용을 지어내지 마세요.
- 정보로 확인할 수 없는 조건(예: 채광)은 '현장에서 확인이 필요합니다' 처럼 솔직하게 쓰세요.
- 가격·면적은 정보에 적힌 그대로 쓰세요. 소유자·연락처 같은 개인정보는 쓰지 마세요.
- 반드시 아래 JSON 하나만 출력: {"best": "<매물 id>", "best_reason": "...", "reasons": {"<매물 id>": "...", ...}}
- id 는 주어진 매물의 "id" 값만 쓰세요."""

MAX_REASON = 220


def _rule_reason(s) -> str:
    """추천 점수의 이유로 만든 문장 (AI 없이)."""
    good = [r for r in (s.reasons or [])[:3]]
    check = [p for p in (s.penalties or [])[:1]]
    text = " · ".join(good) if good else "말씀하신 조건과 대체로 맞는 매물입니다"
    if check:
        text += f" (확인 필요: {check[0]})"
    return text


def card_reasons(agent, question: str, listings: list, req=None) -> dict[str, Any]:
    """{'reasons': {실제 매물 id: 문장}, 'best': 실제 매물 id 또는 '', 'best_reason': 문장, 'by': 'ai'|'rule'}"""
    from ..recommender import RecommendOptions, score_listing
    from ..requirement_parser import RequirementParser
    from .tools import brief, tool_id

    if not listings:
        return {"reasons": {}, "best": "", "best_reason": "", "by": ""}
    if req is None:
        req = RequirementParser(None, agent.known_regions(), [l.address for l in agent.listings()]).parse(question)
    scored = {l.listing_id: score_listing(l, req, RecommendOptions()) for l in listings}
    by_tool = {tool_id(l): l.listing_id for l in listings}
    rule = {lid: _rule_reason(s) for lid, s in scored.items()}
    best_rule = max(scored, key=lambda k: scored[k].score)

    llm = getattr(agent, "llm", None)
    if llm is not None and getattr(llm, "available", False):
        info = [brief(l, scored[l.listing_id]) for l in listings]
        try:
            data = llm.complete_json(CARDS_SYSTEM,
                                     f"손님 질문: {question}\n이해한 조건: {req.describe()}\n\n매물:\n"
                                     f"{json.dumps(info, ensure_ascii=False)}", max_tokens=1200)
            reasons = {}
            for key, text in (data.get("reasons") or {}).items():
                lid = by_tool.get(str(key).strip())
                if lid and isinstance(text, str) and text.strip():
                    reasons[lid] = text.strip()[:MAX_REASON]
            if reasons:
                best = by_tool.get(str(data.get("best") or "").strip(), "")
                best_reason = str(data.get("best_reason") or "").strip()[:MAX_REASON] if best else ""
                for lid in rule:  # AI 가 빠뜨린 매물은 규칙 문장으로
                    reasons.setdefault(lid, rule[lid])
                return {"reasons": reasons, "best": best, "best_reason": best_reason, "by": "ai"}
        except Exception as e:  # noqa: BLE001 - AI 실패는 규칙 문장으로 (답변은 이미 나왔으므로 멈추지 않음)
            log.info("매물 추천 이유(AI) 실패, 규칙 기반으로: %s", e)
    return {"reasons": rule, "best": best_rule if len(listings) > 1 else "", "best_reason": "", "by": "rule"}


def reasons_for_turn(agent, question: str, listing_ids: list[str], ctx=None) -> Optional[dict[str, Any]]:
    """AI 상담 한 번의 답(매물 카드들)에 붙일 추천 이유. 매물이 없으면 None."""
    lookup = {l.listing_id: l for l in agent.listings()}
    listings = [lookup[i] for i in listing_ids if i in lookup]
    if not listings:
        return None
    req = None
    if ctx is not None and getattr(ctx, "last_search", None):
        try:
            from .tools import requirement_from_args

            req = requirement_from_args(agent, dict(ctx.last_search))  # 상담 중 실제로 검색한 조건
        except Exception:  # noqa: BLE001
            req = None
    return card_reasons(agent, question, listings, req)
