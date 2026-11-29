"""자동화 결과 2차 — 실행 판정 · 원인 추정 · 무효 실행 · 판정 보류 · 결함 초안/연결 · 엑셀."""

from __future__ import annotations

import io
import json

import openpyxl
import pytest

from redmine_report.services import automation

ENV = "WebDriverException: session not created: ECONNREFUSED 127.0.0.1:4723"
SCRIPT = "NoSuchElementError: no such element: Unable to locate element #login"
PRODUCT = "AssertionError: Expected: 515 Received: 514"


def junit(**cases) -> bytes:
    """{"이름": "pass" | "skip" | "xfail" | ("fail", 메시지)} → JUnit XML."""
    body = []
    for name, spec in cases.items():
        status, message = (spec, PRODUCT) if isinstance(spec, str) else spec
        inner = {
            "pass": "",
            "fail": f'<failure message="{message}">at line 12\nstack</failure>',
            "skip": '<skipped message="slow"/>',
            "xfail": '<skipped type="pytest.xfail" message="D-01"/>',
        }[status]
        body.append(f'<testcase classname="app.spec" name="{name}" time="0.1">{inner}</testcase>')
    return f'<testsuite name="e2e">{"".join(body)}</testsuite>'.encode()


def key(name: str) -> str:
    return f"app.spec::{name}"


# ── 실행 판정 ─────────────────────────────────────────


def test_all_skipped_with_exit_zero_is_not_a_pass(data_dir):
    run = automation.save_run("web", junit(a="skip", b="skip"), exit_code="0")
    assert run["verdict"]["code"] == "no_evidence"
    assert run["verdict"]["label"] == "확인한 TC 없음"
    assert run["verdict"]["exit_meaning"] == "모든 테스트 통과"


def test_pass_reports_unchecked_count(data_dir):
    run = automation.save_run("web", junit(a="pass", b="pass", c="skip"))
    assert run["verdict"]["code"] == "pass"
    assert run["verdict"]["label"] == "통과 2건 · 확인 못 함 1건"


@pytest.mark.parametrize(
    ("cases", "exit_code", "warning"),
    [
        ({"a": "fail"}, 0, "실패를 삼키는지"),
        ({"a": "pass"}, 1, "일부만 남았을"),
        ({"a": "pass"}, 2, "중단"),
    ],
)
def test_exit_code_mismatch_warns(data_dir, cases, exit_code, warning):
    run = automation.save_run("web", junit(**cases), exit_code=exit_code)
    assert any(warning in w for w in run["verdict"]["warnings"])


def test_consistent_exit_code_has_no_warning(data_dir):
    assert automation.save_run("web", junit(a="fail"), exit_code=1)["verdict"]["warnings"] == []
    assert automation.save_run("web", junit(a="pass"), exit_code=0)["verdict"]["warnings"] == []


@pytest.mark.parametrize("bad", ["abc", "-1", "256"])
def test_exit_code_must_be_byte(data_dir, bad):
    with pytest.raises(automation.AutomationError):
        automation.save_run("web", junit(a="pass"), exit_code=bad)


def test_unknown_exit_code_is_named(data_dir):
    run = automation.save_run("web", junit(a="fail"), exit_code=137)
    assert run["verdict"]["exit_meaning"] == "알 수 없는 종료 코드"


# ── 원인 추정 ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("message", "cause"),
    [
        (ENV, "env"),
        ("adb: device offline", "env"),
        ("page.goto: net::ERR_NAME_NOT_RESOLVED", "env"),
        (SCRIPT, "script"),
        ("TimeoutError: waiting for locator('#save')", "script"),
        ("AttributeError: 'NoneType' object has no attribute 'click'", "script"),
        (PRODUCT, "product"),
        ("expect(received).toHaveText(expected)", "product"),
        ("무언가 이상함", "unknown"),
    ],
)
def test_classify(message, cause):
    assert automation.classify(message) == cause


def test_env_rule_wins_over_symptom():
    # 서버가 죽어서 요소도 못 찾은 경우 — 먼저 볼 곳은 환경이다
    assert automation.classify("no such element", "caused by: connection refused") == "env"


