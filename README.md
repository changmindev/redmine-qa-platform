# Redmine QA 플랫폼

**Redmine 이슈를 테스트케이스, 자동화 결과, 릴리스 판단으로 이어 주는 QA 도구입니다.** 개인 사이드 프로젝트입니다.

이슈를 하나씩 열어 테스트케이스를 손으로 쓰고, 결과를 엑셀에 옮기고, 실패 건을 다시 이슈로
타이핑하고, "지금 출시해도 되나?"를 감으로 답하던 반복을 줄이려고 만들었습니다.

AI 가 쓴 테스트케이스는 원문 근거가 붙은 것만 믿고, 근거가 없으면 '검수 필요'로 따로 분리합니다.
자동화 결과는 종료 코드 0 을 통과로 읽지 않습니다. 왜 그렇게 정했는지는 [DECISIONS.md](DECISIONS.md)에 있습니다.

| 이슈 현황 리포트 | 테스트케이스 생성 | 자동화 결과 |
|---|---|---|
| ![리포트](docs/screenshots/demo-report.png) | ![테스트케이스](docs/screenshots/demo-testcases.png) | ![자동화 결과](docs/screenshots/demo-automation.png) |

## 바로 돌려 보기

Redmine 서버도 Claude 계정도 필요 없습니다. Python 3.10 이상만 있으면 됩니다.

```bash
git clone https://github.com/changmindev/redmine-qa-platform.git
cd redmine-qa-platform
sh start.sh        # macOS/Linux. Windows 는 start.bat 더블클릭
```

처음 실행하면 가상환경을 만들고 패키지를 설치한 뒤, 데모로 띄울지 묻습니다. 엔터를 누르면 데모입니다.
5000 번 포트가 막혀 있으면(macOS 는 AirPlay 수신 모드가 씁니다) 빈 포트를 골라 주소를 알려 줍니다.

직접 띄우려면:

```bash
python3 -m venv .venv && source .venv/bin/activate    # Windows: py -m venv .venv 후 .venv\Scripts\activate
pip install -r requirements.txt
PORT=5090 python app.py --demo                       # http://127.0.0.1:5090
```

`PORT=` 를 빼면 5000 번으로 뜹니다. Windows PowerShell 에서는 `$env:PORT=5090` 을 먼저 실행합니다.

데모가 보여 주는 것과 아닌 것:

