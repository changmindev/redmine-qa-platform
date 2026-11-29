"""처음 실행을 도와주는 설치 스크립트 (start.bat / start.sh 가 호출한다).

왜 배치 파일이 아니라 파이썬인가
--------------------------------
cmd.exe 는 .bat 파일의 바이트를 '현재 콘솔 코드페이지'로 읽는다.
한국어 Windows 는 보통 949, 어떤 환경은 65001(UTF-8)이라 어느 인코딩으로 저장해도
누군가의 화면에서는 한글이 깨진다. 그래서 배치 파일에는 영문만 두고,
한글 안내는 전부 여기(파이썬)에서 출력한다.
파이썬은 콘솔 코드페이지에 맞춰 알아서 인코딩하므로 어디서든 안 깨진다.

    python tools/bootstrap.py          # 준비 후 서버 실행 (.env 가 없으면 데모/설정 중 고른다)
    python tools/bootstrap.py --demo   # Redmine·Claude 없이 예시 데이터로 실행 (.env 불필요)
    python tools/bootstrap.py --setup  # 준비만 하고 종료
"""

from __future__ import annotations

import contextlib
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
VENV_PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
ENV_FILE = ROOT / ".env"
ENV_SAMPLE = ROOT / ".env.example"

LINE = "=" * 52


def say(message: str = "") -> None:
    """콘솔이 표현하지 못하는 글자가 있어도 죽지 않게 출력한다."""
    encoding = sys.stdout.encoding or "utf-8"
    # flush: 출력이 파이프로 갈 때 서버 로그보다 안내가 늦게 찍히지 않게 한다.
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        print(message.encode(encoding, errors="replace").decode(encoding, errors="replace"), flush=True)


def fail(message: str, hint: str = "") -> None:
    say()
    say(f"[오류] {message}")
    if hint:
        say(f"       {hint}")
    say()
    input("엔터를 누르면 창이 닫힙니다... ")
    sys.exit(1)


