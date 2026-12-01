"""'1억 미만' 은 1억원 매물을 빼고, '1억 이하' 는 넣음 (AI 상담·멀티 상담·첫 화면 검색 모두)."""

import pytest

from real_estate_agent.agent import RealEstateAgent
from real_estate_agent.config import SAMPLE_DATA_DIR, Settings
from real_estate_agent.models import CustomerRequirement
from real_estate_agent.requirement_parser import RequirementParser, apply_strict_limits
from real_estate_agent.tool_agent import AgentContext, ToolAgent
from real_estate_agent.tool_agent.multi import MultiAgent
from real_estate_agent.tool_agent.tools import requirement_from_args


@pytest.fixture(scope="module")
def agent(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("strict")
    a = RealEstateAgent(Settings(data_dir=SAMPLE_DATA_DIR, db_path=tmp / "w.db", log_dir=tmp / "l",
                                 llm_providers=["rule"]))
    a.sync()
    return a


def parse(q):
    return RequirementParser(None, [], []).parse(q)


@pytest.mark.parametrize("q, lo, hi", [
    ("음성군에 1억원 미만으로 창고 지을 수 있는 땅을 찾아줘.", None, 9999),
    ("1억보다 싼 땅", None, 9999),
    ("1억 이하 땅", None, 10000),  # 이하는 1억 포함
    ("2억 초과 3억 미만 땅", 20001, 29999),
])
def test_parse_under_and_over(q, lo, hi):
    r = parse(q)
    assert (r.budget_min, r.budget_max) == (lo, hi)
    assert ("미만" in r.describe()) == ("미만" in q or "싼" in q)


def test_lease_area_and_ai_reading():
    r = parse("보증금 5천 미만 월세 300 미만 공장 임대")
    assert (r.deposit_max, r.rent_max) == (4999, 299)
    assert parse("1억 미만 공장 임대").deposit_max == 9999
    r = parse("300평 미만 땅")
    assert r.area_max_m2 < 300 * 3.3058 and not r.area_min_m2
    ai = CustomerRequirement(budget_min=10000, budget_max=10000)  # AI 가 '1억 미만' 을 잘못 읽은 경우
    apply_strict_limits(ai, "1억 미만 땅")
    assert (ai.budget_min, ai.budget_max, ai.strict_limits) == (None, 9999, ["budget_max"])


def test_tool_args_from_ai_are_clamped(agent):
    """AI 가 도구에 budget_max_manwon=10000 을 넘겨도 문장에 '미만' 이 있으면 1억원은 뺌."""
    req = requirement_from_args(agent, {"query": "음성군 1억 미만 창고 땅", "budget_max_manwon": 10000})
    assert req.budget_max == 9999


@pytest.mark.parametrize("runner", [ToolAgent, MultiAgent])
def test_consultation_excludes_boundary_price(agent, runner):
    e3001 = next(l for l in agent.listings() if l.office_no == "E-3001")
    assert e3001.price_manwon == 23000
    nos = lambda r: {agent.find_listing(i).office_no for i in r.listing_ids}
    under, _ = runner(agent, ctx=AgentContext(), log_dir="").run("음성군 2억 3천만원 미만 땅 찾아줘")
    assert "E-3001" not in nos(under)
    assert all(agent.find_listing(i).price_manwon < 23000 for i in under.listing_ids)
    assert "2억 3,000만원 미만" in under.answer
    upto, _ = runner(agent, ctx=AgentContext(), log_dir="").run("음성군 2억 3천만원 이하 땅 찾아줘")
    assert "E-3001" in nos(upto)


def test_first_page_search_excludes_boundary_price(agent):
    ranked = agent.recommend(parse("음성군 2억 3천만원 미만 땅")).ranked
    assert ranked and all(r.listing.price_manwon < 23000 for r in ranked)
    assert any(r.listing.office_no == "E-3001" for r in agent.recommend(parse("음성군 2억 3천만원 이하 땅")).ranked)


def test_follow_up_with_inclusive_limit_clears_strict():
    p = RequirementParser(None, [], [])
    req = p.parse("음성군 1억 미만 땅")
    assert req.strict_limits == ["budget_max"]
    req = p.apply_feedback(req, "2억 이하로 다시 찾아줘")
    assert req.budget_max == 20000 and "budget_max" not in req.strict_limits and "미만" not in req.describe()
    req = p.apply_feedback(req, "1억 5천 미만으로")
    assert req.budget_max == 14999 and "1억 5,000만원 미만" in req.describe()


def test_exact_user_question_never_shows_1eok(tmp_path):
    """스크린샷 그대로: '음성군에 1억원 미만으로 창고 지을 수 있는 땅을 찾아줘.' 를 두 번 물어도 1억원 땅은 안 나옴."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["매물번호", "소재지", "지목", "용도지역", "면적(평)", "매매가", "도로", "특이사항"])
    ws.append(["Y-1", "충청북도 음성군 대소면 오류리 1", "대", "계획관리지역", 243, "1억", "2차선 도로 접함", "창고 부지"])
    ws.append(["Y-2", "충청북도 음성군 맹동면 봉현리 2", "전", "계획관리지역", 396, "1억", "도로 접함", ""])
    ws.append(["Y-3", "충청북도 음성군 삼성면 대사리 3", "잡종지", "계획관리지역", 200, "9천만", "도로 접함", "창고 가능"])
    (tmp_path / "매물" / "토지" / "음성군").mkdir(parents=True)
    wb.save(tmp_path / "매물" / "토지" / "음성군" / "토지.xlsx")
    a = RealEstateAgent(Settings(data_dir=tmp_path / "매물", db_path=tmp_path / "w.db", log_dir=tmp_path / "l",
                                 llm_providers=["rule"]))
    a.sync()
    q = "음성군에 1억원 미만으로 창고 지을 수 있는 땅을 찾아줘."
    for runner in (ToolAgent, MultiAgent):
        t, h = runner(a, ctx=AgentContext(), log_dir=""), None
        for _ in range(2):
            r, h = t.run(q, h)
            assert {a.find_listing(i).office_no for i in r.listing_ids} == {"Y-3"}, runner.__name__
            assert "1억원 미만" in r.answer
