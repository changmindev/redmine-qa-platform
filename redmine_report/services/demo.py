"""데모 모드 — Redmine 서버·Claude 없이 세 화면을 예시 데이터로 띄운다.

    python app.py --demo

이 저장소를 받은 사람 대부분은 Redmine 서버도, 그 서버의 API 키도 없다. 그러면 화면을
하나도 볼 수 없다. 데모 모드는 외부 호출 두 곳만 바꿔 끼운다.

  - Redmine : redmine._request 를 메모리 안의 가짜 응답으로 (조회 + 결함 등록 흉내)
  - Claude  : ai._generate 를 미리 만든 예시 테스트케이스로

나머지(집계·판정·2단계 등록·엑셀)는 실제 코드가 그대로 돈다. 저장 위치는 매번 새 임시
폴더라 원래 data/ 를 건드리지 않고, 화면 위에는 '데모 모드' 띠가 항상 붙는다.
예시 이슈는 이 계정의 다른 저장소 LoyalHub 에 실제로 기록된 결함 25건이고, 자동화 결과는
loyalhub-e2e 의 실제 테스트 이름에 실행 이력을 꾸며 붙인 것이다(실행 이력 자체는 예시).
"""

from __future__ import annotations

import logging
import re
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ..config import settings

log = logging.getLogger(__name__)

PROJECT = "loyalhub"
_STATUSES = [
    {"id": 1, "name": settings.status_new, "is_closed": False},
    {"id": 2, "name": settings.status_progress, "is_closed": False},
    {"id": 3, "name": settings.status_resolved, "is_closed": True},
    {"id": 4, "name": settings.status_qa, "is_closed": True},
]
_TRACKERS = [{"id": 1, "name": "결함"}, {"id": 2, "name": "기능"}, {"id": 3, "name": "개선"}]
_VERSIONS = [
    {"id": 2, "name": "v1.1", "status": "open", "created_on": "2026-10-20T00:00:00Z"},
    {"id": 1, "name": "v1.0", "status": "closed", "created_on": "2026-09-01T00:00:00Z"},
]

