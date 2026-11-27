#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""코드 저장소가 원격보다 뒤처졌는지 검사한다.

왜 만들었나
-----------
2026-09-08에 사고가 있었다. 기억 저장소(~/.namu)만 최신으로 맞추고 코드 저장소는
확인하지 않은 채 개발을 시작했다. 그때 onnamu-project 원격에는 이미 커밋이 7개
있었고, 그중 하나가 그 세션에서 하려던 작업 그 자체였다. 같은 기능을 두 번
만들었고, 이미 배포까지 되어 있던 것을 뒤늦게 알았다.

두 자리에서 검사한다
--------------------
  session  세션을 시작할 때. 일감 폴더와 그 바로 아래 폴더들 가운데 저장소인
           것을 찾아 원격을 받아 오고, 뒤처진 것을 알린다.
  pretool  파일을 고치기 직전에. 그 파일이 속한 저장소가 뒤처져 있으면 사용자에게
           물어본다. 세션 시작 때 받아 둔 것이 오래되었으면 이때 다시 받는다.

받아 오기(fetch)만 하고 합치지(merge) 않는다. 합치는 일은 사람이 정한다.
"""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

FETCH_TIMEOUT = 12          # 저장소 하나를 받아 오는 데 기다릴 초
FETCH_MAX_AGE = 1800        # 이 초보다 오래된 것만 다시 받는다(30분)
PRETOOL_FETCH_TIMEOUT = 8


def _표준출력_utf8():
    """표준출력을 UTF-8로 맞춘다.

    한글 윈도우에서 훅의 표준출력이 파이프면 기본 인코딩이 cp949라, 🌳·⚠ 같은 글자를
    찍는 순간 UnicodeEncodeError가 나고 맨 끝의 넓은 except가 그것을 삼켜 **알림이
    소리 없이 사라진다**(session_recall.py에서 먼저 겪은 버그와 같다 —
    test_session_recall_encoding.py). 바꿀 수 없는 스트림이면 그대로 둔다.
    """
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def git(repo, *args, timeout=10):
    """git 명령 하나를 돌리고 결과 글자를 돌려준다. 실패하면 None."""
    try:
        r = subprocess.run(
            ["git", "-C", repo, *args],
            # 인코딩을 적지 않으면 윈도우에서 cp949로 읽다가 한글 경로·커밋 제목에서
            # 깨지거나 예외가 난다. 못 읽는 바이트는 바꿔 넣고 넘어간다.
            capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
    except Exception:
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip()


def is_repo(path):
    return os.path.isdir(os.path.join(path, ".git"))


def fetch_age(repo):
    """마지막으로 원격을 받아 온 뒤 몇 초가 지났나. 받은 적이 없으면 아주 큰 값."""
    head = os.path.join(repo, ".git", "FETCH_HEAD")
    try:
        import time
        return time.time() - os.path.getmtime(head)
    except Exception:
        return 10 ** 9


def refresh(repo, timeout):
    git(repo, "fetch", "--quiet", timeout=timeout)


def behind_ahead(repo):
    """원격보다 몇 개 뒤처졌고 몇 개 앞섰나. 견줄 상대가 없으면 None."""
    counts = git(repo, "rev-list", "--left-right", "--count", "HEAD...@{u}")
    if not counts:
        return None
    try:
        ahead, behind = (int(x) for x in counts.split())
    except ValueError:
        return None
    return behind, ahead


def is_backup(name):
    """이름에 backup이 든 폴더는 떠 둔 복사본이다.

    복사본은 원격을 따라가지 않으므로 늘 뒤처져 보이고, 그러면 세션마다 쓸모없는
    경고가 나온다(2026-11-27: namu-voice-plugin-backup-20261115가 매번 걸렸다).
    """
    return "backup" in name.lower()


def find_repos(base):
    """일감 폴더 자신과 그 바로 아래 폴더들 가운데 저장소인 것(백업 복사본은 뺀다)."""
    found = []
    top = git(base, "rev-parse", "--show-toplevel")
    if top:
        found.append(top)
    try:
        for name in sorted(os.listdir(base)):
            if name.startswith(".") or is_backup(name):
                continue
            path = os.path.join(base, name)
            if os.path.isdir(path) and is_repo(path) and path not in found:
                found.append(path)
    except Exception:
        pass
    return found


def check(repo, timeout):
    if fetch_age(repo) > FETCH_MAX_AGE:
        refresh(repo, timeout)
    return repo, behind_ahead(repo)


def mode_session():
    base = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    repos = find_repos(base)
    if not repos:
        return
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda r: check(r, FETCH_TIMEOUT), repos))

    뒤처진 = [(r, ba[0], ba[1]) for r, ba in results if ba and ba[0] > 0]
    if not 뒤처진:
        return

    줄 = ["### ⚠ 코드 저장소가 원격보다 뒤처져 있습니다"]
    for repo, behind, ahead in 뒤처진:
        이름 = os.path.basename(repo)
        꼬리 = ", 이 기계에만 있는 커밋 %d개" % ahead if ahead else ""
        줄.append("- **%s** — 원격에 새 커밋 %d개%s (`%s`)" % (이름, behind, 꼬리, repo))
    줄.append(
        "**이 폴더의 코드를 읽거나 고치기 전에 사용자에게 알리고 `git -C <폴더> pull` "
        "승인을 받으십시오.** 낡은 코드를 근거로 \"이 기능은 없다\"고 단정하지 마십시오."
    )
    print("\n".join(줄))


def mode_pretool():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return
    tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
    if not isinstance(tool_input, dict):
        return
    # 클로드 Edit·Write는 file_path, 그록 search_replace도 file_path. 옛 이름도 받는다.
    # 클로드 NotebookEdit은 notebook_path다 — hooks.json의 매처가 NotebookEdit을 받아
    # 놓고 여기서 이 칸을 안 읽으면, 노트북을 고칠 때만 검사가 소리 없이 빠진다.
    target = (tool_input.get("file_path") or tool_input.get("notebook_path")
              or tool_input.get("target_file") or "")
    if not target:
        return
    folder = os.path.dirname(os.path.abspath(target))
    if not os.path.isdir(folder):
        return
    repo = git(folder, "rev-parse", "--show-toplevel")
    if not repo:
        return
    if fetch_age(repo) > FETCH_MAX_AGE:
        refresh(repo, PRETOOL_FETCH_TIMEOUT)
    ba = behind_ahead(repo)
    if not ba or ba[0] == 0:
        return
    behind = ba[0]
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": (
                "이 파일이 속한 저장소(%s)가 원격보다 커밋 %d개만큼 뒤처져 있습니다. "
                "낡은 코드 위에 고치면 원격에서 이미 끝난 일을 다시 만들게 됩니다. "
                "먼저 `git -C %s pull`로 맞춘 뒤 다시 고치는 것을 권합니다."
                % (os.path.basename(repo), behind, repo)
            ),
        }
    }, ensure_ascii=False))


if __name__ == "__main__":
    모드 = sys.argv[1] if len(sys.argv) > 1 else "session"
    _표준출력_utf8()
    # 표준입력도 같다. 훅 입력 JSON은 UTF-8로 오는데 한글 윈도우는 cp949로 읽어, 한글이
    # 든 파일 경로가 깨진 글자가 되거나 읽기 자체가 실패해 검사가 소리 없이 빠졌다.
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        if 모드 == "pretool":
            mode_pretool()
        else:
            mode_session()
    except Exception:
        pass    # 검사가 실패해도 세션을 막지 않는다
