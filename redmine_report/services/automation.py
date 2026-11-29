"""자동화 실행 결과 — JUnit XML 수집 · 지난 실행 대비 비교 · 불안정 TC 모음.

사람이 수행한 진행 기록(run)과 따로 둔다. 자동화 결과는 하루에도 여러 번 쌓이고
형식(JUnit XML)이 정해져 있어서, 수동 진행 기록의 P/F 열에 섞으면 둘 다 읽기 어려워진다.

  data/store/auto_runs/<suite>/<run_id>.json   — 실행 1회 = 파일 1개

JUnit XML 을 고른 이유: Playwright(`--reporter=junit`)·pytest(`--junitxml`)·
WebdriverIO 모두 별도 플러그인 없이 내보낸다. 도구마다 파서를 따로 두지 않아도 된다.
"""

from __future__ import annotations

import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from ..config import settings
from .storage import StorageError, _read_json, _write_json_atomic
from .timeutil import local_now_str

#: 스위트 이름 허용 형식 — 폴더 이름이 되므로 경로 조작(../)을 막는다. '.'·'..' 자체도 막는다.
_SUITE_RE = re.compile(r"(?!\.{1,2}$)[A-Za-z0-9._-]{1,60}")
_RUN_RE = re.compile(r"a_[0-9]{10,16}")

#: 스위트 부가 정보(_suite.json)는 읽고-고치고-쓰는 사이에 다른 요청이 끼면 한쪽이 사라진다.
_EXTRAS_LOCK = threading.Lock()

#: 실행 1회에 받을 최대 XML 크기. 보통 수백 KB 이며, 이보다 크면 로그가 통째로 들어온 경우다.
MAX_XML_BYTES = 10 * 1024 * 1024

#: 판정 상태. xfail(알려진 결함으로 고정해 둔 실패)은 fail 과 섞지 않는다 —
#: 섞으면 '이미 아는 결함'이 매번 '새 실패'로 올라와 진짜 새 실패가 묻힌다.
#: blocked 는 JUnit 에는 없다 — 판정 보류 TC 를 읽을 때 이 허브가 덧씌우는 상태다.
STATUSES = ("pass", "fail", "skip", "xfail", "blocked")

#: 판정한 것으로 세는 상태. 나머지는 '실행은 했지만 확인하지 않은 것'이다.
JUDGED = ("pass", "fail")

#: 종료 코드의 뜻 — pytest 기준(Playwright·WDIO 도 0=성공, 1=실패는 같다).
EXIT_CODES = {
    0: "모든 테스트 통과",
    1: "실패한 테스트 있음",
    2: "사용자가 중단함 — 결과가 일부만 있을 수 있음",
    3: "실행기 내부 오류",
    4: "명령·옵션 오류로 실행 못 함",
    5: "수집된 테스트 없음",
}

#: 이 종료 코드면 결과를 믿을 수 없다 — 테스트가 아니라 실행기가 실패한 것이다.
_INVALID_EXIT = (3, 4)

#: 판정한 TC 중 환경 실패가 이 비율 이상이면 그 실행을 자동으로 무효 처리한다.
INVALID_ENV_RATIO = 0.5

#: 실패 원인 추정 규칙. 위에서부터 먼저 맞는 것을 쓴다.
#: 환경을 맨 앞에 둔 이유: '연결 거부 → 요소 못 찾음'처럼 환경 문제가 다른 증상을 함께 낸다.
_CAUSE_RULES: tuple[tuple[str, re.Pattern], ...] = (
    (
        "env",
        re.compile(
            r"ECONNREFUSED|connection refused|ConnectionError|connect(ion)? timed? ?out|"
            r"net::ERR_|Name or service not known|getaddrinfo|"
            r"session not created|could not start a new session|"
            r"device (not found|offline|unauthorized)|no devices?/emulators? found|"
            r"WebDriverAgent|instrumentation process|socket hang up|"
            r"\b50[234]\b.*(gateway|unavailable)|address already in use",
            re.I,
        ),
    ),
    (
        "script",
        re.compile(
            r"NoSuchElement|no such element|element (not found|could not be located)|"
            r"StaleElement|waiting for (locator|selector)|locator\.|strict mode violation|"
            r"\b(AttributeError|NameError|TypeError|ImportError|ModuleNotFoundError|SyntaxError)\b|"
            r"fixture '[^']+' not found|is not a function|Cannot read propert",
            re.I,
        ),
    ),
    (
        "product",
        re.compile(r"AssertionError|assert |expect\(|Expected|toBe|toHave|toEqual|기대", re.I),
    ),
)

