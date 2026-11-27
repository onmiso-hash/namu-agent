#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["PyYAML>=6.0", "python-ulid>=3.0.0", "python-dotenv>=1.0.0", "tzdata>=2024.1"]
# ///
"""나무 주간 점검 — 지난주보다 나아졌는지 답할 수 있게 숫자를 재고 남긴다.

왜 만들었나
-----------
2026-09-08에 교훈 264건을 부류로 나눠 재고 상시 규칙을 개편했다. 그런데 그
개선이 일어난 이유는 사용자가 물어봤기 때문이었다. 물어보지 않았으면 아무것도
재지 않았다. 그래서 그 질문을 사람 대신 기계가 던지게 한다.

같은 날 확인한 급한 사실이 하나 더 있다. 세션 기록은 약 28일치만 남는다. 그날
몇 시간 사이에 파일 98개가 94개로 줄었고, 가장 오래된 날이 08-09에서 08-11로
밀렸다. 어긋남 건수는 기록 습관과 무관한 유일한 신호인데 그 원재료가 4주면
사라지므로, **잰 숫자를 그때그때 남겨 두지 않으면 나아졌는지를 영영 답할 수 없다.**

무엇을 재나
-----------
  A 세션당 어긋남 건수      나이테. 기록 습관에 영향받지 않는다
  B 세션당 구조 표지 건수   요청 중단·도구 거절(사람이 거절한 것)만. 판정이 아니라 표지다
  (A·B의 분모는 사람이 한 마디라도 한 세션 전부다 — `어긋남_재기` 참고)
  C 최근 28일 교훈과 실패   나무 교훈. 적는 습관에 영향받으므로 참고용이다
  D 상시 규칙 개수와 글자 수 매 입력에 붙는 글의 크기

A와 B가 주된 지표다. C는 혼자 읽으면 오해한다 — 실패 기록이 줄어든 것과 실패를
안 적게 된 것을 구별하지 못하기 때문이다.

쓰는 법
-------
    uv run --script weekly_check.py

`python3`가 아니라 `uv run --script`인 이유: 이 도구는 세션 측정 그릇을 읽으려고
나무의 `sessions`·`config`를 들여오고, 그 둘이 `python-dotenv`와 `python-ulid`를
요구한다. 기본 파이썬에는 그 둘이 없어서 `python3`로 부르면 불러오기에서 멈춘다.
위쪽 스크립트 선언이 필요한 꾸러미를 스스로 챙긴다(플러그인 훅 전부가 쓰는 방식과
같다).

이 도구는 재서 보여주기만 한다. **기록은 사람이나 AI가 namu_record로 남긴다.**
기억 저장소에 직접 쓰면 동기화 장치를 건너뛰게 되므로 그렇게 하지 않는다.
"""

import json
import os
import pathlib
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

try:                                    # 나무의 기준 시간대(기본 Asia/Seoul)를 따른다
    from zoneinfo import ZoneInfo
    기준_시간대 = ZoneInfo(os.environ.get("NAMU_TZ", "Asia/Seoul"))
except Exception:                       # tz 자료가 없는 기계에서는 현지시각으로 물러선다
    기준_시간대 = None

sys.path.insert(0, str(pathlib.Path(__file__).parent))
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import naite  # noqa: E402
import sessions  # noqa: E402

기억_뿌리 = pathlib.Path.home() / ".namu" / "memory"
부류_파일 = pathlib.Path(__file__).parent / "lesson_classes.json"
점검_꼬리표 = "나무점검"
최근_일수 = 28


class 어긋남_잰값(NamedTuple):
    건수: int          # 어긋남 전부
    세션수: int        # 분모 — 사람이 한 마디라도 한 세션
    표지: int          # 구조 표지(요청 중단·도구 거절)
    빠짐: int          # 종료 훅이 돌았어야 하는데 안 돈 세션
    옛_세션수: int     # 옛 정의의 분모 — 어긋남이 한 건이라도 있었던 세션
    근거: dict = {}    # 어떻게 쟀나 -> 세션 수 ("대화 기록"·"원문"·"원문·옛 거절"·"저장값")
    따로: dict = {}    # 평균에서 뺀 세션 종류 -> (어긋남, 세션 수) ("시험"·"음성")