def test_cause_only_on_failures(data_dir):
    run = automation.save_run("web", junit(a="pass", b=("fail", SCRIPT)))
    causes = {c["name"]: c["cause"] for c in run["cases"]}
    assert causes == {"a": "", "b": "script"}


# ── 무효 실행 ─────────────────────────────────────────


def test_mostly_env_failures_make_run_invalid(data_dir):
    run = automation.save_run("web", junit(a=("fail", ENV), b=("fail", ENV), c="pass"))
    assert run["verdict"]["code"] == "invalid"
    assert "환경 실패" in run["verdict"]["label"]


def test_few_env_failures_keep_run_valid(data_dir):
    run = automation.save_run("web", junit(a=("fail", ENV), b="pass", c="pass"))
    assert run["verdict"]["code"] == "fail"


@pytest.mark.parametrize("code", [3, 4])
def test_runner_error_exit_codes_make_run_invalid(data_dir, code):
    assert automation.save_run("web", junit(a="pass"), exit_code=code)["verdict"]["code"] == "invalid"


def test_invalid_run_is_skipped_as_comparison_baseline(data_dir):
    automation.save_run("web", junit(a="pass", b="fail"))
    broken = automation.save_run("web", junit(a=("fail", ENV), b=("fail", ENV)))
    latest = automation.save_run("web", junit(a="pass", b="fail"))

    diff = automation.compare_latest("web")
    assert diff["current_id"] == latest["id"]
    assert diff["previous_id"] != broken["id"]
    assert diff["skipped_invalid"] == 1
    # 무효 실행을 기준으로 삼았다면 a 는 '고쳐짐', b 는 '계속 실패'로 보였을 것이다
    assert diff["fixed"] == []
    assert [c["name"] for c in diff["still_fail"]] == ["b"]


def test_invalid_runs_do_not_count_as_flips(data_dir):
    for spec in ["pass", ("fail", ENV), "pass", ("fail", ENV), "pass"]:
        automation.save_run("web", junit(t=spec, u="pass"))
    assert automation.flaky("web", min_flips=1) == []


def test_manual_invalid_overrides_and_can_be_reset(data_dir):
    run = automation.save_run("web", junit(a="fail"))
    marked = automation.set_invalid("web", run["id"], True, "스테이징 DB 초기화 중")
    assert marked["verdict"]["code"] == "invalid"
    assert "스테이징 DB" in marked["verdict"]["label"]

    # 자동 무효인 실행을 사람이 유효로 되돌릴 수 있다
    broken = automation.save_run("web", junit(a=("fail", ENV)))
    assert automation.set_invalid("web", broken["id"], False)["verdict"]["code"] == "fail"
    assert automation.set_invalid("web", broken["id"], None)["verdict"]["code"] == "invalid"


# ── 판정 보류 ─────────────────────────────────────────


def test_held_case_is_blocked_even_when_automation_passes(data_dir):
    automation.set_hold("web", key("a"), "기획 답변 대기")
    run = automation.save_run("web", junit(a="pass", b="pass"))
    case = next(c for c in run["cases"] if c["name"] == "a")
    assert (case["status"], case["raw_status"], case["hold_reason"]) == ("blocked", "pass", "기획 답변 대기")
    assert run["counts"]["pass"] == 1 and run["counts"]["blocked"] == 1
    assert run["raw_counts"]["pass"] == 2


def test_hold_applies_to_past_runs_and_raw_is_kept(data_dir):
    run = automation.save_run("web", junit(a="pass"))
    automation.set_hold("web", key("a"), "기획 답변 대기")
    assert automation.read_run("web", run["id"])["verdict"]["code"] == "no_evidence"
    stored = json.loads((data_dir / "store" / "auto_runs" / "web" / f"{run['id']}.json").read_text())
    assert stored["cases"][0]["status"] == "pass"

    automation.clear_hold("web", key("a"))
    assert automation.read_run("web", run["id"])["verdict"]["code"] == "pass"


def test_held_failure_is_not_a_new_failure(data_dir):
    automation.save_run("web", junit(a="pass"))
    automation.save_run("web", junit(a="fail"))
    automation.set_hold("web", key("a"), "기획 답변 대기")
    diff = automation.compare_latest("web")
    assert diff["new_fail"] == []
    assert [c["name"] for c in diff["blocked"]] == ["a"]


