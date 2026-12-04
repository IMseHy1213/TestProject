"""AI 상담: 매물 카드마다 '추천 이유' + ⭐ AI 추천 (AI 가 쓰고, 없으면 규칙 기반)."""

import json
import re
import shutil
from pathlib import Path

import pytest

from real_estate_agent.agent import RealEstateAgent
from real_estate_agent.config import Settings
from real_estate_agent.tool_agent.explain import card_reasons
from real_estate_agent.web.app import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data" / "토지"


@pytest.fixture
def agent(tmp_path):
    shutil.copytree(SAMPLE, tmp_path / "토지")
    a = RealEstateAgent(Settings(data_dir=tmp_path / "토지", db_path=tmp_path / "w.db", log_dir=tmp_path / "l",
                                 llm_providers=["rule"]))
    a.sync()
    return a


class FakeLLM:
    available = True

    def __init__(self, answer):
        self.answer, self.sent = answer, []

    def complete_json(self, system, user, max_tokens=2000, optional=False):
        self.sent.append(user)
        return self.answer(user)


def ids_in(user):
    return [x["id"] for x in json.loads(user.split("매물:\n", 1)[1])]


def test_ai_writes_reason_per_listing_and_best(agent):
    ls = [l for l in agent.customer_listings() if "음성군" in l.address][:3]

    def answer(user):
        ids = ids_in(user)
        return {"best": ids[1], "best_reason": "예산 안에서 가장 넓습니다.",
                "reasons": {ids[0]: "예산 안의 대지입니다.", ids[1]: "가장 넓습니다.", "가짜-ID": "지어낸 매물"}}

    agent.llm = FakeLLM(answer)
    out = card_reasons(agent, "음성군 채광이 좋은 2억원대 땅", ls)
    assert out["by"] == "ai" and out["best"] == ls[1].listing_id and out["best_reason"] == "예산 안에서 가장 넓습니다."
    assert out["reasons"][ls[0].listing_id] == "예산 안의 대지입니다."
    assert ls[2].listing_id in out["reasons"]  # AI 가 빠뜨린 매물은 규칙 문장
    assert "가짜-ID" not in out["reasons"]
    sent = agent.llm.sent[0]
    assert "***" in sent and "010-" not in sent  # AI 에게는 손님 화면 정보만 (지번·연락처 없음)
    for l in ls:
        assert l.address not in sent


def test_rule_reasons_when_no_ai(agent):
    ls = [l for l in agent.customer_listings() if "음성군" in l.address][:2]
    out = card_reasons(agent, "음성군 2억원대 땅", ls)
    assert out["by"] == "rule" and all(out["reasons"][l.listing_id] for l in ls)
    assert any("음성군" in r for r in out["reasons"].values())  # '희망 지역 일치(음성군)' 같은 이유


def test_agent_page_shows_reason_on_each_card(tmp_path, monkeypatch):
    monkeypatch.delenv("REA_ADMIN_PASSWORD", raising=False)
    shutil.copytree(SAMPLE, tmp_path / "토지")
    app = create_app(Settings(data_dir=tmp_path / "토지", db_path=tmp_path / "w.db", log_dir=tmp_path / "l",
                              llm_providers=["rule"]))
    app.config["TESTING"] = True
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/agent").get_data(as_text=True)).group(1)
    html = c.post("/agent/ask", data={"q": "음성군 2억원대 땅 3개 비교해줘", "csrf": tok}, follow_redirects=True).get_data(as_text=True)
    cards = html.count('class="mini"')
    assert cards >= 2 and html.count('class="mini-reason"') == cards  # 카드마다 추천 이유
    assert '<span class="badge best">⭐ 추천</span>' in html  # AI 가 없으면 '추천' (규칙 기반 1순위)