def 세션_종류(작업위치, 방=None):
    """세션을 사람이 일한 것(`사람`)·시험용 자동 세션(`시험`)·음성 프로그램(`음성`)으로 가른다.

    2026-11-27 점검에서 최근 28일 166세션 가운데 84개가 사람이 일한 세션이 아니었다 —
    임시 폴더에서 시험하려고 띄운 세션 40개(세션당 어긋남 0.15)와 음성 프로그램이 띄운
    세션 44개(0.89)다. 이것들이 분모에 섞여 사람 세션의 2.63이 1.57로 보였고, 종료
    훅이 안 돈 세션 67개라는 경고도 61개가 이 세션들이었다. 그래서 주된 지표에서 뺀다.

    작업위치(대화 기록의 cwd)가 있으면 그것으로, 없으면(대화 기록이 지워진 옛 측정
    항목) 측정 그릇에 남은 방 이름으로 가른다 — 방 이름만으로는 임시 폴더인지 알 수
    없어 그때는 음성 프로그램만 가려낸다.
    """
    위치 = str(작업위치 or "").replace("\\", "/")
    if not 위치:
        return "음성" if 방 == "voice-session" else "사람"
    if "voice-session" in 위치.split("/"):
        return "음성"
    임시 = {"/tmp", tempfile.gettempdir().replace("\\", "/").rstrip("/")}
    if any(위치.lower() == r.lower() or 위치.lower().startswith(r.lower() + "/")
           for r in 임시):
        return "시험"
    return "사람"


def _작업위치(파일):
    """대화 기록에서 세션을 연 폴더(cwd)만 빨리 읽는다. 못 찾으면 None."""
    try:
        with open(파일, encoding="utf-8", errors="replace") as f:
            for i, 줄 in enumerate(f):
                if '"cwd"' in 줄:
                    try:
                        return json.loads(줄).get("cwd")
                    except Exception:
                        pass
                if i > 200:
                    break
    except Exception:
        pass
    return None