def test_hold_requires_reason(data_dir):
    with pytest.raises(automation.AutomationError):
        automation.set_hold("web", key("a"), "  ")


def test_extras_file_is_not_listed_as_a_run(data_dir):
    automation.set_hold("web", key("a"), "대기")
    automation.save_run("web", junit(a="pass"))
    assert len(automation.list_runs("web")) == 1


def test_old_run_files_without_new_fields_still_read(data_dir):
    folder = data_dir / "store" / "auto_runs" / "web"
    folder.mkdir(parents=True)
    old = {
        "id": "a_1700000000000",
        "suite": "web",
        "label": "",
        "created_at": "2026-11-01 10:00",
        "counts": {"pass": 0, "fail": 1, "skip": 0, "xfail": 0},
        "cases": [{"key": "k", "name": "k", "group": "", "status": "fail", "message": SCRIPT, "duration": 0}],
    }
    (folder / "a_1700000000000.json").write_text(json.dumps(old), encoding="utf-8")
    run = automation.read_run("web", "a_1700000000000")
    assert run["cases"][0]["cause"] == "script"
    assert run["meta"] == {"app_version": "", "exit_code": None}
    assert run["verdict"]["code"] == "fail"


# ── 결함 초안 · 연결 ───────────────────────────────────


def test_defect_draft_leaves_repro_empty_and_carries_context(data_dir):
    automation.save_run("web", junit(a="pass"))
    run = automation.save_run("web", junit(a="fail"), app_version="1.4.2", label="main abc123")
    draft = automation.defect_draft("web", run["id"], key("a"))

    assert draft["subject"] == "[자동화] a"
    desc = draft["description"]
    assert desc.startswith("[재현 절차]\n\n\n[기대 결과]")
    assert PRODUCT in desc and "앱 버전: 1.4.2" in desc and "main abc123" in desc
    assert "최근 이력(오래된→최근): PF" in desc
    assert "원인 추정: 제품 결함 의심" in desc


def test_defect_draft_only_for_failures(data_dir):
    run = automation.save_run("web", junit(a="pass"))
    with pytest.raises(automation.AutomationError):
        automation.defect_draft("web", run["id"], key("a"))
    with pytest.raises(automation.AutomationError):
        automation.defect_draft("web", run["id"], key("없음"))


def test_linked_defect_shows_on_still_failing_case(data_dir):
    automation.save_run("web", junit(a="fail"))
    automation.link_defect("web", key("a"), 321, "https://redmine.test/issues/321")
    automation.save_run("web", junit(a="fail"))
    (case,) = automation.compare_latest("web")["still_fail"]
    assert case["defect"]["id"] == 321


def test_link_rejects_non_numbers(data_dir):
    with pytest.raises(automation.AutomationError):
        automation.link_defect("web", key("a"), "abc", "")
    with pytest.raises(automation.AutomationError):
        automation.link_defect("web", key("a"), True, "")  # int(True) == 1 로 새지 않게


# ── API ──────────────────────────────────────────────


def upload(client, suite, data, **form):
    return client.post(
        "/api/auto/runs",
        data={"suite": suite, "file": (io.BytesIO(data), "r.xml"), **form},
        content_type="multipart/form-data",
    )


def test_upload_accepts_exit_code_and_version(client):
    body = upload(client, "web", junit(a="skip"), exit_code="0", app_version="2.0.0").get_json()
    assert body["run"]["verdict"]["code"] == "no_evidence"
    assert body["run"]["meta"]["app_version"] == "2.0.0"
    assert upload(client, "web", junit(a="pass"), exit_code="x").status_code == 400


def test_compare_reports_version_change(client):
    upload(client, "web", junit(a="pass"), app_version="1.0")
    body = upload(client, "web", junit(a="pass"), app_version="1.1").get_json()
    assert body["compare"]["version_changed"] is True
    assert body["compare"]["previous_version"] == "1.0"


def test_invalid_endpoint_requires_reason(client):
    run_id = upload(client, "web", junit(a="fail")).get_json()["run"]["id"]
    url = f"/api/auto/runs/{run_id}/invalid"
    assert client.post(url, json={"suite": "web", "invalid": True}).status_code == 400
    assert client.post(url, json={"suite": "web", "invalid": "yes"}).status_code == 400
    body = client.post(url, json={"suite": "web", "invalid": True, "reason": "VPN 끊김"}).get_json()
    assert body["verdict"]["code"] == "invalid"
    assert client.post("/api/auto/runs/../invalid", json={"suite": "web", "invalid": None}).status_code in (400, 404)


