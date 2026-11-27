#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["PyYAML>=6.0"]
# ///
"""나무 주간 점검을 할 때가 됐는지 알린다.

왜 만들었나
-----------
2026-09-08에 교훈 264건을 부류로 나눠 재고 상시 규칙을 셋으로 줄였다. 그런데 그
측정이 일어난 이유는 사용자가 물어봤기 때문이었다. 물어보지 않았으면 아무것도
재지 않았을 것이다. 이 훅은 **그 질문을 사람 대신 던지는 자리**다.

급한 이유가 하나 더 있다. 세션 기록은 약 28일치만 남는다(2026-09-08 실측: 몇
시간 사이에 파일 98개가 94개로 줄었고 가장 오래된 날이 08-09에서 08-11로 밀렸다).
어긋남 건수는 기록 습관과 무관한 유일한 신호인데 원재료가 4주면 사라지므로,
그 안에 재서 숫자를 남기지 않으면 나아졌는지를 영영 답할 수 없다.

동작
----
마지막 나무점검 기록으로부터 7일이 지났으면 세션 시작 때 한 번 알린다. 아직
안 됐으면 아무 말도 하지 않는다. 알리기만 하고 막지 않는다.

무엇을 점검으로 보는가: 교훈 그릇에 `나무점검` 꼬리표가 붙은 기록.

측정 도구(나이테)는 2026-09-09에 이 플러그인 안(`naite/`)으로 들어왔다. 그
전에는 별도 저장소였고 기계마다 내려받힌 자리가 달라 세 자리를 차례로 찾았는데,
그러면 도구가 없는 기계에서는 점검이 아예 일어나지 않고 낡은 판이 있는 기계에서는
옛 판정 규칙으로 잰 숫자가 그대로 기억에 남았다. 자체 개선 고리를 나무가 맡는
이상 그것을 재는 도구도 나무와 함께 퍼져야 한다는 것이 이 이동의 이유다.
"""

import pathlib
import sys
from datetime import datetime, timedelta, timezone

주기_일수 = 7
점검_꼬리표 = "나무점검"
교훈_경로 = pathlib.Path.home() / ".namu" / "memory" / "learnings.yaml"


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


def 측정_도구_찾기():
    """나이테의 weekly_check.py 가 있는 자리. 플러그인 안에 함께 실려 있다."""
    자리 = pathlib.Path(__file__).resolve().parent.parent / "naite" / "weekly_check.py"
    return 자리 if 자리.exists() else None


def 마지막_점검():
    """마지막 나무점검 기록의 시각. 없으면 None."""
    if not 교훈_경로.exists():
        return None
    try:
        import yaml
    except Exception:
        return None
    try:
        with 교훈_경로.open(encoding="utf-8") as f:
            docs = [d for d in yaml.safe_load_all(f) if d]
    except Exception:
        return None
    때들 = []
    for d in docs:
        if 점검_꼬리표 not in (d.get("tags") or []):
            continue
        try:
            때들.append(datetime.fromisoformat(
                str(d.get("timestamp")).replace("Z", "+00:00")))
        except Exception:
            pass
    return max(때들) if 때들 else None


def main():
    마지막 = 마지막_점검()
    지금 = datetime.now(timezone.utc)
    if 마지막 and 지금 - 마지막 < timedelta(days=주기_일수):
        return          # 아직 때가 아니다 — 조용히 넘어간다

    지난_말 = ("마지막 점검이 %s이라 %d일이 지났습니다"
              % (마지막.astimezone().strftime("%Y-%m-%d"), (지금 - 마지막).days)
              if 마지막 else "아직 한 번도 점검하지 않았습니다")

    측정_도구 = 측정_도구_찾기()
    if 측정_도구 is None:
        # 플러그인 안에 함께 실려 있어야 할 파일이 없다 — 설치본이 깨졌다는 뜻이다.
        # 조용히 넘어가면 점검 시기가 지난 것조차 모르게 되므로 알린다.
        print("\n".join([
            "### 🌳 나무 주간 점검을 할 때가 됐습니다",
            "",
            "%s. 그런데 측정 도구가 설치본 안에 없습니다. 나무 플러그인의 "
            "`naite/weekly_check.py` 가 빠져 있으니 설치본을 다시 받아야 합니다."
            % 지난_말,
            "",
            "세션 기록은 약 28일치만 남으므로, 그 안에 재서 숫자를 남기지 않으면 "
            "나아졌는지를 나중에 답할 수 없습니다.",
            "",
            "**사용자에게 알리고 플러그인을 다시 설치할지 물어보십시오.**",
        ]))
        return

    # 짧게 낸다(2026-11-27 사용자 요청: `/clear` 뒤 출력이 너무 많다). 점검이 밀리면
    # 매 세션 같은 글이 나오므로, 절차는 측정 도구가 실행될 때 직접 안내한다
    # (naite/weekly_check.py 끝의 '다음 차례'와 '여섯 줄').
    print("\n".join([
        "### 🌳 나무 주간 점검을 할 때가 됐습니다",
        "%s. 세션 기록은 약 28일치만 남습니다. **사용자에게 지금 점검할지 먼저 "
        "물어보고**, 하겠다고 하면 `uv run --script %s` 를 실행해 그 안내를 따릅니다."
        % (지난_말, 측정_도구),
    ]))

if __name__ == "__main__":
    _표준출력_utf8()
    try:
        main()
    except Exception:
        pass    # 검사가 실패해도 세션을 막지 않는다