def 어긋남_재기():
    """어긋남을 센다. `어긋남_잰값`을 돌려준다.

    **분모는 사람이 한 마디라도 한 세션 전부다.** 2026-09-25까지는 어긋남이 한 건이라도
    있었던 세션만 셌는데, 그러면 어긋남 없이 끝난 세션이 분모에서 빠져 "세션당
    어긋남"이 실제보다 높게 나오고, 더 나쁘게는 **어긋남 없는 세션이 늘어도 숫자가
    좋아지지 않는다** — 나아졌는지를 재려고 만든 지표가 나아진 것을 못 본다. 지난
    점검들과 이어 볼 수 있게 옛 정의의 분모(`옛_세션수`)도 함께 돌려준다.
    사람이 한 마디도 안 한 세션은 여전히 빼는데, 그런 세션은 종료 훅도 남기지 않으므로
    (`sessions.measure`) 두 자료의 기준이 같다.

    `빠짐`은 종료 훅이 돌았어야 하는데 안 돈 세션의 수다. 대화 기록으로 메운 세션을
    그대로 세면 안 된다 — 세션 측정 그릇이 생기기 전에 끝난 세션은 잴 수단 자체가
    없었으므로 훅의 실패가 아니고, 지금 돌고 있는 세션은 아직 끝나지 않았을 뿐이다.
    그 둘을 빼지 않으면 도구가 매주 거짓 경보를 내고, 그 경보를 읽는 사람은 주된
    지표가 고장 난 장치에서 나온 값이라고 오해하게 된다.

    자료는 두 군데서 온다.

    첫째는 **세션 측정 그릇**(`memory/sessions.yaml`)이다. 세션 종료 훅이 세션이
    끝날 때마다 그 세션 하나를 재서 남긴다. 이쪽이 주된 자료인 이유는 둘이다.
    대화 기록은 동기화되지 않아 이 기계에서 연 세션만 있고, 약 28일이 지나면
    사라진다. 기억은 동기화되고 지워지지 않으므로, 웹에서 연 세션이든 다른 PC에서
    연 세션이든 여기로 모인다.

    둘째는 **대화 기록**이다. 그릇에 없는 세션만 여기서 직접 재서 채운다. 세션이
    비정상으로 끝나면 종료 훅이 돌지 않아 그 세션의 값이 빠지는데, 대화 기록이
    아직 남아 있는 동안에는 이렇게 메울 수 있다. 몇 건을 메웠는지 함께 돌려주는
    것은 훅이 얼마나 자주 빠지는지를 사람이 볼 수 있게 하기 위해서다.

    기간은 두 자료 모두 최근 `최근_일수`로 자른다. 그릇은 계속 쌓이는데 대화
    기록만 28일이면, 자르지 않을 경우 기간이 해마다 늘어나 지난 점검의 숫자와
    견줄 수 없게 된다.

    **저장된 숫자를 그대로 더하지 않고 지금 규칙으로 다시 잰다**(2026-09-25). 그릇의
    숫자는 남길 때의 규칙으로 잰 값이라, 규칙을 고친 뒤 그대로 더하면 옛 규칙과 새
    규칙이 섞인다 — 실제로 7e5f072e 세션은 저장값 14건이 지금 규칙으로는 3건이었다
    (나머지는 자동 모드 차단). 그릇이 원문을 담는 까닭이 바로 이 재측정이다. 순서는
    이렇다. ① 그릇에 거절 종류까지 있으면 그릇의 원문으로(`원문`). ② 거절 종류가 없는
    옛 항목인데 이 기계에 대화 기록이 남아 있으면 대화 기록으로(`대화 기록`) — 옛
    항목의 거절 목록에는 자동 모드 차단이 섞여 있어 원문만으로는 가를 수 없다.
    ③ 대화 기록도 없으면 그릇의 원문으로 재되 거절은 저장된 대로(`원문·옛 거절`).
    ④ 원문도 없으면 저장값(`저장값`). 어느 쪽을 몇 세션에 썼는지 `근거`로 돌려준다.
    """
    기준 = datetime.now(timezone.utc) - timedelta(days=최근_일수)

    잰것 = {}   # session_id -> (어긋남, 구조표지, 사람 발화 수)
    근거 = {}   # session_id -> 어떻게 쟀나
    종류 = {}   # session_id -> 세션_종류
    기록_파일 = {파일.stem: 파일 for 파일 in naite.대화_기록_파일들()}
    for 항목 in sessions.since(기준):
        세션_id = str(항목["session_id"])
        발화수 = int(항목.get("utterance_count") or len(항목.get("utterances") or []))
        어긋남, 표지, 방식 = sessions.remeasure(항목)
        if 방식 != "원문" and 세션_id in 기록_파일:
            세션 = naite.세션_읽기(기록_파일[세션_id])
            if 세션["발화"]:
                건들 = naite.되돌림_찾기(세션)
                어긋남 = len(건들)
                표지 = sum(1 for 건 in 건들 if 건["갈래"] in ("요청 중단", "도구 거절"))
                방식 = "대화 기록"
        잰것[세션_id] = (어긋남, 표지, 발화수)
        근거[세션_id] = 방식
        종류[세션_id] = 세션_종류(
            _작업위치(기록_파일[세션_id]) if 세션_id in 기록_파일 else None,
            항목.get("project"))
    측정시작 = 측정_시작_시각()
    끊긴때 = datetime.now(timezone.utc) - timedelta(minutes=30)
    빠짐 = 0

    # 서브에이전트의 대화 기록은 뺀다 — 파일 이름을 세션 id로 쓰므로, 섞이면 그 한
    # 장이 세션 하나로 세어진다(naite.대화_기록_파일들 참고).
    for 세션_id, 파일 in sorted(기록_파일.items()):
        if 세션_id in 잰것:
            continue
        세션 = naite.세션_읽기(파일)
        if not 세션["발화"]:
            # 사람이 한 마디도 안 한 세션. 종료 훅도 이런 세션은 남기지 않는다 —
            # 세션 수에 넣으면 분모만 늘어 평균이 실제보다 낮게 보인다.
            continue
        if not _때(세션["발화"][0][0], 기준):
            continue
        건들 = naite.되돌림_찾기(세션)
        잰것[세션_id] = (
            len(건들),
            sum(1 for 건 in 건들 if 건["갈래"] in ("요청 중단", "도구 거절")),
            len(세션["발화"]),
        )
        근거[세션_id] = "대화 기록"
        종류[세션_id] = 세션_종류(세션.get("작업위치"))
        if 종류[세션_id] != "사람":
            continue            # 시험·음성 세션은 종료 훅이 빠졌는지 따지지 않는다
        끝난때 = _시각(세션["발화"][-1][0])
        if 끝난때 is None:
            continue
        if 측정시작 is not None and 끝난때 < 측정시작:
            continue            # 그릇이 생기기 전에 끝난 세션 — 잴 수단이 없었다
        if 끝난때 >= 끊긴때:
            continue            # 방금까지 말이 오간 세션 — 아직 안 끝났다
        빠짐 += 1

    따로 = {}
    for 세션_id, (어긋남, _, 발화수) in 잰것.items():
        갈래 = 종류.get(세션_id, "사람")
        if 갈래 != "사람" and 발화수 > 0:
            옛 = 따로.get(갈래, (0, 0))
            따로[갈래] = (옛[0] + 어긋남, 옛[1] + 1)
    사람 = {k: v for k, v in 잰것.items() if 종류.get(k, "사람") == "사람"}
    전체 = sum(어긋남 for 어긋남, _, _ in 사람.values())
    표지 = sum(표 for _, 표, _ in 사람.values())
    세션수 = sum(1 for _, _, 발화수 in 사람.values() if 발화수 > 0)
    옛_세션수 = sum(1 for 어긋남, _, _ in 사람.values() if 어긋남)
    근거_셈 = {}
    for 세션_id in 사람:
        방식 = 근거[세션_id]
        근거_셈[방식] = 근거_셈.get(방식, 0) + 1
    return 어긋남_잰값(전체, 세션수, 표지, 빠짐, 옛_세션수, 근거_셈, 따로)


