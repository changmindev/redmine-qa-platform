"""자동화 실행 결과 API — 업로드 · 목록 · 지난 실행 대비 비교 · 불안정 TC
· 무효 표시 · 판정 보류 · 결함 초안/연결 · 엑셀 내보내기."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, send_file

from ..services import automation, excel, redmine
from .common import BadRequest, json_body

bp = Blueprint("automation", __name__, url_prefix="/api/auto")


@bp.post("/runs")
def upload_run():
    """JUnit XML 한 개를 실행 1회로 저장하고, 앞 실행과의 비교를 함께 돌려준다.

    CI 에서도 그대로 부를 수 있게 multipart 업로드만 받는다. 종료 코드를 함께 보내면
    '종료 코드 0 인데 확인한 TC 없음' 같은 어긋남을 잡아 준다:
      pytest --junitxml=r.xml; code=$?
      curl -F suite=web -F file=@r.xml -F exit_code=$code -F app_version=1.4.2 http://<허브>/api/auto/runs
    """
    upload = request.files.get("file")
    if upload is None:
        raise BadRequest("JUnit XML 파일을 첨부하세요(file).")
    suite = request.form.get("suite") or ""
    record = automation.save_run(
        suite,
        upload.read(),
        label=request.form.get("label") or "",
        app_version=request.form.get("app_version") or "",
        exit_code=request.form.get("exit_code"),
    )
    return jsonify(
        {
            "run": {k: record[k] for k in automation.SUMMARY_KEYS},
            "compare": automation.compare_latest(record["suite"], record["id"]),
        }
    )


@bp.get("/suites")
def suites():
    return jsonify({"suites": automation.list_suites()})


@bp.get("/runs")
def runs():
    suite = request.args.get("suite") or ""
    return jsonify({"suite": suite, "runs": automation.list_runs(suite)})


@bp.get("/compare")
def compare():
    suite = request.args.get("suite") or ""
    return jsonify(automation.compare_latest(suite, request.args.get("run_id") or None))


@bp.get("/flaky")
def flaky():
    suite = request.args.get("suite") or ""
    try:
        window = int(request.args.get("window") or 10)
        min_flips = int(request.args.get("min_flips") or 2)
    except ValueError as exc:
        raise BadRequest("window·min_flips 는 숫자여야 합니다.") from exc
    return jsonify(
        {
            "suite": suite,
            "window": window,
            "min_flips": min_flips,
            "items": automation.flaky(suite, window=window, min_flips=max(1, min_flips)),
        }
    )


@bp.post("/runs/<run_id>/invalid")
def mark_invalid(run_id: str):
    """무효 표시. {"suite", "invalid": true|false|null, "reason"} — null 이면 자동 판정으로 되돌린다."""
    data = json_body()
    value = data.get("invalid")
    if not (type(value) is bool or value is None):  # 1·0 은 bool 이 아니다 — 사유 검사를 건너뛰지 않게
        raise BadRequest("invalid 는 true · false · null 중 하나여야 합니다.")
    if value is True and not str(data.get("reason") or "").strip():
        raise BadRequest("무효로 표시하는 이유를 적어 주세요.")
    record = automation.set_invalid(str(data.get("suite") or ""), run_id, value, data.get("reason") or "")
    return jsonify({k: record[k] for k in automation.SUMMARY_KEYS})


@bp.get("/holds")
def holds():
    suite = request.args.get("suite") or ""
    return jsonify({"suite": suite, "holds": automation.get_extras(suite)["holds"]})


@bp.post("/holds")
def add_hold():
    data = json_body()
    extras = automation.set_hold(str(data.get("suite") or ""), data.get("key") or "", data.get("reason") or "")
    return jsonify({"holds": extras["holds"]})


@bp.post("/holds/delete")
def delete_hold():
    data = json_body()
    extras = automation.clear_hold(str(data.get("suite") or ""), data.get("key") or "")
    return jsonify({"holds": extras["holds"]})


@bp.post("/defect_draft")
def defect_draft():
    """실패 TC → 결함 초안. 등록은 /api/redmine_issue/preview → /api/redmine_issue 2단계로 한다."""
    data = json_body()
    return jsonify(
        automation.defect_draft(str(data.get("suite") or ""), str(data.get("run_id") or ""), data.get("key") or "")
    )


@bp.post("/links")
def add_link():
    """등록된 결함을 TC 에 잇는다. 링크 주소는 서버가 Redmine 주소와 번호로 만든다."""
    data = json_body()
    issue_id = data.get("issue_id")
    extras = automation.link_defect(
        str(data.get("suite") or ""), data.get("key") or "", issue_id, redmine.issue_url(issue_id)
    )
    return jsonify({"links": extras["links"]})


@bp.post("/links/delete")
def delete_link():
    data = json_body()
    extras = automation.unlink_defect(str(data.get("suite") or ""), data.get("key") or "")
    return jsonify({"links": extras["links"]})


@bp.get("/export.xlsx")
def export_xlsx():
    suite = request.args.get("suite") or ""
    diff = automation.compare_latest(suite, request.args.get("run_id") or None)
    run = automation.read_run(suite, diff["current_id"])
    links = automation.get_extras(suite)["links"]
    for case in run["cases"]:
        if case["key"] in links:
            case["defect"] = links[case["key"]]
    stream = excel.build_auto_workbook(run, diff, automation.CAUSE_LABELS)
    return send_file(
        stream,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=f"{run['suite']}_{run['id']}.xlsx",
    )
