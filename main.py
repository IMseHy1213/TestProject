"""Real Estate Recommendation Agent 실행 파일.

VS Code: 이 파일을 열고 F5 (또는 오른쪽 위 ▷ 버튼) -> 브라우저에 웹 화면이 열립니다
터미널  : python main.py          (웹 서비스)
          python main.py chat     (터미널 상담)
"""

import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
# 실행 위치(작업 폴더)와 상관없이 real_estate_agent 패키지를 찾을 수 있도록
sys.path.insert(0, str(PROJECT_DIR))


def check_packages() -> bool:
    """requirements.txt 에 있는데 이 파이썬에 없는 패키지는 켤 때 자동 설치 (pip install 을 따로 칠 필요 없음)."""
    from real_estate_agent import deps

    return deps.ensure(PROJECT_DIR / "requirements.txt")


if __name__ == "__main__":
    if not check_packages():
        sys.exit(1)
    from real_estate_agent.cli import main

    sys.exit(main())