_근거_말 = {
    "대화 기록": "대화 기록을 다시 읽음",
    "원문": "그릇의 원문을 다시 잼",
    "원문·옛 거절": "그릇의 원문을 다시 잼(거절은 저장된 대로)",
    "저장값": "저장된 숫자 그대로",
}


def _시각(시각글):
    """기록에 적힌 시각 글자를 시각으로 바꾼다. 읽을 수 없으면 None."""
    try:
        return datetime.fromisoformat(str(시각글).replace("Z", "+00:00"))
    except ValueError:
        return None


def _때(시각글, 기준):
    """그 발화가 기준 시각 이후인가. 읽을 수 없는 시각은 뺀다."""
    t = _시각(시각글)
    return t is not None and t >= 기준


def 측정_시작_시각():
    """세션 측정 그릇이 처음 쓰인 시각. 그릇이 비어 있으면 None.

    기간을 자르지 않고 그릇 전체에서 가장 이른 적은 시각을 찾는다. 이 시각보다 먼저
    끝난 세션은 종료 훅이 아직 없었거나 그릇이 없었던 때의 것이므로, 그릇에 값이
    없는 것이 훅의 실패가 아니다.

    세션이 시작한 시각이 아니라 **적은 시각**(timestamp)을 쓴다. `--resume`으로
    오래된 세션을 오늘 이어서 열면 시작 시각은 옛날이지만 잰 것은 오늘이므로,
    시작 시각을 쓰면 기준이 실제보다 앞으로 밀린다.
    """
    처음 = None
    for entry in sessions.load_all():
        t = _시각(entry.get("timestamp"))
        if t is not None and (처음 is None or t < 처음):
            처음 = t
    return 처음