- 예시 이슈 25건은 이 계정의 다른 저장소 [LoyalHub](https://github.com/changmindev/loyalhub) 에
  실제로 기록된 결함([docs/DEFECTS.md](https://github.com/changmindev/loyalhub/blob/main/docs/DEFECTS.md))입니다.
  번호와 상태도 기록 그대로입니다.
- 자동화 결과는 [loyalhub-e2e](https://github.com/changmindev/loyalhub-e2e) 의 실제 테스트 이름에
  실행 이력을 예시로 붙인 것입니다. 불안정 TC 로 보이는 `Expected 515 / Received 514` 와 판정 보류 한 건은 실제 사례입니다.
- 테스트케이스 '생성'은 Claude 를 부르지 않고 이슈 본문의 재현·기대·실제 줄로 만든 예시입니다.
  AI 가 만든 케이스의 품질은 데모로 판단할 수 없습니다.
- 결함 등록은 번호만 붙고 어디로도 나가지 않습니다. 데이터는 임시 폴더에 쓰고 끄면 사라지며,
  화면 위에 '데모 모드' 띠가 항상 보입니다. 자세한 건 [DECISIONS.md 12장](DECISIONS.md#12-데모-모드).

---

## 세 화면이 하는 일

**이슈 현황 리포트** — 목표 버전을 고르면 "출시해도 되나?"에 점수 대신 막힌 이유(미해결 Blocker,
미실행 P0 케이스 등)로 답합니다. 우선순위 가중 워크로드와 평균 처리일, 이슈에서 결함까지
한 표로 묶은 추적 매트릭스(RTM)도 여기 있고, PDF 리포트에는 재오픈율이 함께 실립니다.

**테스트케이스 생성기** — Redmine 이슈(본문·코멘트·첨부)나 기획서(PDF/워드/이미지/Figma)를 넣으면
우선순위·분류·절차·기대결과가 채워진 표가 나옵니다. 결과를 바로 기록하고, 실패 건은
**미리보기에서 사람이 확인한 뒤에만** 결함으로 등록됩니다. 확인 토큰 없는 등록은 서버가 거절하므로
스크립트나 AI 도구도 같은 2단계를 거칩니다.

**자동화 결과** — Playwright, pytest, WebdriverIO 가 내보내는 JUnit XML 을 올리면 지난 실행과 비교해
**새 실패 / 계속 실패 / 고쳐짐 / 사라진 TC** 로 나누고, 통과와 실패가 자꾸 뒤바뀌는 **불안정 TC** 를
따로 모읍니다. 초록으로 보여도 실제로는 확인하지 않은 실행도 가려냅니다.

| 판정 | 언제 | 왜 따로 보나 |
|---|---|---|
| 확인한 TC 없음 | 통과·실패로 판정한 TC 가 0건 | 전부 건너뛰어도 종료 코드는 0 이다 |
| 무효 | 판정한 TC 의 절반 이상이 환경 실패(연결 거부 등)이거나 실행기 오류 | 비교 기준에서 빼야 거짓 '고쳐짐'이 안 뜬다 |
| 판정 보류 | 기획 답을 기다리는 TC. 사람이 사유를 적어 건다 | 자동화가 통과해도 그 기대값이 맞는지 아직 모른다 |

실패 TC 로는 결함 초안(실제 결과, 앱 버전, 최근 이력)을 만들고 위의 2단계 확인을 거쳐 등록합니다.
초안의 [재현 절차]는 비워 두고, 비어 있으면 미리보기에서 경고합니다. 실패마다 붙는
'환경 / 테스트 코드 / 제품 결함 의심'은 메시지로 고른 **추정**이라 판정을 바꾸지 않습니다.
결과는 엑셀로 내보낼 수 있습니다. CI 에서 올리는 법과 규칙의 근거는
[DECISIONS.md 11장](DECISIONS.md#11-통과처럼-보이는-실행-걸러내기).

---

## 이렇게 판단했습니다

전체는 [DECISIONS.md](DECISIONS.md)에 '결정 / 이유 / 버린 선택지' 형식으로 있습니다. 그중 몇 가지:

- **AI 출력을 근거로 거른다** — 케이스마다 근거가 된 원문을 한 문장 인용하게 하고, 근거가 없으면
  빈 문자열로 남기라고 프롬프트에 정했습니다. 근거가 빈 케이스는 '검수 필요'로 자동 분리되므로
  이 세트를 사람 확인 없이 실행해도 되는지가 결과에 바로 드러납니다. "정상 90 / 예외 10" 같은 비율은
  지시하지 않았습니다. 모델이 숫자를 맞추려고 빈 케이스를 채우기 때문입니다([4장](DECISIONS.md#4-ai-생성-지침--이-프로젝트의-핵심-논의)).
- **출력 양식과 공통 기준은 코드에, 프로젝트 규칙만 화면에서** — 동등분할·경계값 같은 설계 기법과
  우선순위 정의는 고정하고, 프로젝트별 규칙만 덧붙입니다. 프로젝트가 바뀌어도 산출물의 바닥이 흔들리지 않게.
- **Claude 호출은 SDK 와 CLI 두 경로** — API 키가 있으면 JSON Schema 로 출력 형식을 강제하고,
  없으면 로컬 `claude` CLI(구독 인증)의 자유 텍스트를 직접 파싱·검증합니다. 비용과 가용성을 사용자가 고릅니다.
- **통과율의 분모에서 미시행을 뺐다** — `Pass ÷ (Pass+Fail)`. 미시행을 분모에 넣으면 테스트를
  안 할수록 통과율이 떨어져 진행률과 뒤섞입니다.
- **출시 판정에 점수를 매기지 않았다** — "82점"은 다음 행동을 알려 주지 않습니다. 막힌 이유를
  그대로 나열해 PM 이 바로 판단하게 했습니다.
- **종료 코드 0 을 통과로 읽지 않는다** — 판정한 TC 가 0건이면 '확인한 TC 없음'입니다.
  환경 때문에 망가진 실행은 비교 기준에서 빼서, 아무것도 안 바뀌었는데 '고쳐짐'이 뜨는 일을 막았습니다.
- **결함 등록 확인은 화면이 아니라 서버가 강제한다** — 미리보기에서 받은 1회용 토큰 없이는 등록 API 가 거절합니다([10.5](DECISIONS.md#10-자동화-결과와-결함-등록-2단계)).
- **보안 경계** — URL 을 대신 읽어오는 기능은 Figma 만 허용(SSRF), 엑셀 셀은 `=` `+` 로 시작해도
  텍스트로 강제(수식 주입), CLI 는 셸을 거치지 않고 인자 리스트로 호출, 세트 ID 는 정규식으로 검증(`../`)
  ([5장](DECISIONS.md#5-보안-경계)).

검증 근거: 테스트 265건은 Redmine 과 Claude 를 전부 mock 해서 서버 없이 돕니다. 위 판정 규칙과
수식 주입, 2단계 등록은 각각 회귀 테스트로 고정돼 있고, 데모 예시 데이터가 바뀌어 화면이 비면
`tests/test_demo.py` 가 실패합니다. 세 검사(pytest, ruff, DOM 계약)는 GitHub Actions 에서도 돕니다.

---

## 실제 Redmine 에 붙이기

```bash
cp .env.example .env     # REDMINE_URL / REDMINE_API_KEY / REDMINE_PROJECT_ID 입력
python app.py
```

Claude 인증은 둘 중 하나면 됩니다. 로컬에 `claude` CLI 를 설치·로그인해 두거나(`.env` 의
`ANTHROPIC_API_KEY` 를 비워 둠), `console.anthropic.com` 에서 발급한 API 키를 `.env` 에 넣습니다.
이미지(화면 캡처) 분석은 API 키 경로에서만 되고, Figma 링크는 `FIGMA_TOKEN` 이 필요합니다.
전체 설정 항목은 [`.env.example`](.env.example) 에 있습니다.

| 주소 | 화면 |
|---|---|
| `http://127.0.0.1:5000` | 이슈 현황 리포트 |
| `http://127.0.0.1:5000/testcases` | 테스트케이스 생성기 |
| `http://127.0.0.1:5000/automation` | 자동화 결과 |
| `http://127.0.0.1:5000/healthz` | 설정 점검(비밀값은 노출하지 않음) |

`start.sh` / `start.bat` 에서 [2] 를 고르면 `.env` 를 만들고 편집기를 열어 줍니다.
`sh start.sh --demo` 처럼 `--demo` 를 붙이면 묻지 않고 데모로 띄웁니다.

---

## 기술 스택

| 영역 | 사용 기술 |
|---|---|
| 백엔드 | Python 3.10+, Flask 3 (애플리케이션 팩토리 + Blueprint) |
| AI | Anthropic Claude. SDK(구조화 출력) / CLI(구독 인증) 두 경로, 이미지는 SDK 만 |
| 외부 연동 | Redmine REST API (재시도·페이지네이션), Figma API |
| 입력 처리 | pypdf(PDF), 표준 라이브러리 zip/XML(워드, JUnit XML) |
| 산출물 | openpyxl(xlsx), pdfkit(PDF, 선택) |
| 프론트 | 프레임워크 없는 HTML/CSS/JS, Chart.js(CDN, 모든 차트에 표 보기 전환) |
| 품질 | pytest 265건(외부 호출 전부 mock), ruff, DOM 계약 검사기, GitHub Actions |

## 프로젝트 구조

```
redmine_report/
├── api/          # HTTP 계층. 검증하고 services/ 를 호출할 뿐
├── services/     # 도메인 계층. Flask 를 모른다
│   ├── redmine.py     # REST 클라이언트 (재시도·페이지네이션)
│   ├── ai.py          # 프롬프트 조립 · Claude 호출 · JSON 파싱
│   ├── quality.py     # 릴리스 준비도 · 추적 매트릭스
│   ├── analyzer.py    # 이슈 → 통계 · 워크로드
│   ├── extract.py     # PDF/워드/이미지/Figma → 텍스트
│   ├── automation.py  # JUnit XML 수집 · 비교 · 불안정 TC · 실행 판정 · 보류 · 결함 초안
│   ├── demo.py        # 데모 모드. Redmine·Claude 대신 예시 데이터
│   ├── tcdiff.py      # 테스트케이스 변경 이력 비교
│   ├── excel.py       # xlsx 내보내기 (수식 주입 방어)
│   └── storage.py     # 세트/지침/리비전 저장 (원자적 쓰기)
├── static/, templates/
tools/check_dom_contract.py   # 템플릿 무결성 검사 (id·CSS·JS 문법)
tools/bootstrap.py            # start.sh / start.bat 이 부르는 설치 안내
tests/                        # pytest (Redmine·Claude 는 mock)
```

## 알려진 한계

- 로그인이 없어 모든 사용자가 같은 Redmine API 키를 씁니다. 로컬에서 소수가 쓰는 전제라
  `HOST` 기본값이 `127.0.0.1` 이고, 외부에 열려면 앞단 인증이 필요합니다.
- 저장소가 파일(JSON)이라 여러 명이 같은 회차를 동시에 편집하면 마지막 저장이 이전 내용을 덮어씁니다.
- 자동화 결과는 JUnit XML 의 메시지까지만 다룹니다. 실패 순간의 화면·로그 같은 증거 파일은 받지 않습니다.
- 실패 원인 추정 규칙은 영어 메시지 위주입니다. 새 도구를 붙이면 규칙을 늘려야 합니다.

## 보안 · 데이터 취급

- `.env` 는 `.gitignore` 에 있어 커밋되지 않습니다. 이 저장소에는 실제 운영 데이터, 접속 정보, API 키가 없습니다.
- 모든 응답에 `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` 를 붙이고 요청 본문 크기에 상한을 둡니다.
- PDF 리포트는 wkhtmltopdf 의 스크립트 실행과 로컬 파일 접근을 끈 채로 만듭니다(pdfkit 1.0.0 에 고친 버전이 없는 CVE-2025-26240 대응).
- `data/`, `reports/` 에는 실제 이슈 내용이 쌓이므로 외부 공유 시 제외해야 합니다.

## License

MIT
