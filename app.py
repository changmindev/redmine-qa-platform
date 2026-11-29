"""실행 진입점.

    python app.py          # 개발 서버 (기본 http://127.0.0.1:5000)
    python app.py --demo   # Redmine·Claude 없이 예시 데이터로 세 화면을 띄운다
    start.bat              # 윈도우에서 더블클릭

운영 배포는 WSGI 서버를 쓴다:
    waitress-serve --port=5000 "redmine_report:create_app()"
"""

import os
import sys

# 데모 여부는 설정 객체가 만들어지기 전에 정해져야 한다(임포트 시점에 환경변수를 읽는다).
if "--demo" in sys.argv:
    os.environ["DEMO_MODE"] = "1"

from redmine_report import create_app  # noqa: E402
from redmine_report.config import settings  # noqa: E402

app = create_app()

if __name__ == "__main__":
    if settings.demo_mode:
        print("  ── 데모 모드: 예시 데이터로 띄웁니다. Redmine 에 아무것도 보내지 않습니다. ──")
    print(f"  대시보드          : http://{settings.host}:{settings.port}/")
    print(f"  테스트케이스 생성기: http://{settings.host}:{settings.port}/testcases")
    print(f"  자동화 결과        : http://{settings.host}:{settings.port}/automation")
    app.run(host=settings.host, port=settings.port, debug=settings.debug)