def 교훈_읽기():
    import yaml
    경로 = 기억_뿌리 / "learnings.yaml"
    if not 경로.exists():
        return []
    with 경로.open(encoding="utf-8") as f:
        return [d for d in yaml.safe_load_all(f) if d]


def 때(d):
    try:
        return datetime.fromisoformat(str(d.get("timestamp")).replace("Z", "+00:00"))
    except Exception:
        return None


def 교훈_재기(docs):
    """최근 28일에 쌓인 교훈과 그중 실패 건수.

    점검 기록 자체는 빼고 센다 — 재는 행위가 재는 대상에 섞이면
    점검할 때마다 교훈이 한 건씩 늘어난 것처럼 보인다.
    """
    기준 = datetime.now(timezone.utc) - timedelta(days=최근_일수)
    최근 = [d for d in docs
            if (t := 때(d)) and t >= 기준
            and 점검_꼬리표 not in (d.get("tags") or [])]
    실패 = [d for d in 최근 if d.get("outcome") == "failure"]
    return len(최근), len(실패), 실패


def 상시규칙_재기():
    import yaml
    경로 = 기억_뿌리 / "profile.yaml"
    if not 경로.exists():
        return 0, 0
    with 경로.open(encoding="utf-8") as f:
        docs = [d for d in yaml.safe_load_all(f) if d]
    지난것 = {d.get("supersedes") for d in docs if d.get("supersedes")}
    산것 = [d for d in docs
            if "상시" in (d.get("tags") or []) and d.get("id") not in 지난것]
    글자 = sum(len("- **%s** — %s" % (d.get("subject"),
                                     " ".join(str(d.get("body") or "").split())))
               for d in 산것)
    return len(산것), 글자


def 지난_점검(docs):
    """가장 최근의 나무점검 기록을 찾는다. 없으면 None."""
    점검들 = [d for d in docs if 점검_꼬리표 in (d.get("tags") or [])]
    점검들.sort(key=lambda d: str(d.get("timestamp", "")))
    return 점검들[-1] if 점검들 else None


def 부류_읽기():
    try:
        return json.loads(부류_파일.read_text(encoding="utf-8"))
    except Exception:
        return None


def 부류별_실패(docs, 배정, 부터, 까지=None):
    """기간 안의 실패를 부류별로 센다. 부류가 안 붙은 것은 따로 모은다."""
    셈, 모르는것 = {}, []
    for d in docs:
        t = 때(d)
        if not t or t < 부터 or (까지 and t >= 까지):
            continue
        if d.get("outcome") != "failure":
            continue
        이름 = 배정.get(d.get("id"))
        if 이름 is None:
            모르는것.append(d)
        else:
            셈[이름] = 셈.get(이름, 0) + 1
    return 셈, 모르는것