def test_hold_endpoints_roundtrip(client):
    assert client.post("/api/auto/holds", json={"suite": "web", "key": "k"}).status_code == 400
    client.post("/api/auto/holds", json={"suite": "web", "key": "k", "reason": "대기"})
    assert "k" in client.get("/api/auto/holds?suite=web").get_json()["holds"]
    client.post("/api/auto/holds/delete", json={"suite": "web", "key": "k"})
    assert client.get("/api/auto/holds?suite=web").get_json()["holds"] == {}
    assert client.post("/api/auto/holds", json={"suite": "../x", "key": "k", "reason": "r"}).status_code == 400


def test_defect_draft_then_existing_two_step_preview(client):
    run_id = upload(client, "web", junit(a="fail")).get_json()["run"]["id"]
    draft = client.post("/api/auto/defect_draft", json={"suite": "web", "run_id": run_id, "key": key("a")}).get_json()
    preview = client.post(
        "/api/redmine_issue/preview", json={"subject": draft["subject"], "description": draft["description"]}
    ).get_json()
    # 초안의 [재현 절차]는 비어 있으므로 미리보기에서 사람에게 경고가 간다
    assert any("재현 절차" in w for w in preview["warnings"])
    assert preview["confirm_token"]


def test_link_endpoint(client):
    upload(client, "web", junit(a="fail"))
    body = client.post("/api/auto/links", json={"suite": "web", "key": key("a"), "issue_id": 7}).get_json()
    assert body["links"][key("a")]["id"] == 7
    assert client.post("/api/auto/links", json={"suite": "web", "key": key("a"), "issue_id": 0}).status_code == 400