CAUSE_LABELS = {
    "env": "환경 의심",
    "script": "테스트 코드 의심",
    "product": "제품 결함 의심",
    "unknown": "원인 미상",
}


class AutomationError(StorageError):
    """자동화 결과 처리 실패(형식 오류 등). 화면에는 400 으로 보인다."""


# ── 수집 ──────────────────────────────────────────────


def validate_suite(suite: str) -> str:
    name = str(suite or "").strip()
    if not _SUITE_RE.fullmatch(name):
        raise AutomationError("스위트 이름은 영문·숫자·. _ - 만, 60자 이내로 입력하세요.")
    return name


def classify(message: str, detail: str = "") -> str:
    """실패 메시지로 원인을 '추정'한다. 판정을 바꾸지 않고 먼저 볼 곳만 알려 준다."""
    text = f"{message}\n{detail[:2000]}"
    for cause, pattern in _CAUSE_RULES:
        if pattern.search(text):
            return cause
    return "unknown"


def _case_status(case: ET.Element) -> tuple[str, str, str]:
    """<testcase> 하나의 상태 · 실패 메시지 · 실패 상세(스택 등)."""
    for tag in ("failure", "error"):
        node = case.find(tag)
        if node is not None:
            detail = (node.text or "").strip()
            return "fail", (node.get("message") or detail).strip()[:500], detail[:2000]
    node = case.find("skipped")
    if node is not None:
        message = (node.get("message") or node.text or "").strip()
        # pytest 는 xfail 을 skipped(type="pytest.xfail") 로 내보낸다.
        if "xfail" in (node.get("type") or "") or message.lower().startswith("xfail"):
            return "xfail", message[:500], ""
        return "skip", message[:500], ""
    return "pass", "", ""


def parse_junit(data: bytes) -> list[dict]:
    """JUnit XML → 케이스 목록. 같은 키가 두 번 나오면 마지막 결과를 쓴다."""
    if len(data) > MAX_XML_BYTES:
        raise AutomationError("결과 파일이 너무 큽니다(10MB 초과).")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise AutomationError(f"JUnit XML 로 읽지 못했습니다: {exc}") from exc

    cases: dict[str, dict] = {}
    for node in root.iter("testcase"):
        name = (node.get("name") or "").strip()
        if not name:
            continue
        classname = (node.get("classname") or "").strip()
        key = f"{classname}::{name}" if classname else name
        status, message, detail = _case_status(node)
        try:
            duration = round(float(node.get("time") or 0), 3)
        except ValueError:
            duration = 0.0
        cases[key] = {
            "key": key,
            "name": name,
            "group": classname,
            "status": status,
            "message": message,
            "detail": detail,
            "cause": classify(message, detail) if status == "fail" else "",
            "duration": duration,
        }
    if not cases:
        raise AutomationError("파일에 <testcase> 가 없습니다. JUnit XML 결과인지 확인하세요.")
    return list(cases.values())


def _counts(cases: list[dict]) -> dict:
    counts = dict.fromkeys(STATUSES, 0)
    for case in cases:
        counts[case["status"]] = counts.get(case["status"], 0) + 1
    return counts


# ── 저장 ──────────────────────────────────────────────


def _suite_dir(suite: str, *, create: bool = False) -> Path:
    """읽기 경로에서는 폴더를 만들지 않는다 — 조회만으로 빈 스위트가 생기지 않게."""
    directory = settings.store_dir / "auto_runs" / validate_suite(suite)
    if create:
        directory.mkdir(parents=True, exist_ok=True)
    return directory