def 조치_후보(이번, 지난, 부류자료):
    """숫자에서 이번에 볼 것을 뽑아 이름 짓는다. (급함, 한 줄) 목록."""
    기계 = 부류자료.get("기계로_잡을_수_있는_부류", {})
    못잡음 = 부류자료.get("기계로_못_잡는_부류", {})
    후보 = []
    for 이름, n in sorted(이번.items(), key=lambda x: -x[1]):
        옛 = 지난.get(이름, 0)
        늘어남 = n - 옛
        if n == 0:
            continue
        if 이름 in 기계:
            후보.append((늘어남 * 10 + n,
                         "**%s** 실패 %d건(지난 점검 대비 %+d) — 기계로 잡을 수 있다: %s. "
                         "검사가 이미 있으면 왜 못 막았는지 보고, 없으면 만든다."
                         % (이름, n, 늘어남, 기계[이름])))
        elif 이름 in 못잡음 and 못잡음[이름] not in ("실수 기록이 아님",):
            후보.append((늘어남 * 10 + n - 5,
                         "**%s** 실패 %d건(지난 점검 대비 %+d) — 기계로 못 잡는다(%s). "
                         "상시 규칙이 이 부류를 겨냥하는지, 겨냥하는데도 늘었는지 본다."
                         % (이름, n, 늘어남, 못잡음[이름])))
    후보.sort(key=lambda x: -x[0])
    return [줄 for _, 줄 in 후보]


def 지난_조치(기록):
    """지난 점검이 조치를 남겼는지 본다. 안 남겼으면 그 사실을 돌려준다."""
    if not 기록:
        return None
    본문 = str(기록.get("body") or "")
    for 줄 in 본문.splitlines():
        벗김 = 줄.strip()
        if 벗김.startswith("이번 조치:"):
            내용 = 벗김.split(":", 1)[1].strip()
            return 내용 or "(비어 있음)"
    return "(적히지 않음)"


def 화살(지금, 지난, 작을수록좋음=True):
    if 지난 is None:
        return "(첫 측정)"
    차 = 지금 - 지난
    if abs(차) < 0.005:
        return "지난번과 같음"
    좋아짐 = (차 < 0) if 작을수록좋음 else (차 > 0)
    표 = "▼" if 차 < 0 else "▲"
    return "%s %+.2f (%s)" % (표, 차, "좋아짐" if 좋아짐 else "나빠짐")


def 지난값(기록, 열쇠):
    """지난 점검 기록의 본문에서 '열쇠: 숫자' 한 줄을 읽는다."""
    if not 기록:
        return None
    for 줄 in str(기록.get("body") or "").splitlines():
        if 줄.strip().startswith(열쇠 + ":"):
            try:
                return float(줄.split(":", 1)[1].strip().split()[0])
            except Exception:
                return None
    return None


