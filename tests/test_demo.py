"""데모 모드 — Redmine 서버·Claude 없이 세 화면이 예시 데이터로 도는지.

demo.install() 은 모듈 속성을 직접 바꾼다. 테스트가 끝나면 원래대로 돌아오도록
바뀔 속성을 먼저 monkeypatch 에 같은 값으로 등록해 둔다(종료 시 이 값으로 되돌린다).
"""

from __future__ import annotations

import pytest

from redmine_report.config import settings
from redmine_report.services import ai, demo, redmine


@pytest.fixture()
def demo_client(monkeypatch, tmp_path):
    for module, name in (
        (redmine, "_request"),
        (redmine, "issue_url"),
        (ai, "_generate"),
        (ai, "backend_status"),
        (ai, "describe_image"),
    ):
        monkeypatch.setattr(module, name, getattr(module, name))
    for name in ("data_dir", "report_output_dir", "redmine_url", "redmine_api_key", "project_id"):
        monkeypatch.setattr(settings, name, getattr(settings, name))
    monkeypatch.setattr(demo.tempfile, "mkdtemp", lambda prefix="": str(tmp_path))
    monkeypatch.setattr(demo.time, "sleep", lambda s: None)

    demo.install()

    from redmine_report import create_app
    from redmine_report.api import testcases as tc_api
    from redmine_report.api.common import clear_all_caches

    clear_all_caches()
    tc_api._USED_TOKENS.clear()
    tc_api._tracker_ids.clear()
    return create_app(TESTING=True).test_client()


def test_report_uses_loyalhub_defect_records(demo_client):
    body = demo_client.get("/api/report?months=3").get_json()
    assert body["stats"]["total"] == 25
    versions = demo_client.get("/api/versions").get_json()["versions"]
    assert [v["name"] for v in versions] == ["v1.1", "v1.0"]


def test_issue_detail_cites_its_source(demo_client):
    issue = redmine.fetch_issue(17)
    assert issue["status"]["name"] == settings.status_new  # D-17 은 기록상 미수정
    assert "D-17" in issue["description"]


def test_generation_works_without_claude(demo_client):
    card = demo_client.get("/api/tc_generate?issue_id=12").get_json()
    cases = card["result"]["cases"]
    # 근거는 이슈 본문 원문을 인용한다(D-12 의 '기대' 줄)
    assert cases[0]["evidence"] == "세로 스크롤만 생긴다"
    assert "390px" in cases[0]["procedure"]
    assert any(not c["evidence"] for c in cases)  # 본문에 근거 없는 케이스는 '검수 필요'로


def test_defect_registration_is_simulated_not_sent(demo_client):
    body = {"subject": "데모 결함", "description": "[재현 절차]\n1. 열기\n\n[실제 결과]\n흰 화면"}
    token = demo_client.post("/api/redmine_issue/preview", json=body).get_json()["confirm_token"]
    res = demo_client.post("/api/redmine_issue", json={**body, "confirm_token": token, "confirmed": True})
    assert res.get_json()["id"] == 101
    assert res.get_json()["url"] == ""  # 존재하지 않는 서버로 가는 링크를 만들지 않는다


def test_automation_examples_are_seeded(demo_client):
    assert demo_client.get("/api/auto/suites").get_json()["suites"] == ["loyalhub-e2e", "nightly-smoke"]
    cmp = demo_client.get("/api/auto/compare?suite=loyalhub-e2e").get_json()
    assert cmp["verdict"]["code"] == "fail" and cmp["blocked"]
    flaky = demo_client.get("/api/auto/flaky?suite=loyalhub-e2e").get_json()["items"]
    assert [x["name"] for x in flaky] == ["뒤로 가면 보던 자리로 돌아온다"]
    smoke = demo_client.get("/api/auto/compare?suite=nightly-smoke").get_json()
    assert smoke["verdict"]["code"] == "no_evidence"


def test_pages_show_demo_banner(demo_client, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    for path in ("/", "/testcases", "/automation"):
        assert "데모 모드" in demo_client.get(path).get_data(as_text=True)