def _meta(app_version: str = "", exit_code=None) -> dict:
    code = None
    if exit_code not in (None, ""):
        try:
            code = int(exit_code)
        except (TypeError, ValueError) as exc:
            raise AutomationError("종료 코드는 숫자여야 합니다.") from exc
        if not 0 <= code <= 255:
            raise AutomationError("종료 코드는 0~255 사이여야 합니다.")
    return {"app_version": str(app_version or "").strip()[:40], "exit_code": code}


def _auto_invalid(cases: list[dict], exit_code: int | None) -> str:
    """결과를 믿을 수 없는 실행이면 그 이유, 아니면 빈 문자열.

    규칙을 좁게 둔다 — 원인 '추정'만으로 실패를 지우면 진짜 결함이 함께 사라진다.
    """
    if exit_code in _INVALID_EXIT:
        return f"종료 코드 {exit_code}: {EXIT_CODES[exit_code]}"
    judged = [c for c in cases if c["status"] in JUDGED]
    env = sum(1 for c in judged if c["status"] == "fail" and c.get("cause") == "env")
    if judged and env / len(judged) >= INVALID_ENV_RATIO:
        return f"결과 파일 기준 판정 {len(judged)}건 중 {env}건이 환경 실패"
    return ""


def save_run(
    suite: str,
    data: bytes,
    *,
    label: str = "",
    app_version: str = "",
    exit_code=None,
) -> dict:
    cases = parse_junit(data)
    meta = _meta(app_version, exit_code)
    directory = _suite_dir(suite, create=True)
    record = {
        "id": "",
        "suite": validate_suite(suite),
        "label": str(label or "").strip()[:80],
        "created_at": local_now_str(),
        "meta": meta,
        "invalid": {"manual": None, "reason": ""},
        "counts": _counts(cases),
        "cases": cases,
    }
    # 파일 이름 순서 = 실행 순서다. 같은 밀리초에 두 번 올라와도 덮어쓰지 않게, 이미 있는 이름이면
    # 한 칸씩 민다. 확인과 생성 사이에 다른 요청이 끼지 않도록 배타 생성('x')으로 자리를 잡는다.
    stamp = int(time.time() * 1000)
    while True:
        run_id = f"a_{stamp}"
        try:
            with (directory / f"{run_id}.json").open("x", encoding="utf-8") as f:
                record["id"] = run_id
                json.dump(record, f, ensure_ascii=False, indent=2)
            break
        except FileExistsError:
            stamp += 1
        except OSError as exc:
            raise AutomationError(f"결과를 저장하지 못했습니다: {exc}") from exc
    return view(record, get_extras(suite)["holds"])


def list_suites() -> list[str]:
    base = settings.store_dir / "auto_runs"
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir() and _SUITE_RE.fullmatch(p.name))


#: 실행 목록에 싣는 요약 필드
SUMMARY_KEYS = ("id", "suite", "label", "created_at", "meta", "invalid", "counts", "raw_counts", "verdict")


def list_runs(suite: str) -> list[dict]:
    """실행 목록(오래된 순). 케이스 본문은 빼고 요약만."""
    return [{k: v for k, v in run.items() if k in SUMMARY_KEYS} for run in _load_runs(suite)]


def _run_path(suite: str, run_id: str) -> Path:
    if not _RUN_RE.fullmatch(str(run_id or "")):
        raise AutomationError("실행 ID 형식이 올바르지 않습니다.")
    return _suite_dir(suite) / f"{run_id}.json"


def _read_raw(suite: str, run_id: str) -> dict:
    record = _read_json(_run_path(suite, run_id), {})
    if not record:
        raise AutomationError("해당 실행을 찾을 수 없습니다.")
    return record


def read_run(suite: str, run_id: str) -> dict:
    """화면에 보이는 그대로의 실행 — 보류·무효·판정이 적용된 값."""
    return view(_read_raw(suite, run_id), get_extras(suite)["holds"])


def _load_runs(suite: str) -> list[dict]:
    """스위트의 모든 실행(오래된 순, 보이는 판정 적용). 파일마다 한 번만 읽는다."""
    directory = _suite_dir(suite)
    if not directory.is_dir():
        return []
    holds = get_extras(suite)["holds"]
    runs = []
    for path in sorted(directory.glob("a_*.json")):
        record = _read_json(path, {})
        if record:
            runs.append(view(record, holds))
    return runs