# LoyalHub(github.com/changmindev/loyalhub) docs/DEFECTS.md 에 기록된 결함 25건을 그대로 옮겼다.
# 이슈 번호 = 결함 번호(#25 = D-25). 심각도 Critical→긴급, High→높음, Medium→보통.
# 상태는 기록대로: 수정 → 완료(Dev-QA), D-05 부분 대응 → 진행중, D-17 미수정 → 신규,
# D-25(수정 브랜치 머지 전) → 작업완료. 재오픈 이력은 실제로 없었으므로 만들지 않았다.
# 날짜와 담당 영역만 리포트 화면이 비지 않게 붙인 값이다.
# (번호, 제목, 우선순위, 담당, 상태 id, 버전 id, 며칠 전 생성, 본문)
_ISSUES = [
    (1, ".env 없이 실행하면 흰 화면", "긴급", "설정·배포", 4, 1, 60,
     "재현: 클론 → npm install → npm run dev → 접속\n기대: README 대로 하면 앱이 뜬다\n실제: 백지 화면. supabaseClient 가 import 시점에 throw 해서 앱이 죽는다."),
    (2, ".gitignore 에 .env 가 없음", "긴급", "설정·배포", 4, 1, 59,
     "기대: 환경변수 파일이 커밋되지 않는다\n실제: *.local 만 막혀 있어 .env 를 만드는 순간 그대로 커밋된다."),
    (3, "요청 실패 시 무한 '불러오는 중…'", "높음", "화면", 4, 1, 58,
     "재현: 잘못된 Supabase 환경변수로 /customers 진입\n기대: 실패했음을 화면이 알린다\n실제: 6초를 기다려도 '불러오는 중...' 그대로, 에러 문구 0건."),
    (4, "라벨과 입력칸이 연결돼 있지 않음", "보통", "화면", 4, 1, 57,
     "재현: 로그인 화면 DOM 확인\n기대: <label for> 와 <input id> 가 연결된다\n실제: 연결이 없어 스크린리더와 자동화가 입력칸을 이름으로 찾지 못한다."),
    (5, "npm audit 25건", "높음", "설정·배포", 2, 1, 56,
     "실제: low 2 · moderate 5 · high 17 · critical 1(vitest).\n대응: 비파괴 범위만 적용, 잔여분은 기록해 둠(부분 대응)."),
    (6, "쿠폰을 발송해도 이력이 남지 않음", "긴급", "데이터", 4, 1, 54,
     "재현: 데모 모드 → /coupon → 템플릿 선택 → 발송하기\n기대: 발송 이력에 기록된다\n실제: 이력이 남지 않는다."),
    (7, "대시보드 지표 라벨이 실제 로직과 다름", "보통", "화면", 4, 1, 52,
     "재현: 대시보드 진입(고정 날짜 더미데이터)\n기대: 라벨과 숫자가 앞뒤가 맞는다\n실제: '7일 이상 안 온 손님 0명' 과 '이탈 위험 고객 8명' 이 동시에 표시."),
    (8, "실행 불가능한 SMS 서버를 주요 기능으로 안내", "긴급", "설정·배포", 4, 1, 50,
     "재현: node sms-server.cjs\n기대: 안내된 기능이 동작한다\n실제: 실행할 수 없는 서버를 README 가 주요 기능으로 소개(문서 신뢰성)."),
    (9, "더미데이터가 고정 날짜라 세그먼트 대부분이 죽음", "높음", "데이터", 4, 1, 48,
     "재현: 대시보드 진입\n기대: 방문 최신도 세그먼트가 각각 의미 있는 인원을 가진다\n실제: 오늘 방문 0 · 7~30일 0 · 이번 주 0 · 이탈 위험 8."),
    (10, "세그먼트 URL 파라미터가 동작하지 않음", "높음", "화면", 4, 1, 46,
     "재현: /customers?seg=churn 으로 직접 진입\n기대: 이탈 위험 고객만 보인다\n실제: 전체 10명이 그대로, 탭 하이라이트도 '전체'."),
    (11, "데모 전화번호가 실존 가입자 번호일 수 있음", "긴급", "데이터", 4, 1, 44,
     "실제: 시드 번호가 010-1234-5678 처럼 그럴듯한 연속 패턴 — 실제로 개통된 번호일 가능성이 높다(개인정보)."),
    (12, "쿠폰 화면이 화면 밖으로 넘침", "긴급", "화면", 4, 1, 42,
     "재현: 390px 폭에서 /coupon 진입\n기대: 세로 스크롤만 생긴다\n실제: scrollWidth 682px / 뷰포트 390px — 가로 스크롤 발생."),
    (13, "설정 화면의 그룹핑이 의미와 어긋남", "보통", "화면", 4, 2, 34,
     "실제: 동작하는 항목(객단가)이 범위 밖 항목(네이버 예약·카카오 채널) 사이에 끼어 함께 안 되는 걸로 읽힌다."),
    (14, "온보딩 항목 라벨이 상태와 모순", "보통", "화면", 4, 2, 31,
     "재현: 매장명 없이 로그인 → 대시보드\n실제: '2/3 완료' 인데 미완료 마커(•) 옆 문구에 '완료' 가 박혀 있다."),
    (15, "목록의 필터 두 줄이 구분되지 않음", "보통", "화면", 4, 2, 28,
     "실제: 세그먼트 탭과 등급 필터가 둘 다 '전체 · VIP …' 로 시작해 무엇을 고르는 줄인지 알 수 없다."),
    (16, "화면을 옮겨도 스크롤 위치가 그대로", "높음", "화면", 4, 2, 25,
     "재현: 목록을 내린 뒤 고객 선택\n기대: 상세 화면이 맨 위에서 시작한다\n실제: 목록에서 404px 내려간 상태면 상세도 404px 지점에서 시작."),
    (17, "캠페인 효과 진행바가 '효과'가 아니라 '발송 규모'", "보통", "화면", 1, 2, 22,
     "실제: '최근 캠페인 효과(추정)' 카드의 막대가 발송 인원의 상대 크기를 그린다. 측정한 효과는 카드에 없다.\n미수정 — 보여 줄 방향(재방문 비율 / 라벨 변경 / 제목 변경) 결정 대기."),
    (18, "같은 날짜 필드가 화면마다 다른 형식", "높음", "데이터", 4, 2, 19,
     "재현: 쿠폰 발송 → 대시보드\n기대: 같은 데이터는 어디서나 같은 형식\n실제: 대시보드 한 화면에서 두 카드의 날짜 형식이 갈린다."),
    (19, "lastVisit 형식 불일치(가려져 있던 것)", "보통", "데이터", 4, 2, 17,
     "실제: 방문 +1 을 누르면 ISO 시각으로 저장되고 시드는 날짜만 있다. startsWith 비교와 관대한 파서가 두 겹으로 가리고 있었다."),
    (20, "한 번도 안 온 손님이 '주의'", "보통", "데이터", 4, 2, 15,
     "재현: 방문 0회 고객 상세\n기대: 방문 이력이 없다는 게 드러난다\n실제: getRiskLevel(null) 이 'warn' 을 돌려줘 15~30일 미방문과 같은 '주의' 라벨."),
    (21, "세그먼트 탭 선택 상태가 CSS 클래스에만", "보통", "화면", 4, 2, 12,
     "실제: 활성 여부가 배경색 클래스로만 표현, aria-pressed/aria-selected 없음 — 스크린리더도 자동화도 선택 상태를 모른다."),
    (22, "설정 조회가 실패하면 화면이 통째로 사라짐", "긴급", "화면", 4, 2, 9,
     "재현: 설정 화면에서 fetchSettings 실패 주입\n기대: 에러 안내와 재시도\n실제: 오류 안내 컴포넌트를 import 없이 써서 화면 전체가 사라진다."),
    (23, "빌드도 CI 도 타입을 보지 않음", "높음", "설정·배포", 4, 2, 7,
     "실제: CI 의 lint → test → build 셋 다 타입을 검사하지 않아 #22 가 CI 를 통과해 배포까지 갔다."),
    (24, "공유 링크 대표 이미지가 AI 빌더 이미지", "보통", "설정·배포", 4, 2, 5,
     "실제: og:image · twitter:image 가 빌더 기본 이미지라 링크를 붙이면 이 저장소와 무관한 이미지가 뜬다."),
    (25, "렌더 에러 뒤 다른 화면으로 가도 안내 화면이 그대로", "높음", "화면", 3, 2, 2,
     "재현: 렌더 에러 발생 → 하단 네비게이션으로 다른 화면 선택\n기대: 선택한 화면이 뜬다\n실제: 주소만 바뀌고 '화면을 표시하지 못했습니다' 가 그대로 — 새로고침 말고 빠져나갈 길이 없다."),
]


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _status(sid: int) -> dict:
    s = next(x for x in _STATUSES if x["id"] == sid)
    return {"id": s["id"], "name": s["name"]}