def 주된흐름():
    docs = 교훈_읽기()
    지난 = 지난_점검(docs)

    잰값 = 어긋남_재기()
    건수, 세션수, 표지, 빠짐, 옛_세션수, 근거 = 잰값[:6]
    따로 = getattr(잰값, "따로", {}) or {}
    A = 건수 / 세션수 if 세션수 else 0.0
    B = 표지 / 세션수 if 세션수 else 0.0
    # 옛 정의 — 어긋남이 있었던 세션만 분모로 삼던 값. 지난 점검들과 이어 보려고 둔다.
    옛_A = 건수 / 옛_세션수 if 옛_세션수 else 0.0

    # 분모 정의가 바뀐 뒤 첫 점검이면, 지난 기록의 "세션당 어긋남"은 옛 정의로 잰
    # 값이다. 새 값과 견주면 정의가 바뀐 것만으로 크게 좋아진 것처럼 보이므로,
    # 그때는 옛 정의끼리만 견준다. 지난 기록에 옛 정의 줄이 있으면 새 정의 기록이다.
    지난_옛 = 지난값(지난, "세션당 어긋남(옛 정의)")
    정의_바뀐_첫_점검 = 지난 is not None and 지난_옛 is None
    if 정의_바뀐_첫_점검:
        지난_옛 = 지난값(지난, "세션당 어긋남")
    교훈수, 실패수, 실패들 = 교훈_재기(docs)
    규칙수, 규칙글자 = 상시규칙_재기()

    오래된 = min((p.stat().st_mtime for p in naite.대화_기록_파일들()),
                default=None)
    # 기준 시간대를 명시한다. 시간대 없이 호스트 시계를 읽으면 기계마다 날짜가
    # 갈려 점검 기록끼리 견줄 수 없게 된다(test_record_time.py가 이것을 막는다).
    지금 = datetime.now(기준_시간대)
    # 보존 기간이 아니라 남아 있는 것 중 가장 오래된 파일의 나이다. 예전에는 "대화
    # 기록 보존 95일"로 찍혀 "약 28일이면 사라진다"는 안내와 어긋나 보였다(2026-11-27:
    # 182개 중 28일이 넘은 것은 3개뿐이었다).
    보존 = ("가장 오래된 대화 기록 %d일 전"
            % (지금 - datetime.fromtimestamp(오래된, 기준_시간대)).days
            if 오래된 else "대화 기록 없음")

    print()
    print("  나무 주간 점검 — %s" % 지금.strftime("%Y-%m-%d"))
    if 지난:
        print("  지난 점검: %s" % str(지난.get("timestamp"))[:10])
    else:
        print("  지난 점검: 없음 (이번이 첫 기준선입니다)")
    print("  " + "-" * 62)
    print()
    print("  ■ 주된 지표 — 기록 습관에 영향받지 않는다")
    if 정의_바뀐_첫_점검:
        견줌_A = "(분모 정의가 바뀌어 지난 값과 견주지 않음 — 아래 옛 정의 줄로 견준다)"
        견줌_B = "(분모 정의가 바뀌어 지난 값과 견주지 않음)"
    else:
        견줌_A = 화살(A, 지난값(지난, "세션당 어긋남"))
        견줌_B = 화살(B, 지난값(지난, "세션당 구조 표지"))
    print("    세션당 어긋남: %.2f 건   %s" % (A, 견줌_A))
    print("    세션당 구조 표지: %.2f 건   %s" % (B, 견줌_B))
    print("    (어긋남 %d건 / 사람이 말한 세션 %d개, 최근 %d일, %s)"
          % (건수, 세션수, 최근_일수, 보존))
    if 따로:
        이름 = {"시험": "임시 폴더의 시험용 세션", "음성": "음성 프로그램 세션"}
        print("    (평균에서 뺀 세션 — %s)" % ", ".join(
            "%s %d개·어긋남 %d건" % (이름.get(g, g), n, a)
            for g, (a, n) in sorted(따로.items())))
    print("    옛 정의(어긋남 있던 세션 %d개로 나눔): %.2f 건   %s"
          % (옛_세션수, 옛_A, 화살(옛_A, 지난_옛)))
    if 근거:
        # 지금 규칙으로 다시 잰 것과 저장값을 그대로 쓴 것을 숨기지 않는다.
        차례 = ("대화 기록", "원문", "원문·옛 거절", "저장값")
        print("    (지금 규칙으로 잰 근거: %s)" % " · ".join(
            "%s %d세션" % (_근거_말[방식], 근거[방식]) for 방식 in 차례 if 근거.get(방식)))
        if 근거.get("원문·옛 거절") or 근거.get("저장값"):
            print("    ※ '옛 거절'·'저장값' 세션은 자동 모드 차단이나 옛 규칙이 섞여 있어"
                  " 실제보다 높게 나올 수 있습니다.")
    if 빠짐:
        print("    세션 %d개는 끝났는데도 측정 그릇에 값이 없습니다 —"
              " 그 세션들은 종료 훅이 돌지 않은 것입니다." % 빠짐)
        print("    (대화 기록에서 직접 세어 위 평균에는 넣었습니다. 대화 기록은"
              " 이 기계 것만 남고 약 %d일이면 사라집니다.)" % 최근_일수)
    print()
    print("  ■ 참고 지표 — 적는 습관에 영향받으므로 혼자 읽으면 오해한다")
    print("    최근 %d일 교훈: %d건 (그중 실패 %d건)" % (최근_일수, 교훈수, 실패수))
    print()
    print("  ■ 매 입력에 붙는 글")
    print("    상시 규칙: %d개 %d자 (상한 2,000자)" % (규칙수, 규칙글자))
    print()

    # ── 지난 점검이 조치를 남겼는지 먼저 따진다 ──
    앞선조치 = 지난_조치(지난)
    if 지난 and 앞선조치 in ("(적히지 않음)", "(비어 있음)"):
        print("  ■ ⚠ 지난 점검이 조치를 남기지 않았습니다")
        print("    재고 넘어가기만 하면 이 장치는 보고서일 뿐 개선 장치가 아닙니다.")
        print("    이번에는 반드시 '이번 조치:' 줄을 채우십시오.")
        print()
    elif 앞선조치:
        print("  ■ 지난 점검의 조치")
        print("    %s" % 앞선조치[:200])
        print("    → 그 조치가 겨냥한 부류의 숫자가 아래에서 줄었는지 확인할 것")
        print()

    # ── 부류별로 무엇이 늘었는지 재고 조치 후보를 뽑는다 ──
    부류자료 = 부류_읽기()
    if 부류자료:
        배정 = 부류자료.get("배정", {})
        기준 = datetime.now(timezone.utc) - timedelta(days=최근_일수)
        이번, 모르는것 = 부류별_실패(docs, 배정, 기준)
        지난기준 = 때(지난) if 지난 else None
        옛, _ = (부류별_실패(docs, 배정, 지난기준 - timedelta(days=최근_일수), 지난기준)
                 if 지난기준 else ({}, []))

        if 모르는것:
            print("  ■ 부류가 안 붙은 실패 %d건 — 먼저 부류를 붙이십시오" % len(모르는것))
            for d in 모르는것:
                print("    %s  %s" % (str(d.get("timestamp"))[:10],
                                      " ".join(str(d.get("summary", "")).split())[:60]))
            print("    → 붙인 뒤 %s 의 '배정'에 넣으면 다음 점검이 셉니다" % 부류_파일.name)
            print()

        후보 = 조치_후보(이번, 옛, 부류자료)
        if 후보:
            print("  ■ 이번에 볼 것 — 위 숫자에서 뽑았다 (급한 차례)")
            for i, 줄 in enumerate(후보[:4], 1):
                print("    %d. %s" % (i, 줄))
            print()
        else:
            print("  ■ 이번에 볼 것: 없음 — 최근 %d일에 부류가 붙은 실패가 없습니다" % 최근_일수)
            print()
    else:
        print("  ■ 부류 자료(%s)를 못 읽어 조치 후보를 뽑지 못했습니다" % 부류_파일.name)
        print()

    # 이 두 줄은 원래 세션 시작 알림(hooks/weekly_review_check.py)에 있었다. 알림이
    # 매 세션 같은 절차를 되풀이해 줄이면서 이 도구 출력으로 옮겼다(2026-11-27).
    print("  ■ 다음 차례 — 고를 것과 승인은 사용자가 한다")
    print("    위 후보 중 하나를 골라 실제로 조치한다(검사 만들기·상시 규칙 고치기·")
    print("    이미 있는 검사가 왜 못 막았는지 찾아 고치기). 끝나면 namu_record로")
    print("    교훈 그릇에 남기고, 꼬리표에 '%s'을 넣는다." % "나무점검")
    print()
    print("  ■ 나무에 남길 때 본문에 아래 여섯 줄을 그대로 넣는다")
    print("    (다음 점검이 이 줄을 읽어 대조하고, 조치를 안 남기면 잡아낸다)")
    print()
    print("    세션당 어긋남: %.2f" % A)
    print("    세션당 어긋남(옛 정의): %.2f" % 옛_A)
    print("    세션당 구조 표지: %.2f" % B)
    print("    최근 교훈: %d" % 교훈수)
    print("    상시 규칙 글자: %d" % 규칙글자)
    print("    이번 조치: <무엇을 바꿨는지 한 줄. 안 바꿨으면 '없음 — 이유'>")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(주된흐름())