# ── 보이는 판정 — 보류 · 무효 · 실행 판정 ──────────────────
#   저장된 원래 결과(raw)는 건드리지 않고 읽을 때마다 계산한다.
#   보류를 나중에 걸어도 지난 실행에 바로 반영되고, 풀면 원래대로 돌아온다.


def view(record: dict, holds: dict | None = None) -> dict:
    holds = holds or {}
    cases = []
    for case in record.get("cases") or []:
        item = dict(case)
        item["raw_status"] = case["status"]
        item.setdefault("detail", "")
        if case["status"] == "fail" and not case.get("cause"):
            item["cause"] = classify(case.get("message") or "", case.get("detail") or "")
        item.setdefault("cause", "")
        hold = holds.get(case["key"])
        if hold:
            item["status"] = "blocked"
            item["hold_reason"] = hold.get("reason", "")
        cases.append(item)

    meta = {"app_version": "", "exit_code": None, **(record.get("meta") or {})}
    # 자동 무효는 보류를 덧씌우기 전 '결과 파일 그대로'로 계산한다. 환경이 망가졌는지는 기획 보류와
    # 무관하다 — 보류 하나로 과거 실행의 무효가 풀리면 그 실행이 비교 기준이 되어 거짓 '고쳐짐'이 뜬다.
    invalid = {"manual": None, "reason": "", **(record.get("invalid") or {})}
    raw_cases = [{**c, "status": c["raw_status"]} for c in cases]
    invalid["auto"] = _auto_invalid(raw_cases, meta["exit_code"])
    out = {**record, "meta": meta, "invalid": invalid, "cases": cases}
    out["raw_counts"] = _counts(record.get("cases") or [])
    out["counts"] = _counts(cases)
    out["verdict"] = verdict(out)
    return out


def is_invalid(record: dict) -> bool:
    """사람이 정한 값이 있으면 그것을, 없으면 자동 판정을 따른다."""
    invalid = record.get("invalid") or {}
    if invalid.get("manual") is not None:
        return bool(invalid["manual"])
    return bool(invalid.get("auto"))


def verdict(record: dict) -> dict:
    """실행 1회의 판정. 종료 코드 0 이나 '실패 0건'만으로 통과라고 하지 않는다.

    invalid     : 무효 — 환경·실행기 문제로 결과를 믿을 수 없음
    no_evidence : 확인한 TC 없음 — 전부 건너뜀·보류여도 종료 코드는 0 일 수 있다
    fail        : 실패 있음
    pass        : 통과 (확인 못 한 TC 가 있으면 건수를 함께 보인다)
    """
    counts = record.get("counts") or {}
    exit_code = (record.get("meta") or {}).get("exit_code")
    invalid = record.get("invalid") or {}
    judged = sum(counts.get(s, 0) for s in JUDGED)
    unchecked = sum(counts.get(s, 0) for s in STATUSES if s not in JUDGED)

    warnings = []
    fail = counts.get("fail", 0)
    if exit_code == 0 and fail:
        warnings.append("종료 코드는 0(성공)인데 실패가 있습니다 — 실행 스크립트가 실패를 삼키는지 확인하세요.")
    if exit_code == 0 and not judged:
        warnings.append("종료 코드는 0(성공)이지만 통과·실패로 확인한 TC 가 없습니다 — 초록으로 보여도 검증한 것이 없습니다.")
    if exit_code == 1 and not (record.get("raw_counts") or counts).get("fail", 0):
        warnings.append("종료 코드는 1(실패)인데 결과 파일엔 실패가 없습니다 — 결과 파일이 일부만 남았을 수 있습니다.")
    if exit_code in (2, 5):
        warnings.append(f"종료 코드 {exit_code}: {EXIT_CODES[exit_code]}")

    if is_invalid(record):
        code = "invalid"
        if invalid.get("manual"):
            reason = invalid.get("reason") or "사람이 무효로 표시"
        else:
            reason = invalid.get("auto") or ""
        label = f"무효 — {reason}" if reason else "무효"
    elif judged == 0:
        code, label = "no_evidence", "확인한 TC 없음"
    elif fail:
        code, label = "fail", f"실패 {fail}건"
    else:
        code = "pass"
        label = f"통과 {counts.get('pass', 0)}건" + (f" · 확인 못 함 {unchecked}건" if unchecked else "")

    return {
        "code": code,
        "label": label,
        "judged": judged,
        "unchecked": unchecked,
        "exit_meaning": EXIT_CODES.get(exit_code, "알 수 없는 종료 코드") if exit_code is not None else "",
        "warnings": warnings,
    }