def test_export_xlsx(client):
    upload(client, "web", junit(a="pass", b="fail"))
    client.post("/api/auto/holds", json={"suite": "web", "key": key("c"), "reason": "기획 대기"})
    upload(client, "web", junit(a="fail", b="fail", c="pass", **{"=1+1": "pass"}), app_version="1.2")
    client.post("/api/auto/links", json={"suite": "web", "key": key("b"), "issue_id": 99})

    res = client.get("/api/auto/export.xlsx?suite=web")
    assert res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(res.data))
    assert wb.sheetnames == ["결과", "요약"]
    ws = wb["결과"]
    rows = {r[1]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    assert rows["a"][2:5] == ("Fail", "Fail", "새 실패")
    assert rows["b"][4] == "계속 실패" and rows["b"][8] == "#99"
    assert rows["c"][2:4] == ("Pass", "Blocked") and rows["c"][6] == "기획 대기"
    # 테스트 이름이 '=' 로 시작해도 수식으로 저장되지 않는다
    assert any(str(name).startswith("'=") for name in rows)
    assert ws.auto_filter.ref and ws.freeze_panes == "C2"
    assert any("Blocked" in dv.formula1 for dv in ws.data_validations.dataValidation)

    summary = {r[0]: r[1] for r in wb["요약"].iter_rows(values_only=True) if r and r[0]}
    assert summary["앱 버전"] == "1.2"
    assert summary["실행 판정"] == "실패 2건"
    assert str(summary["Fail"]).startswith("=COUNTIF(결과!D2:D")


def test_export_without_runs_is_400(client):
    assert client.get("/api/auto/export.xlsx?suite=web").status_code == 400


# ── UI 확인에서 나온 수정 ─────────────────────────────


def test_exit_zero_without_judged_cases_warns(data_dir):
    run = automation.save_run("web", junit(a="skip"), exit_code=0)
    assert any("확인한 TC 가 없습니다" in w for w in run["verdict"]["warnings"])


def test_auto_invalid_ignores_holds(data_dir):
    # 무효(환경)는 결과 파일 그대로 판단한다. 보류 하나로 과거 무효가 풀리면 그 실행이 비교 기준이
    # 되어 거짓 '고쳐짐'이 뜬다(리뷰에서 재현된 경우).
    automation.save_run("web", junit(a="pass", b="pass", c="pass", d="pass"))
    broken = automation.save_run("web", junit(a="pass", b="pass", c=("fail", ENV), d=("fail", ENV)))
    automation.save_run("web", junit(a="pass", b="pass", c="pass", d="pass"))
    automation.set_hold("web", key("c"), "대기")

    assert automation.read_run("web", broken["id"])["verdict"]["code"] == "invalid"
    assert "결과 파일 기준" in automation.read_run("web", broken["id"])["verdict"]["label"]
    diff = automation.compare_latest("web")
    assert diff["fixed"] == [] and diff["skipped_invalid"] == 1


def test_no_evidence_run_is_not_a_baseline(data_dir):
    automation.save_run("web", junit(a="fail"))
    automation.save_run("web", junit(a="skip"), exit_code=0)
    automation.save_run("web", junit(a="fail"))
    diff = automation.compare_latest("web")
    assert diff["new_fail"] == []
    assert [c["name"] for c in diff["still_fail"]] == ["a"]


def test_unknown_run_id_is_an_error_not_latest(data_dir, client):
    automation.save_run("web", junit(a="pass"))
    with pytest.raises(automation.AutomationError):
        automation.compare_latest("web", "a_0000000000")
    assert client.get("/api/auto/export.xlsx?suite=web&run_id=a_0000000000").status_code == 400


@pytest.mark.parametrize("name", [".", ".."])
def test_dot_suite_names_rejected(data_dir, name):
    with pytest.raises(automation.AutomationError):
        automation.validate_suite(name)


def test_reading_does_not_create_suite(client):
    client.get("/api/auto/runs?suite=spam-001")
    assert client.get("/api/auto/suites").get_json()["suites"] == []


def test_invalid_flag_must_be_bool(client):
    run_id = upload(client, "web", junit(a="fail")).get_json()["run"]["id"]
    res = client.post(f"/api/auto/runs/{run_id}/invalid", json={"suite": "web", "invalid": 1})
    assert res.status_code == 400


def test_exit_one_warning_survives_hold_on_passing_case(data_dir):
    automation.set_hold("web", key("a"), "대기")
    run = automation.save_run("web", junit(a="pass", b="pass"), exit_code=1)
    assert any("일부만 남았을" in w for w in run["verdict"]["warnings"])


def test_link_url_is_built_by_server_and_can_be_removed(client):
    upload(client, "web", junit(a="fail"))
    body = client.post(
        "/api/auto/links", json={"suite": "web", "key": key("a"), "issue_id": 5, "url": "javascript:alert(1)"}
    ).get_json()
    assert body["links"][key("a")]["url"] == "https://redmine.test/issues/5"
    body = client.post("/api/auto/links/delete", json={"suite": "web", "key": key("a")}).get_json()
    assert body["links"] == {}


def test_export_strips_control_characters(client):
    upload(client, "web", junit(a="fail"), label="nightly\x1b[0m")
    client.post("/api/auto/holds", json={"suite": "web", "key": key("b"), "reason": "대기\x07"})
    assert client.get("/api/auto/export.xlsx?suite=web").status_code == 200


def test_concurrent_holds_are_not_lost(data_dir):
    import threading

    threads = [
        threading.Thread(target=automation.set_hold, args=("web", f"k{i}", "대기")) for i in range(16)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(automation.get_extras("web")["holds"]) == 16


def test_concurrent_uploads_in_same_millisecond_all_saved(data_dir, monkeypatch):
    import threading

    monkeypatch.setattr(automation.time, "time", lambda: 1_700_000_000.0)
    threads = [threading.Thread(target=automation.save_run, args=("web", junit(a="pass"))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(automation.list_runs("web")) == 8


def test_export_names_previous_run_for_humans(client):
    upload(client, "web", junit(a="pass"), label="build #41")
    upload(client, "web", junit(a="pass"))
    wb = openpyxl.load_workbook(io.BytesIO(client.get("/api/auto/export.xlsx?suite=web").data))
    summary = {r[0]: r[1] for r in wb["요약"].iter_rows(values_only=True) if r and r[0]}
    assert summary["비교한 앞 실행"].endswith("build #41")
    assert not summary["비교한 앞 실행"].startswith("a_")