def ensure_venv() -> None:
    if VENV_PY.exists():
        return
    say("[최초 1회] 가상환경을 만듭니다. 잠시만 기다려 주세요...")
    result = subprocess.run([sys.executable, "-m", "venv", str(VENV)])
    if result.returncode != 0 or not VENV_PY.exists():
        fail("가상환경을 만들지 못했습니다.", "Python 설치 상태를 확인해 주세요.")

    say("[최초 1회] 필요한 패키지를 설치합니다. (인터넷 연결 필요)")
    subprocess.run([str(VENV_PY), "-m", "pip", "install", "--upgrade", "pip", "-q"])
    result = subprocess.run([str(VENV_PY), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
    if result.returncode != 0:
        fail("패키지 설치에 실패했습니다.", "인터넷 연결이나 사내 프록시 설정을 확인해 주세요.")
    say("[완료] 설치가 끝났습니다.")
    say()


def choose_demo() -> bool:
    """.env 가 없을 때 데모로 띄울지 묻는다. 더블클릭으로 연 사람은 인자를 못 넘기기 때문이다.

    받는 사람 대부분은 Redmine 서버가 없다. 그 사람에게 편집기를 열어 주소와 키를 요구하면
    첫 실행이 거기서 끝난다. 그래서 기본값(엔터)은 데모다. 입력을 받을 수 없는 환경이면 데모로 간다.
    """
    say("Redmine 설정 파일(.env)이 아직 없습니다.")
    say()
    say("  [1] 데모로 띄우기   Redmine·Claude 없이 예시 데이터로 세 화면을 봅니다 (기본)")
    say("  [2] 설정 파일 만들기   실제 Redmine 주소와 API 키를 입력합니다")
    say()
    try:
        answer = input("번호를 고르고 엔터 (그냥 엔터 = 1): ").strip()
    except (EOFError, OSError):
        answer = ""
    say()
    return answer != "2"


def ensure_env() -> None:
    if ENV_FILE.exists():
        return
    if not ENV_SAMPLE.exists():
        fail(".env.example 파일이 없습니다.", "프로젝트 폴더가 온전한지 확인해 주세요.")

    shutil.copyfile(ENV_SAMPLE, ENV_FILE)
    say("[최초 1회] 설정 파일(.env)을 만들었습니다.")
    say()
    say("  편집기가 열립니다. 아래 세 가지를 채우고 저장한 뒤 창을 닫아 주세요.")
    say("    REDMINE_URL          Redmine 주소")
    say("    REDMINE_API_KEY      Redmine 개인설정 > API 액세스 키")
    say("    REDMINE_PROJECT_ID   프로젝트 주소의 영문 ID")
    say()
    # OS 마다 기본 편집기를 여는 방법이 다르다. 실패해도 경로만 알려주고 계속 진행한다.
    opener = None
    if os.name == "nt":
        opener = ["notepad", str(ENV_FILE)]
    elif sys.platform == "darwin":
        opener = ["open", "-t", str(ENV_FILE)]
    if opener:
        try:
            subprocess.run(opener)
        except OSError:
            say(f"  편집기를 열지 못했습니다. 직접 열어 주세요: {ENV_FILE}")
    else:
        say(f"  파일 위치: {ENV_FILE}")
    say()
    # 메모장은 닫을 때까지 기다리지만 macOS 의 open 은 바로 돌아온다.
    # 기다리지 않으면 빈 설정으로 서버가 먼저 떠서, 저장한 값이 다음 실행에야 반영된다.
    if os.name != "nt":
        with contextlib.suppress(EOFError, OSError):
            input("  저장을 마쳤으면 엔터를 누르세요... ")
        say()


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def choose_port() -> None:
    """기본 포트 5000 이 막혀 있으면 빈 포트를 골라 PORT 로 넘긴다.

    macOS 는 AirPlay 수신 모드가 5000 번을 쓰고 있어서, 그대로 띄우면 첫 실행이
    'Address already in use' 로 끝난다. 사용자가 PORT 를 직접 정했으면(환경변수나 .env) 건드리지 않는다.
    """
    if os.environ.get("PORT", "").strip():
        return
    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        if any(line.strip().startswith("PORT=") for line in lines):
            return
    if not port_in_use(5000):
        return
    for port in range(5001, 5100):
        if not port_in_use(port):
            os.environ["PORT"] = str(port)
            say(f"5000 번 포트를 다른 프로그램이 쓰고 있어 {port} 번으로 띄웁니다.")
            say()
            return


def show_banner(demo: bool) -> None:
    say(LINE)
    say("   Redmine QA 플랫폼" + ("  (데모 모드)" if demo else ""))
    say(LINE)
    say()


def show_urls() -> None:
    # 포트는 app.py 가 .env 또는 환경변수 PORT 로 정한다. 여기서는 환경변수만 볼 수 있으므로
    # .env 에서 PORT 를 바꾼 사람에게는 app.py 가 출력하는 주소가 정확하다.
    port = os.environ.get("PORT", "").strip() or "5000"
    say("브라우저에서 아래 주소로 접속하세요.")
    say(f"   리포트         http://localhost:{port}")
    say(f"   테스트케이스    http://localhost:{port}/testcases")
    say(f"   자동화 결과    http://localhost:{port}/automation")
    say(f"   설정 점검      http://localhost:{port}/healthz")
    say()
    say("종료하려면 이 창을 닫거나 Ctrl+C 를 누르세요.")
    say()


def main() -> int:
    demo = "--demo" in sys.argv
    setup_only = "--setup" in sys.argv
    show_banner(demo)
    ensure_venv()
    # --setup 은 실제 Redmine 에 붙일 준비를 하겠다는 뜻이라 묻지 않고 .env 를 만든다.
    if not demo and not setup_only and not ENV_FILE.exists():
        demo = choose_demo()
    if not demo:
        ensure_env()

    if setup_only:
        say("준비가 끝났습니다.")
        return 0

    choose_port()
    show_urls()
    cmd = [str(VENV_PY), str(ROOT / "app.py")] + (["--demo"] if demo else [])
    try:
        return subprocess.run(cmd).returncode
    except KeyboardInterrupt:
        say()
        say("서버를 종료했습니다.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