def set_invalid(suite: str, run_id: str, invalid: bool | None, reason: str = "") -> dict:
    """사람이 무효 여부를 정한다. None 이면 자동 판정으로 되돌린다."""
    path = _run_path(suite, run_id)
    record = _read_raw(suite, run_id)
    current = {"manual": None, "reason": "", **(record.get("invalid") or {})}
    current.pop("auto", None)
    current["manual"] = None if invalid is None else bool(invalid)
    current["reason"] = str(reason or "").strip()[:200] if invalid else ""
    record["invalid"] = current
    _write_json_atomic(path, record)
    return read_run(suite, run_id)


# ── 스위트 부가 정보 — 판정 보류 · 결함 연결 ───────────────


def _extras_path(suite: str) -> Path:
    return _suite_dir(suite) / "_suite.json"


def get_extras(suite: str) -> dict:
    data = _read_json(_extras_path(suite), {})
    data = data if isinstance(data, dict) else {}
    return {"holds": dict(data.get("holds") or {}), "links": dict(data.get("links") or {})}


def _save_extras(suite: str, extras: dict) -> None:
    _write_json_atomic(_extras_path(suite), extras)


def _valid_key(key: str) -> str:
    key = str(key or "").strip()
    if not key or len(key) > 500:
        raise AutomationError("TC 키가 비어 있거나 너무 깁니다.")
    return key


def _update_extras(suite: str, change) -> dict:
    with _EXTRAS_LOCK:
        _suite_dir(suite, create=True)
        extras = get_extras(suite)
        change(extras)
        _save_extras(suite, extras)
        return extras


def set_hold(suite: str, key: str, reason: str) -> dict:
    """판정 보류 — 기획 답을 기다리는 등 '통과해도 믿으면 안 되는' TC.

    사유는 필수다. 사유 없는 보류는 아무도 풀지 않는다.
    """
    key = _valid_key(key)
    reason = str(reason or "").strip()[:200]
    if not reason:
        raise AutomationError("보류 사유를 적어 주세요(예: 기획 답변 대기).")
    entry = {"reason": reason, "at": local_now_str()}
    return _update_extras(suite, lambda e: e["holds"].__setitem__(key, entry))


def clear_hold(suite: str, key: str) -> dict:
    key = _valid_key(key)
    return _update_extras(suite, lambda e: e["holds"].pop(key, None))


def link_defect(suite: str, key: str, issue_id, url: str) -> dict:
    """결함 등록 뒤 TC 와 결함 번호를 잇는다 — '계속 실패'에서 등록됐는지 바로 보이게.

    링크 주소는 받지 않고 호출하는 쪽(서버)이 번호로 만든다 — 화면에 그대로 박히는 href 라서.
    """
    key = _valid_key(key)
    if isinstance(issue_id, bool) or not re.fullmatch(r"[0-9]{1,9}", str(issue_id)):
        raise AutomationError("결함 번호는 1 이상의 정수여야 합니다.")
    number = int(issue_id)
    if number <= 0:
        raise AutomationError("결함 번호는 1 이상의 정수여야 합니다.")
    entry = {"id": number, "url": url, "at": local_now_str()}
    return _update_extras(suite, lambda e: e["links"].__setitem__(key, entry))


def unlink_defect(suite: str, key: str) -> dict:
    """잘못 이었거나 결함이 닫힌 뒤 다시 실패할 때 — 연결을 끊어야 '결함 초안'이 다시 보인다."""
    key = _valid_key(key)
    return _update_extras(suite, lambda e: e["links"].pop(key, None))


# ── 지난 실행 대비 비교 ─────────────────────────────────