def _journal(when: datetime, old: int, new: int, note: str = "") -> dict:
    return {
        "created_on": _iso(when),
        "notes": note,
        "details": [
            {"property": "attr", "name": "status_id", "old_value": str(old), "new_value": str(new)}
        ],
    }


def _build_issues() -> list[dict]:
    """오늘 날짜 기준 상대 날짜 — 언제 띄워도 '최근 한 달' 리포트에 이슈가 잡힌다."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    issues = []
    for number, subject, prio, area, sid, ver, ago, body in _ISSUES:
        created = now - timedelta(days=ago, hours=number % 7)
        journals = []
        if sid >= 2:
            journals.append(_journal(created + timedelta(days=1), 1, 2))
        if sid >= 3:
            journals.append(_journal(created + timedelta(days=1, hours=6), 2, 3, "수정 반영했습니다."))
        if sid == 4:
            journals.append(_journal(created + timedelta(days=2), 3, 4, "QA 확인 완료."))
        updated = max([created] + [datetime.strptime(j["created_on"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) for j in journals])
        issues.append(
            {
                "id": number,
                "project": {"id": 1, "name": PROJECT},
                "subject": subject,
                "description": body + f"\n\n(출처: LoyalHub docs/DEFECTS.md D-{number:02d})",
                "tracker": _TRACKERS[0],
                "priority": {"name": prio},
                "status": _status(sid),
                "assigned_to": {"name": area},
                "fixed_version": {"id": ver, "name": next(v["name"] for v in _VERSIONS if v["id"] == ver)},
                "created_on": _iso(created),
                "updated_on": _iso(updated),
                "journals": journals,
                "attachments": [],
                "relations": [],
            }
        )
    return issues


class _FakeRedmine:
    """Redmine REST 의 필요한 부분만 흉내 낸다. 결함 등록은 메모리에만 남는다."""

    def __init__(self) -> None:
        self.issues = _build_issues()
        self.created: list[dict] = []
        self.next_id = 100

    def _filter(self, params: dict) -> list[dict]:
        items = self.issues
        version = str(params.get("fixed_version_id") or "")
        if version:
            items = [i for i in items if str((i.get("fixed_version") or {}).get("id")) == version]
        if params.get("status_id") == "open":
            closed = {s["id"] for s in _STATUSES if s["is_closed"]}
            items = [i for i in items if i["status"]["id"] not in closed]
        window = str(params.get("created_on") or "")
        match = re.fullmatch(r"><(\d{4}-\d{2}-\d{2})\|(\d{4}-\d{2}-\d{2})", window)
        if match:
            since, until = match.groups()
            items = [i for i in items if since <= i["created_on"][:10] <= until]
        return items

    def request(self, method: str, path: str, **kwargs) -> dict:
        params = kwargs.get("params") or {}
        if method == "GET" and path == "issues.json":
            items = self._filter(params)
            offset, limit = int(params.get("offset", 0)), int(params.get("limit", 100))
            return {"issues": items[offset : offset + limit], "total_count": len(items)}
        if method == "GET" and (m := re.fullmatch(r"issues/(\d+)\.json", path)):
            hit = next((i for i in self.issues + self.created if i["id"] == int(m.group(1))), None)
            if hit is None:
                from .redmine import RedmineError

                raise RedmineError("데모: 해당 이슈가 없습니다.", status_code=404)
            return {"issue": hit}
        if method == "GET" and path == "issue_statuses.json":
            return {"issue_statuses": _STATUSES}
        if method == "GET" and path == "trackers.json":
            return {"trackers": _TRACKERS}
        if method == "GET" and path.endswith("/versions.json"):
            return {"versions": _VERSIONS}
        if method == "GET" and re.fullmatch(r"projects/[^/]+\.json", path):
            return {"project": {"id": 1, "identifier": PROJECT, "name": "LoyalHub(데모)"}}
        if method == "POST" and path == "issues.json":
            # 실제로는 아무 데도 보내지 않는다 — 번호만 붙여 메모리에 남긴다.
            self.next_id += 1
            issue = {**(kwargs.get("json") or {}).get("issue", {}), "id": self.next_id}
            self.created.append(issue)
            log.info("데모: 결함 등록 흉내 #%s %s", issue["id"], issue.get("subject"))
            return {"issue": {"id": self.next_id}}
        from .redmine import RedmineError

        raise RedmineError(f"데모 모드에서 지원하지 않는 요청입니다: {method} {path}")


# ── 예시 테스트케이스(Claude 대신) ─────────────────────────


def _subject_of(prompt: str) -> str:
    for line in prompt.splitlines():
        line = line.strip()
        m = re.match(r"^\[이슈 #\d+\]\s*(.+)$", line)
        if m and len(m.group(1)) > 3:
            return m.group(1)[:60]
    first = next((x.strip() for x in prompt.splitlines() if x.strip()), "이 기능")
    return first[:60]


def _field(prompt: str, label: str) -> str:
    m = re.search(rf"^{label}:\s*(.+)$", prompt, flags=re.M)
    return m.group(1).strip() if m else ""


def fake_generate(system_base: str, user: str, mode: str, more: bool) -> dict:
    """이슈 본문의 재현·기대·실제 줄로 만든 예시. Claude 를 부르지 않는다.

    근거(evidence)는 본문 원문을 그대로 인용한다. 본문에 근거가 없는 인접 확인 케이스는 근거를
    비워 두어, 실제 파이프라인처럼 '검수 필요'로 분리되는 모습을 보여 준다.
    """
    subject = _subject_of(user)
    repro, expected, actual = _field(user, "재현"), _field(user, "기대"), _field(user, "실제")
    time.sleep(0.4)  # 생성 중 화면(로딩)도 한 번 보이게
    if mode == "checklist":
        items = [
            {"category": "중요", "text": f"수정 확인: {expected or subject}", "evidence": expected or subject},
            {"category": "기본", "text": f"재발 없음: {actual or subject}", "evidence": actual},
            {"category": "엣지", "text": "같은 원인이 다른 화면에도 있는지 확인", "evidence": ""},
        ]
        return {"checklist": items} if more else {"summary": f"[데모] {subject}", "checklist": items}
    cases = [
        {"priority": "P0", "depth1": "LoyalHub", "depth2": subject[:24], "depth3": "수정 확인", "depth4": "",
         "type": "정상", "objective": "기대 동작대로 고쳐졌는지 확인",
         "precondition": "데모 데이터로 로그인한 상태",
         "procedure": repro or "이슈 본문의 상황을 그대로 만든다",
         "expected": expected or f"'{subject}' 증상이 나타나지 않는다",
         "evidence": expected or subject},
        {"priority": "P1", "depth1": "LoyalHub", "depth2": subject[:24], "depth3": "재발 확인", "depth4": "",
         "type": "예외", "objective": "보고된 증상이 다시 나타나지 않는지",
         "precondition": "", "procedure": repro or "같은 절차를 다시 수행",
         "expected": f"다음 증상이 보이지 않는다 — {actual}" if actual else "보고된 증상이 보이지 않는다",
         "evidence": actual},
        {"priority": "P2", "depth1": "LoyalHub", "depth2": subject[:24], "depth3": "인접 화면", "depth4": "",
         "type": "UI-UX", "objective": "같은 원인이 다른 화면에도 있는지",
         "precondition": "", "procedure": "같은 컴포넌트·데이터를 쓰는 다른 화면에서 같은 절차 수행",
         "expected": "같은 증상이 없다", "evidence": ""},
    ]
    return {"cases": cases} if more else {"summary": f"[데모] {subject}", "cases": cases}


# ── 자동화 결과 예시 ─────────────────────────────────


def _junit(cases: dict) -> bytes:
    body = []
    for key, (status, message) in cases.items():
        group, name = key.split("::")
        inner = {
            "pass": "",
            "fail": f'<failure message="{message}">{message}</failure>',
            "skip": f'<skipped message="{message}"/>',
        }[status]
        body.append(f'<testcase classname="{group}" name="{name}" time="0.4">{inner}</testcase>')
    return f'<testsuite name="loyalhub-e2e">{"".join(body)}</testsuite>'.encode()


#: loyalhub-e2e 의 실제 테스트 이름(일부). 실행 이력은 화면을 보여 주기 위한 예시다.
_E2E = {
    "login": "tests/scenarios/auth.spec.ts::로그인 상태는 새로고침을 넘겨서 유지된다",
    "send": "tests/scenarios/coupon.spec.ts::발송하면 이력에 남고 대시보드가 따라 바뀐다",
    "nosms": "tests/scenarios/coupon.spec.ts::🔴 발송을 눌러도 문자 요청이 나가지 않는다",
    "wording": "tests/scenarios/coupon.spec.ts::발송 결과를 '보냈다'고 말하지 않는다",
    "back": "tests/scenarios/customers.spec.ts::뒤로 가면 보던 자리로 돌아온다",
    "never": "tests/scenarios/customers.spec.ts::한 번도 안 온 손님은 '이탈 위험'이 아니라 '방문 전'이다",
    "white": "tests/scenarios/resilience.spec.ts::화면이 렌더 중 죽어도 흰 화면 대신 오류 화면과 하단 메뉴가 남는다",
    "iso": "tests/scenarios/dashboard.spec.ts::날짜를 ISO 타임스탬프 날것으로 노출하지 않는다",
}


def seed_automation() -> None:
    from . import automation

    ok = ("pass", "")
    # 실제 사례: 59번 중 4번 이렇게 실패했다(테스트 쪽 기준 오류 — 앱은 1px 이내를 정상으로 본다)
    scroll = ("fail", "Error: expect(received).toBe(expected) Expected: 515 Received: 514")
    env = ("fail", "page.goto: net::ERR_CONNECTION_REFUSED at https://loyalhub-demo.vercel.app/")
    white = ("fail", "Error: expect(locator).toBeVisible() — error-boundary 가 보이지 않음")
    locator = ("fail", "TimeoutError: waiting for locator('[data-testid=send-button]')")

    def run(**over):
        return {_E2E[k]: over.get(k, ok) for k in _E2E}

    history = [
        ("main a1b2c3d", 0, run()),
        ("main 4e5f6a7", 1, run(back=scroll)),
        ("main 8b9c0d1", 1, run(**{k: env for k in _E2E})),
        ("main 2e3f4a5", 0, run()),
        ("main 6b7c8d9", 1, run(back=scroll, white=white)),
        ("main 0e1f2a3", 1, run(white=white, send=locator)),
    ]
    for label, code, cases in history:
        automation.save_run("loyalhub-e2e", _junit(cases), label=label, app_version="", exit_code=code)
    # 실제 사례: 데모 발송 뒤 버튼 글자가 '발송 완료!' 로 바뀐다 — 앱의 '데모인데 완료라고 쓰지 않는다'
    # 원칙과 충돌해 문구를 정할 때까지 이 TC 의 판정을 보류한다.
    automation.set_hold("loyalhub-e2e", _E2E["wording"], "버튼 문구('발송 완료!') 처리 방향 확인 중")
    skipped = ("skip", "스테이징 전용 — 데모 환경에서 건너뜀")
    automation.save_run(
        "nightly-smoke",
        _junit({"tests/smoke.spec.ts::health": skipped, "tests/smoke.spec.ts::login": skipped}),
        label="nightly",
        exit_code=0,
    )


# ── 설치 ─────────────────────────────────────────────


def install() -> None:
    """설정과 외부 호출 두 곳을 데모용으로 바꾼다. create_app 이 데모 모드일 때 한 번 부른다."""
    from . import ai, redmine

    workdir = Path(tempfile.mkdtemp(prefix="redmine-qa-demo-"))
    settings.data_dir = workdir / "data"
    settings.report_output_dir = workdir / "reports"
    settings.redmine_url = "https://redmine.demo.invalid"
    settings.redmine_api_key = "demo"
    settings.project_id = PROJECT

    fake = _FakeRedmine()
    redmine._request = fake.request
    # 가짜 주소로 가는 링크를 만들지 않는다 — 화면은 번호만 보여 준다.
    redmine.issue_url = lambda issue_id: ""
    ai._generate = fake_generate
    ai.backend_status = lambda: {"backend": "demo", "ready": True, "model": "데모 예시(Claude 호출 없음)"}
    ai.describe_image = lambda media_type, b64_data: "[데모] 이미지 분석은 API 키가 있을 때만 동작합니다."

    seed_automation()
    log.info("데모 모드 — 예시 데이터 폴더: %s (오늘 %s 기준)", workdir, date.today())