def compare(previous: dict | None, current: dict) -> dict:
    """두 실행을 비교해 '사람이 먼저 봐야 할 것'부터 나눈다.

    new_fail    : 지난번엔 통과(또는 없던 TC)였는데 이번에 실패 → 가장 먼저 볼 것
    still_fail  : 지난번에도 실패 → 이미 알려진 실패, 결함이 등록됐는지만 확인
    fixed       : 지난번엔 실패였는데 이번에 통과 → 결함을 닫아도 되는지 확인
    added/removed : TC 자체가 생기거나 사라짐 → 실패 0건이어도 범위가 줄었을 수 있다
    """
    before = {c["key"]: c for c in (previous or {}).get("cases") or []}
    now = {c["key"]: c for c in current.get("cases") or []}

    new_fail, still_fail, fixed = [], [], []
    for key, case in now.items():
        old = before.get(key)
        if case["status"] == "fail":
            (still_fail if old and old["status"] == "fail" else new_fail).append(case)
        elif case["status"] == "pass" and old and old["status"] == "fail":
            fixed.append(case)

    return {
        "previous_id": (previous or {}).get("id"),
        "current_id": current.get("id"),
        "new_fail": new_fail,
        "still_fail": still_fail,
        "fixed": fixed,
        "added": sorted(set(now) - set(before)) if previous else [],
        "removed": sorted(set(before) - set(now)),
    }


def compare_latest(suite: str, run_id: str | None = None) -> dict:
    """지정한 실행(없으면 최신)을 그 앞의 '유효한' 실행과 비교한다.

    무효 실행을 기준으로 삼으면 환경이 망가졌던 회차의 실패가 다음 회차에 '고쳐짐'으로,
    그 다음엔 다시 '새 실패'로 보인다 — 아무것도 바뀌지 않았는데 목록만 출렁인다.
    """
    runs = _load_runs(suite)
    if not runs:
        raise AutomationError("이 스위트에는 아직 올린 실행 결과가 없습니다.")
    ids = [r["id"] for r in runs]
    if run_id and run_id not in ids:
        # 없는 실행을 조용히 최신으로 바꾸면 다른 실행의 결과(엑셀 포함)를 내려보내게 된다.
        raise AutomationError("해당 실행을 찾을 수 없습니다.")
    index = ids.index(run_id) if run_id else len(ids) - 1
    current = runs[index]
    # 비교 기준은 '믿을 수 있고 실제로 확인한' 실행 — 무효와 '확인한 TC 없음'은 건너뛴다.
    # 확인한 TC 없음을 기준으로 삼으면 이미 알던 실패가 다음 실행에 '새 실패'로 올라온다.
    usable = [r for r in runs[:index] if r["verdict"]["code"] not in ("invalid", "no_evidence")]
    previous = usable[-1] if usable else None
    skipped = sum(1 for r in runs[:index] if previous is None or r["id"] > previous["id"])

    result = compare(previous, current)
    links = get_extras(suite)["links"]
    for bucket in ("new_fail", "still_fail", "fixed"):
        for case in result[bucket]:
            if case["key"] in links:
                case["defect"] = links[case["key"]]
    before_version = (previous or {}).get("meta", {}).get("app_version", "")
    now_version = current["meta"]["app_version"]
    result.update(
        {
            "previous": {k: previous.get(k) for k in ("id", "label", "created_at")} if previous else None,
            "verdict": current["verdict"],
            "meta": current["meta"],
            "invalid": current["invalid"],
            "skipped_invalid": skipped,  # 건너뛴 무효·확인 없음 실행 수
            "version_changed": bool(previous and before_version != now_version),
            "previous_version": before_version,
            "blocked": [c for c in current["cases"] if c["status"] == "blocked"],
            "keys": [c["key"] for c in current["cases"]],  # 통과한 TC 도 화면에서 보류할 수 있게
        }
    )
    return result


# ── 불안정 TC 모음 ─────────────────────────────────────


def flaky(suite: str, window: int = 10, min_flips: int = 2) -> list[dict]:
    """최근 `window` 번 실행에서 통과↔실패가 `min_flips` 번 이상 뒤바뀐 TC.

    '실패율'이 아니라 '뒤바뀐 횟수'로 센다. 매번 실패하는 TC 는 불안정한 게 아니라
    고장 난 것이고(still_fail 로 이미 보인다), 가끔만 실패하는 TC 가 재시도에 묻히기 쉽다.
    skip·xfail·blocked 는 판정을 하지 않은 것이라 뒤바뀜 계산에서 건너뛴다.
    """
    window = max(2, min(int(window), 100))
    # 무효 실행의 실패는 TC 가 흔들린 게 아니라 환경이 망가진 것이다 — 뒤바뀜으로 세지 않는다.
    runs = [r for r in _load_runs(suite) if not is_invalid(r)][-window:]
    history: dict[str, list[str]] = {}
    names: dict[str, dict] = {}
    for index, run in enumerate(runs):
        for case in run.get("cases") or []:
            history.setdefault(case["key"], ["-"] * len(runs))[index] = case["status"]
            names[case["key"]] = case

    items = []
    for key, marks in history.items():
        judged = [m for m in marks if m in ("pass", "fail")]
        flips = sum(1 for a, b in zip(judged, judged[1:], strict=False) if a != b)
        if flips >= min_flips:
            fails = judged.count("fail")
            message = ""
            for run in reversed(runs):
                hit = next((c for c in run.get("cases") or [] if c["key"] == key), None)
                if hit and hit["status"] == "fail":
                    message = hit["message"]
                    break
            items.append(
                {
                    "key": key,
                    "name": names[key]["name"],
                    "group": names[key]["group"],
                    "flips": flips,
                    "fails": fails,
                    "judged": len(judged),
                    "history": "".join({"pass": "P", "fail": "F"}.get(m, "·") for m in marks),
                    "last_message": message,
                }
            )
    items.sort(key=lambda x: (-x["flips"], -x["fails"], x["key"]))
    return items


# ── 결함 초안 ─────────────────────────────────────────


def defect_draft(suite: str, run_id: str, key: str) -> dict:
    """실패 TC 하나로 결함 초안을 만든다. 등록은 하지 않는다 — 기존 2단계 등록으로 넘긴다.

    [재현 절차]는 일부러 비워 둔다. 자동화 로그로 채우면 '사람이 재현해 봤는지'가 가려진다.
    비어 있으면 미리보기 단계에서 경고가 뜬다.
    """
    key = _valid_key(key)
    runs = _load_runs(suite)
    ids = [r["id"] for r in runs]
    if run_id not in ids:
        raise AutomationError("해당 실행을 찾을 수 없습니다.")
    run = runs[ids.index(run_id)]
    case = next((c for c in run["cases"] if c["key"] == key), None)
    if case is None:
        raise AutomationError("이 실행에 그 TC 가 없습니다.")
    if case["raw_status"] != "fail":
        raise AutomationError("실패한 TC 만 결함 초안을 만들 수 있습니다.")

    recent = [r for r in runs[: ids.index(run_id) + 1] if not is_invalid(r)][-10:]
    marks = []
    for r in recent:
        hit = next((c for c in r["cases"] if c["key"] == key), None)
        marks.append({"pass": "P", "fail": "F"}.get(hit["raw_status"], "·") if hit else "-")

    meta = run["meta"]
    lines = [
        "[재현 절차]",
        "",
        "",
        "[기대 결과]",
        "",
        "",
        "[실제 결과]",
        case["message"] or "(실패 메시지 없음)",
        "",
        "[환경]",
        f"스위트: {suite}",
        f"실행: {run['id']} ({run['created_at']})" + (f" · {run['label']}" if run.get("label") else ""),
        f"앱 버전: {meta['app_version'] or '(기록 없음)'}",
        f"TC: {key}",
        "",
        "[자동화 참고]",
        f"원인 추정: {CAUSE_LABELS.get(case['cause'], '원인 미상')} — 규칙으로 고른 값이라 확인이 필요합니다",
        f"최근 이력(오래된→최근): {''.join(marks)}",
    ]
    if case["detail"] and case["detail"] != case["message"]:
        lines += ["", "[실패 상세 — 앞부분]", case["detail"][:1500]]
    return {
        "subject": f"[자동화] {case['name']}"[:200],
        "description": "\n".join(lines),
        "key": key,
    }
