"""공유 세션 컨텍스트 헬퍼 — session_recall.py(Claude Code)와 session_inject.py(agy)가 공동 호출.

conn은 호출자가 열고 닫는다. 예외는 삼키지 않고 호출자가 처리.
단, 개별 파일 파싱 실패는 해당 파일만 스킵하고 진행.
"""
import os
import re
import subprocess
from pathlib import Path

# `_extract_task_title`은 원문 그대로가 필요한 곳(교훈 검색 질의)에서만 쓴다 —
# 거기서는 제목에 남은 task 이름이 오히려 검색어로 쓸모 있다. 화면 표기는
# slug를 걷어낸 `task_title`을 쓴다.
from task_resolve import _extract_task_title, _latest_log_ts, _line_tag
from task_resolve import find_active_task as _resolve_task
from task_resolve import find_latest_closed_task as _find_latest_closed_task
from task_resolve import (
    check_project_marker_conflict,
    find_open_tasks,
    has_legacy_tasks,
    journal,
    latest_record_date,
    next_note,
    next_why,
    one_line as _one_line,
    open_tasks_briefing,
    pins_by_slug,
    record_project_marker,
    strip_slug_prefix as _strip_slug_prefix,
    task_title as _title_without_slug,
)
from task_resolve import TITLE_LINE_LIMIT as _TITLE_LIMIT


def _same_resolved_path(a: str | Path, b: str | Path) -> bool:
    """두 경로가 같은 실제 위치를 가리키는지(realpath 비교). ~/.namu behind 경고가
    project_dir(현재 프로젝트)와 우연히 같은 저장소일 때(예: 개발 repo 자체를
    ~/.namu로 쓰는 극단적 설정) 같은 fetch를 두 번 하지 않기 위한 중복 방지용이다.
    비교 자체가 실패해도(존재하지 않는 경로 등) 예외를 전파하지 않고 다르다고 본다
    (실패 시 두 번 체크되는 게 아예 안 되는 것보다 안전)."""
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


_CARRYOVER_RE = re.compile(r"이월:\s*(.+)")


def _extract_carryover(log_path: Path) -> str | None:
    """log.md에서 '마지막 [완료] 줄'의 '이월:' 마커 뒤 텍스트를 추출. 없으면 None.

    이월 텍스트는 마커 뒤 첫 문장 경계('. ')까지만 취한다 — 실물 로그(namu-25/26)는
    이월 항목 뒤에 "커밋·푸시 진행" 같은 무관한 후속 메모가 이어 붙기 때문.
    """
    try:
        lines = log_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None

    last_done_line = None
    for line in lines:
        if _line_tag(line) == "완료":
            last_done_line = line

    if last_done_line is None:
        return None

    match = _CARRYOVER_RE.search(last_done_line)
    if not match:
        return None

    text = match.group(1).strip()
    cut = text.find(". ")
    if cut != -1:
        text = text[: cut + 1]
    text = text.strip()
    return text or None


def _git_check_log_path(project_dir: str | Path) -> Path | None:
    """git 동기화 체크 물증 로그 경로 — namu_statusline.py의 _log_path와 같은 규칙으로
    cfg.NAMU_DATA_ROOT(namu-35: 고정 `~/.namu`) 아래 db/에 남긴다(렌더 로그 옆).

    project_dir는 더 이상 폴백으로 쓰이지 않는다 — 데이터 루트가 고정 상수라 항상
    존재하므로, 예전처럼 "값이 없을 때 project_dir로 대체" 분기를 둘 이유가 없다.
    cfg는 함수 내부에서 import해 테스트가 config 모듈 속성을 monkeypatch로
    격리할 수 있게 한다(모듈 관례와 동일).
    """
    import config as cfg

    return cfg.NAMU_DATA_ROOT / "db" / "git_check.log"


def _append_git_check_log(project_dir: str | Path, line: str) -> None:
    """git 체크 실패 사유 1줄 기록. 로깅 실패가 세션 시작을 막으면 안 되므로 전예외 무음.

    시각은 `cfg.now()`(기준 시간대)로 찍는다 — 이유는 `memory_sync._append_sync_log`와
    같다. 같은 기계 안에서 이 로그와 작업일지의 시간대가 갈리면 고장을 뒤쫓을 수 없다.
    """
    import config as cfg

    try:
        path = _git_check_log_path(project_dir)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = cfg.now().strftime("%Y-%m-%d %H:%M:%S")
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{stamp} | {line}\n")
    except Exception:
        pass


def check_git_behind(project_dir: str | Path) -> int | None:
    """project_dir의 원격 대비 behind 커밋 수 반환. 판정 불가/실패 시 None(무음 스킵).

    비 git 폴더·upstream 미설정·오프라인·타임아웃 등 모든 실패는 None으로 무음
    처리하되, 사유 1줄을 물증 로그에 남긴다(무음 실패 잠복 금지 — namu_statusline.py
    렌더 로그와 동일 원칙). 세션 시작 지연 요인이므로 각 git 호출은 3초 타임아웃.
    환경변수 NAMU_GIT_CHECK=0이면 아예 스킵한다(훅 지연 회피 스위치).
    """
    if os.environ.get("NAMU_GIT_CHECK") == "0":
        return None

    pd = str(project_dir)
    try:
        fetch = subprocess.run(
            ["git", "-C", pd, "fetch", "--quiet"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            shell=False,
            stdin=subprocess.DEVNULL,  # 서버 stdin(파이프) 상속 차단 (namu-38, memory_sync 규약 참조)
        )
        if fetch.returncode != 0:
            _append_git_check_log(
                pd, f"SKIP fetch rc={fetch.returncode} err={(fetch.stderr or '').strip()[:200]}"
            )
            return None

        count_res = subprocess.run(
            ["git", "-C", pd, "rev-list", "--count", "HEAD..@{upstream}"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            shell=False,
            stdin=subprocess.DEVNULL,  # 서버 stdin(파이프) 상속 차단 (namu-38)
        )
        if count_res.returncode != 0:
            _append_git_check_log(
                pd,
                f"SKIP rev-list rc={count_res.returncode} err={(count_res.stderr or '').strip()[:200]}",
            )
            return None

        return int(count_res.stdout.strip())
    except Exception as exc:
        _append_git_check_log(pd, f"SKIP {type(exc).__name__}: {exc}")
        return None


def find_active_task(project_dir: str | Path) -> Path | None:
    """project_dir 기준 개인 풀 tasks 루트에서 가장 최근에 진행 중인 task 폴더 반환.
    없으면 None.

    tasks 저장 위치는 `cfg.tasks_dir_for(project_dir)` = `~/.namu/tasks/<basename>/`
    (namu-34)이며, 메모리(cfg.NAMU_DATA_ROOT)와는 별개다.
    """
    import config as cfg

    tasks_dir = cfg.tasks_dir_for(project_dir)
    result = _resolve_task(tasks_dir)
    if result is None:
        return None
    return tasks_dir / result[0]


# 브리핑에 세우는 최근 활동 줄 수 / 열린 task 줄 수. 나머지는 "… (N개 더)"로 접는다
# (CLI 한 화면을 넘기면 사용자가 스크롤백으로 되짚지 못한다).
_JOURNAL_LINES = 8
_OPEN_TASK_LINES = 5
# 다른 방(프로젝트) 열린 task 줄 수 (namu-63) — 이 방 목록보다 짧게 접는다. 다른
# 방은 "여기 뭔가 열려 있다"는 신호만 주면 되고, 상세는 그 폴더에서 세션을 열어야
# 재진입 지점(다음:)이 의미가 있다.
_OTHER_ROOM_LINES = 3


def _short_date(ts: str) -> str:
    """`2026-07-25 09:00:00` → `07-25`."""
    return ts[5:10]


# 제목에서 slug 접두를 걷어내는 일은 task_resolve로 옮겼다(namu-64 재검토) —
# 브리핑 렌더에서만 걷어내니 같은 데이터를 쓰는 --all --json·namu_recall·대시보드에
# 중복이 그대로 새어 나갔다. 여기서는 옛 이름(`_strip_slug_prefix`/
# `_title_without_slug`)으로 계속 부른다(import 별칭).


# 문장 경계: 마침표/물음표/느낌표 + 공백. `_split_sentences`가 이 뒤에서 숫자
# 사이(버전 문자열 등)인지 한 번 더 확인해 걸러낸다(정규식만으로는 "0.1.26"처럼
# 공백이 아예 없는 경우까지만 자동으로 안전하고, "9. 0.1.40으로" 같이 숫자 뒤
# 공백 다음이 다시 숫자인 경우는 별도 판정이 필요하다).
_SENTENCE_END_RE = re.compile(r"[.!?]\s+")


def _split_sentences(text: str) -> list[str]:
    """마침표·물음표·느낌표 + 공백을 기준으로 문장 단위로 쪼갠다 — ▸(맨 위) task의
    `다음:`을 하위 목록 여러 줄로 나눠 읽기 쉽게 하기 위함(namu-64).

    (namu-57 1-2가 세운) "자르지 않는다"는 성질을 그대로 유지한다 — 폭 기준
    하드랩(textwrap)은 쓰지 않는다(마크다운 렌더러가 부드러운 줄바꿈을 뭉개
    화면에 반영되지 않는다).
    글자 보존 불변식: 반환값을 공백 하나로 이으면 원문(공백 정규화 후)과
    정확히 같다 — 조각을 자르지도, 버리지도 않는다.

    숫자 바로 앞(마침표 직전)과 공백 다음 첫 글자가 둘 다 숫자면 문장 경계로
    보지 않는다 — `v0.1.39`, `0.1.26` 같은 버전 문자열은 자체로는 마침표 뒤에
    공백이 없어 이미 안전하지만, "...9. 0.1.40으로..."처럼 숫자로 끝난 문장
    바로 뒤에 또 다른 숫자로 시작하는 버전이 오면 소수점/버전 표기로 오인해
    잘못 쪼갤 수 있어 이 경우만 별도로 막는다.
    """
    normalized = " ".join(text.split())
    if not normalized:
        return []

    sentences: list[str] = []
    start = 0
    for m in _SENTENCE_END_RE.finditer(normalized):
        punct_pos = m.start()
        before = normalized[punct_pos - 1] if punct_pos > 0 else ""
        after = normalized[m.end()] if m.end() < len(normalized) else ""
        if before.isdigit() and after.isdigit():
            continue  # 소수점/버전 표기 — 문장 경계 아님
        sentences.append(normalized[start : m.end()].rstrip())
        start = m.end()
    tail = normalized[start:]
    if tail:
        sentences.append(tail)
    return sentences


def _detail_pointer(record_date: str) -> str:
    """`상세:` 줄의 본문 — "경위는 저기 있다"고 가리키는 한 문장(2026-09-10).

    이 문장은 매번 같은 모양이라 모델이 쓸 이유가 없는데, 지금까지는 모델이 `[다음]`
    줄 안에 손으로 적었다. 그 줄에는 300자 상한(`task_resolve.NEXT_LINE_LIMIT`)이
    걸려 있고 상한은 모델이 쓴 글 **전체**를 세므로, 매번 똑같은 안내 문장이 요약이
    쓸 자리를 갉아먹었다(실측: `namu-self-improvement-loop`의 136자 중 66자).
    문장을 나무가 만들어 붙이면 상한은 요약만 세게 된다 — 상한 값도, 상한이 걸리는
    대상도 그대로 두고 모델이 그 문장을 쓸 필요만 없앴다.
    """
    return f"이 작업의 {record_date} `기록`의 상세 칸에 있다(namu_search로 꺼낸다)."


def _build_next_block(
    note: str, why: str | None = None, record_date: str | None = None
) -> str:
    """▸(맨 위) task의 `다음:` 블록 — 문장을 하위 목록 항목으로 한 줄씩 나눠 렌더.

    첫 문장은 기존과 같은 `- 다음: <문장>` 줄에 싣고, 이후 문장은 같은 계층
    (`  - <문장>`)의 후속 줄로 이어 붙인다 — 목록 서식이 깨지지 않게 기존
    `- 다음: ...` 하위 줄과 들여쓰기를 맞춘다(namu-64). 문장이 하나뿐이면
    기존(namu-57 1-2) 전문 한 줄 표시와 동일한 결과가 나온다(회귀 없음).

    `왜:`·`상세:` 두 줄도 여기서 붙인다(2026-09-10). `왜:`는 원래 부르는 쪽이
    문자열 뒤에 이어 붙였는데, 그 자리에 `상세:`까지 더하면 줄 차례(다음→왜→상세)가
    두 파일에 나뉘어 한쪽만 고쳐지는 종류의 결함이 된다. 차례를 한 함수 안에 둔다.
    `record_date`가 None이면(그 task에 `[기록]` 항목이 하나도 없으면) `상세:` 줄은
    아예 붙지 않는다 — 가리킬 곳이 없는데 가리키는 문장을 내면 거짓말이 된다.
    """
    sentences = _split_sentences(note)
    if sentences:
        lines = [f"\n  - 다음: {sentences[0]}"]
        for s in sentences[1:]:
            lines.append(f"\n  - {s}")
    else:
        lines = ["\n  - 다음: (기록 없음)"]
    # ▸는 이어받는 지점이라 '왜'까지 한 줄 더 붙인다(namu-65, 사용자 결정).
    if why:
        lines.append(f"\n  - 왜: {_one_line(why)}")
    if record_date:
        lines.append(f"\n  - 상세: {_detail_pointer(record_date)}")
    return "".join(lines)


def _build_other_room_lines(other_rows: list[dict[str, str | None]]) -> list[str]:
    """"다른 방"(다른 프로젝트 폴더) 열린 task 목록 줄들(namu-63).

    각 행은 `open_tasks_briefing()`이 준 `{project, slug, title, last_ts, next}` 그대로
    쓴다 — 다른 방은 제목만 보여주고 `다음:`은 붙이지 않는다(재진입은 그 폴더에서
    세션을 열어야 의미가 있다). 제목은 반드시 `_strip_slug_prefix`를 거친다 —
    실물 task.md 제목 관행(`# <slug> — 설명`)이 slug로 시작해, 이미 굵게 쓴
    slug 뒤에 원문 제목을 그대로 붙이면 "**task-b** — task-b — 다른 방 작업"처럼
    같은 이름이 줄 안에서 두 번 찍힌다(검수 지적, namu-63 재검토).
    """
    lines = [f"**다른 방 {len(other_rows)}개**"]
    for row in other_rows[:_OTHER_ROOM_LINES]:
        date = _short_date(row["last_ts"]) if row["last_ts"] else "?"
        slug = row["slug"] or ""
        title = _one_line(_strip_slug_prefix(row["title"] or slug, slug), _TITLE_LIMIT)
        # 다른 방에 꽂힌 책갈피도 표시한다(namu-70) — 그 방에 들어가기 전에
        # "저기 이어서 할 게 정해져 있다"는 것이 보여야 이 표시가 값을 한다.
        pin_head = "📌 " if row.get("pin_machine") else ""
        pin_mark = f" `{row['pin_machine']}가 꽂음`" if row.get("pin_machine") else ""
        lines.append(f"- `{row['project']}` {pin_head}**{slug}** — {title}  `{date}`{pin_mark}")
    if len(other_rows) > _OTHER_ROOM_LINES:
        lines.append(f"- … ({len(other_rows) - _OTHER_ROOM_LINES}개 더)")
    return lines


def _build_this_room_lines(
    open_tasks: list[Path],
    pins: dict[str, dict[str, str]] | None = None,
    rest_next: bool = True,
) -> tuple[list[str], int]:
    """"이 방" 열린 task 목록 줄들 + "다음" 기록이 없는 task 개수 반환.

    다른 방 유무와 무관하게 항상 같은 형식을 쓴다(검수 지적 — 날짜 표기가
    상황에 따라 붙었다 안 붙었다 하면 같은 섹션이 형식만 달라져 혼란스럽다).
    이 방/다른 방 분기(namu-63)에서 이 렌더 로직이 두 벌로 복사돼 있던 것도
    이 헬퍼 하나로 합쳤다 — 한쪽만 고치는 드리프트를 막기 위함.

    ▸(맨 위)만 `다음:`을 전문으로 싣는다(namu-57 1-2 보완, `_split_sentences`
    참고) — 그 한 줄이 재진입 지점이라 잘리면 안 된다. 한도는 `_OPEN_TASK_LINES`,
    초과분은 "… (N개 더)"로 접는다.

    ▸ 항목은 제목 서식으로 강조한다(namu-64) — 마크다운은 색을 고를 수 없어
    굵기+색을 함께 얻는 방법이 이것뿐이다. 앞뒤로 빈 줄을 둬 나머지 목록과
    시각적으로 분리한다(사용자 지적 — "다음에 이어갈 작업이 눈에 안 띈다").
    단계는 반드시 구역 제목(`### 📂 열린 task …`)보다 **한 단계 아래**(`####`)
    여야 한다 — 같은 `###`를 쓰면 크기·색이 구역 제목과 동일해져 ▸가 "이어갈
    작업"이 아니라 새 구역처럼 보인다(검수 지적, namu-64 재검토).

    `rest_next=False`(짧은 브리핑)면 ▸ 아래 항목은 이름 줄만 싣는다 — 이어받는
    지점은 맨 위 하나이고, 나머지의 `다음:`은 그 작업을 고를 때 검색으로 읽는다.
    """
    pins = pins or {}
    lines: list[str] = []
    missing_next = 0
    for i, task_dir in enumerate(open_tasks):
        note = next_note(task_dir)
        if note is None:
            missing_next += 1
        if i >= _OPEN_TASK_LINES:
            continue
        ts = _latest_log_ts(task_dir / "log.md")
        date = _short_date(f"{ts[0]} {ts[1]}") if ts else "?"
        pin = pins.get(task_dir.name)
        # 책갈피가 꽂힌 줄에는 어느 PC가 꽂았는지까지 붙인다(namu-70) — 두 PC가
        # 각자 꽂을 수 있으므로, 표시만 있고 주인이 없으면 "내가 꽂았나?"가 된다.
        # 📌 자체는 줄 앞(맨 위는 제목 머리, 나머지는 항목 머리)에만 찍는다 —
        # 한 줄에 두 번 나오면 표시가 아니라 잡음이 된다(실측 후 다듬음).
        pin_mark = f" `{pin['machine']}가 꽂음`" if pin else ""
        title = (
            f"{'📌 ' if pin and i > 0 else ''}**{task_dir.name}** — "
            f"{_one_line(_title_without_slug(task_dir), _TITLE_LIMIT)}  `{date}`{pin_mark}"
        )
        if i == 0:
            # 세 줄(다음·왜·상세)의 차례는 `_build_next_block` 안에 있다 — 여기서
            # 문자열을 이어 붙이면 차례가 두 파일로 갈린다.
            next_block = _build_next_block(
                note or "", next_why(task_dir), latest_record_date(task_dir)
            )
            head = "📌" if pin else "▸"
            lines.append(f"\n#### {head} {title}\n{next_block}")
        elif rest_next:
            next_text = _one_line(note) if note else "(기록 없음)"
            lines.append(f"- {title}\n  - 다음: {next_text}")
        else:
            lines.append(f"- {title}")
    if len(open_tasks) > _OPEN_TASK_LINES:
        lines.append(f"- … ({len(open_tasks) - _OPEN_TASK_LINES}개 더)")
    return lines, missing_next


# `다음:` 칸에는 요약만 들어간다(mcp_server.NEXT_LINE_LIMIT이 300자로 막는다). 경위는
# 같은 작업일지의 `상세` 칸에 들어가고, 브리핑은 한 줄 요약만 싣는다. 그러니 "이어서
# 하자"는 말을 받았을 때 이 칸만 읽고 착수하면 기준선·측정값·미결 사항을 모르는 채로
# 시작한다. 2026-09-10 사용자 요청으로 읽기를 먼저 지시한다.
#
# 처음에는 경위를 작업 폴더 안의 파일로 옮기게 했는데 그 판을 걷었다 — 웹에서 나무를
# 쓰면 그 파일을 열 방법이 없다(검색 색인은 log.md와 task.md만 담고, 웹 도구에는
# 작업 폴더의 파일을 읽는 것이 없다). `상세` 칸은 브리핑에 안 실리면서 검색으로는
# 그대로 꺼내지므로, 파일을 만들 이유 자체가 없었다.
_RESUME_READ_FIRST_NOTE = (
    "`다음:` 칸에는 **요약만** 들어 있습니다(300자 상한). 경위·측정값·미결 사항은 그 "
    "task의 작업일지 `상세` 칸에 있고 브리핑에는 실리지 않으니, **착수하기 전에** "
    "`namu_search(bowl='tasks', task='<task 이름>')`으로 그 task의 최근 기록을 "
    "읽으세요."
)


def _open_task_explain_lines(missing_next: int, pinned: bool = False) -> list[str]:
    """맨 위 항목 설명 문단 + "다음" 기록 없는 task 경고. 이 방에 열린 task가 있을 때만 붙인다.

    `다음:` 칸은 300자 상한(mcp_server.NEXT_LINE_LIMIT)이 걸려 요약만 실린다. 경위는
    같은 작업일지의 `상세` 칸에 있고 브리핑에는 실리지 않으므로, 그 칸만 읽고 착수하면
    기준선과 측정값을 모른 채 시작한다 — 먼저 읽으라는 지시를 함께 낸다(2026-09-10
    사용자 요청). 상세는 _RESUME_READ_FIRST_NOTE 선언부에 적었다.

    (namu-70) **왜 이게 맨 위인지**를 반드시 적는다 — 지금까지 정렬 기준이 화면
    어디에도 없어서, 26초 늦게 만든 사소한 작업이 앞자리를 차지한 것을 사용자가
    알 방법이 없었다. 책갈피가 꽂혀 있으면 그것이 이유이고, 없으면 최근 활동순이
    이유다. 둘 다 한 문장으로 밝힌다.
    """
    if pinned:
        lines = [
            "📌는 **사용자가 꽂아둔 책갈피**입니다 — 그래서 맨 위입니다(여러 개면 최근에 "
            "꽂은 순, 나머지는 최근 활동순). 사용자가 대상을 지목하지 않고 \"이어서 하자\"고만 "
            "하면 **되묻지 말고 📌의 `다음:`부터 착수하세요**. 책갈피를 옮기려면 "
            "`namu_task_pin`, 빼려면 `namu_task_unpin`입니다(작업을 닫으면 자동으로 빠집니다)."
        ]
        lines.append(_RESUME_READ_FIRST_NOTE)
    else:
        lines = [
            "이 목록은 **최근 활동순**입니다(중요도순이 아닙니다) — ▸는 가장 최근 활동한 "
            "task일 뿐 **단정이 아닙니다**. 나머지도 전부 열려 있습니다. 다만 사용자가 대상을 "
            "지목하지 않고 \"이어서 하자\"고만 하면 **되묻지 말고 ▸의 `다음:`부터 착수하세요** "
            "— 이어갈 지점은 이미 log의 마지막 `[다음]` 줄에 적혀 있으니 사용자에게 다시 물을 "
            "이유가 없습니다. 다른 task를 원하면 사용자가 이름을 댑니다. 사용자가 \"다음엔 "
            "이것부터\"라고 정해두면 `namu_task_pin`으로 책갈피를 꽂으세요 — 다음 세션부터 "
            "📌로 맨 위에 섭니다."
        ]
        lines.append(_RESUME_READ_FIRST_NOTE)
    if missing_next:
        lines.append(
            f"⚠ \"다음\" 기록이 없는 task {missing_next}개 — 세션 끝에 log.md에 "
            "`[다음] YYYY-MM-DD HH:MM:SS <machine> · <다음 세션이 시작할 지점>` 한 줄을 "
            "남기면 다음 세션부터 여기에 표시됩니다."
        )
    return lines


def _build_task_section(project_dir: str | Path, tasks_dir: Path) -> tuple[list[str], str | None]:
    """(브리핑 본문 줄들, 맨 위 task 제목) 반환.

    형식 3원칙(namu-57 1-2):
      ① "진행 중 1개" 단정 제거 — 열린 task를 전부 세운다(맨 위 ▸는 추천일 뿐)
      ② "다음" 기록이 없으면 그렇다고 말한다 — 지금까지는 조용한 빈칸이라
         사용자가 왜 안 나오는지 알 수 없었다
      ③ 시간순 활동을 맨 위에 — 사용자가 실제로 묻는 "어제 뭐 했지"에 먼저 답한다

    다른 방(cross-room, namu-63): 이 방(현재 프로젝트) 밖에도 열린 task가 있으면
    "다른 방" 블록을 덧붙인다 — `open_tasks_briefing(projects=None)`(개인 풀 전체
    순회, namu-57 2단계에 이미 있던 함수)로 조회하고 이 방을 뺀 나머지만 쓴다.
    새 순회 로직은 짜지 않는다.

    이 방·다른 방이 전부 0개면 ([], None). 이 방은 0개인데 다른 방에만 있으면
    task_section은 다른 방 블록만 담아 반환하고 top_title은 여전히 None이다
    (호출자 build_context_markdown이 top_title 유무로 "관련 교훈 검색 대상 task가
    있는지"를 판단하므로 — 다른 방 task는 "지금 이 세션에서 이어갈 대상"이
    아니다).
    """
    open_tasks = find_open_tasks(tasks_dir)
    project_name = tasks_dir.name
    other_rows = [r for r in open_tasks_briefing() if r["project"] != project_name]

    if not open_tasks and not other_rows:
        return ([], None)

    parts: list[str] = []

    if open_tasks:
        entries = journal(project=project_dir, limit=_JOURNAL_LINES)
        if entries:
            parts.append("### 🕘 최근 활동 (시간순, task 무관)")
            for e in entries:
                machine = f"{e['machine']} · " if e["machine"] else ""
                tag = f"[{e['tag']}] " if e["tag"] else ""
                parts.append(
                    f"- `{_short_date(e['ts'])}` {machine}**{e['task_slug']}** {tag}{_one_line(e['text'])}"
                )
            parts.append("")

    pins = pins_by_slug(tasks_dir)
    # 맨 위 항목이 책갈피 때문에 거기 있는가 — 설명 문구가 갈리는 기준(namu-70).
    # find_open_tasks가 이미 책갈피를 앞으로 당겨 놨으므로 첫 항목만 보면 된다.
    top_pinned = bool(open_tasks) and open_tasks[0].name in pins
    this_room_lines, missing_next = _build_this_room_lines(open_tasks, pins)

    if not other_rows:
        # 다른 방이 하나도 없으면 기존 출력 그대로(namu-63 확정 형식 — 회귀 방지).
        # 헤더 문구·▸ 전문 규칙은 유지하되, "이 방" 항목 형식(날짜 포함)은
        # 다른 방 유무와 무관하게 항상 동일하다(검수 지적 — 날짜 표기 통일).
        parts.append(f"### 📂 열린 task {len(open_tasks)}개")
        parts.extend(this_room_lines)
        parts.append("")
        parts.extend(_open_task_explain_lines(missing_next, top_pinned))
        parts.append("")
        return (parts, _extract_task_title(open_tasks[0] / "task.md"))

    # 다른 방이 있는 경우(namu-63 확정 형식): "이 방 N개 · 다른 방 M개" 헤더로 합산.
    parts.append(
        f"### 📂 열린 task — 이 방 {len(open_tasks)}개 · 다른 방 {len(other_rows)}개"
    )
    parts.append("")

    if open_tasks:
        parts.append(f"**이 방** ({project_name})")
        parts.extend(this_room_lines)
    else:
        parts.append(
            f"⚠ 이 방({project_name})에는 열린 작업이 없습니다 — "
            "이어가려면 그 폴더에서 세션을 여세요."
        )
    parts.append("")

    parts.extend(_build_other_room_lines(other_rows))
    parts.append("")

    if open_tasks:
        parts.extend(_open_task_explain_lines(missing_next, top_pinned))
        parts.append("")
        return (parts, _extract_task_title(open_tasks[0] / "task.md"))

    return (parts, None)


_WELCOME_MARKDOWN = (
    "## 🌳 NAMU 준비됨\n\n"
    "아직 기록된 작업·교훈이 없습니다 (신규 환경이면 정상입니다).\n\n"
    "- 설치 확인: `/mcp`에서 `namu-memory`가 connected인지, 또는 recall을 요청해 "
    "\"비어 있음\" 응답이 오는지 확인하세요.\n"
    "- `/namu-task`로 첫 작업을 시작할 수 있습니다."
)


def _build_memo_section(brief: bool = False, for_human: bool = False) -> list[str]:
    """붙어 있는 스틱노트 섹션(namu-56). 한 장도 없으면 빈 목록(섹션 자체 없음).

    task/교훈보다 **앞에** 놓는다 — 메모는 사용자가 "이거 좀 갖고 있어"라고 맡긴
    것이라 세션 시작 시 눈에 띄어야 제 역할을 한다. 파일이 깨져 있어도 브리핑
    전체를 죽이지 않는다(memo.load_all이 빈 목록으로 흡수).

    id는 앞부분만 보여준다(26자를 그대로 실으면 본문이 묻힌다). 자르는 길이는
    memo.short_ids가 목록을 보고 정한다 — 고정 8자로 자르면 같은 밀리초에 붙인
    메모끼리 앞자리가 겹쳐, 화면의 값을 복사해도 떼기가 거절되는 일이 생긴다.

    짧은 브리핑(`brief=True`)은 요약과 id만 싣는다 — 붙인 시각·기기는 떼기 판단에
    쓰이지 않고, id는 `namu_memo_remove`에 그대로 넣어야 하므로 남긴다.
    """
    import memo

    memos = memo.load_all()
    if not memos:
        return []

    shorts = memo.short_ids(memos)
    lines = [f"### 📌 붙여둔 메모 {len(memos)}장"]
    for m in memos:
        stamp = str(m.get("timestamp") or "")[:16].replace("T", " ")
        short_id = shorts.get(str(m.get("id") or ""), "")
        # 브리핑에는 요약 한 줄만 싣는다(namu-65 완료조건 10) — 원문은 memo.yaml과
        # namu_recall에 그대로 남는다. 3층 이전 메모는 옛 text가 요약 자리를 대신하므로
        # 화면이 종전과 같다.
        summary, _reason, _body = memo.layers(m)
        if brief:
            lines.append(f"- {summary}  (id `{short_id}`)")
        else:
            lines.append(f"- {summary}  ({stamp} {m.get('machine', '')} · id `{short_id}`)")
    if for_human:
        lines.append("")
    else:
        lines.append("※ 다 쓴 메모는 `namu_memo_remove`로 떼세요(떼면 파일에서 사라집니다).\n")
    return lines


def _collect_warnings(project_dir: str | Path, machine: str, tasks_dir: Path) -> str | None:
    """브리핑 맨 앞에 붙는 경고 덩어리(없으면 None). 긴 판과 짧은 판이 함께 쓴다.

    각 경고가 왜 있는지는 `build_context_markdown` 설명에 적었다.
    """
    import config as cfg

    warnings: list[str] = []

    # 시작 동기화 실패 경고를 맨 앞에 둔다(namu-entrypoint-pull-resilience) — 아래
    # "원격 미동기화"보다 먼저인 이유는, 받아오기가 아예 실패한 상태에서는 "몇 커밋
    # 뒤처졌다"가 원인이 아니라 증상이기 때문이다. 받아오기가 성공하면 저절로 사라진다.
    import startup_sync

    startup_warning = startup_sync.warning_markdown(cfg.NAMU_DATA_ROOT)
    if startup_warning:
        warnings.append(startup_warning)

    behind = check_git_behind(project_dir)
    if behind is not None and behind > 0:
        warnings.append(
            f"### ⚠ 원격 미동기화 — 원격에 새 커밋 {behind}개\n\n"
            "이 브리핑은 낡은 상태일 수 있습니다. AI는 다른 작업 전에: "
            "① 사용자에게 보고하고 승인받아 `git pull --ff-only` 실행 "
            "② pull 후 tasks/ 상태를 다시 읽어 진행 중 task·다음 작업을 재안내할 것.\n"
        )

    # 데이터 루트는 cfg.NAMU_DATA_ROOT 하나다(namu-35) — `Path.home()/".namu"`를 여기서
    # 따로 적으면 테스트가 데이터 루트를 격리해도 이 검사만 진짜 ~/.namu에 git을 돌린다.
    home_namu = cfg.NAMU_DATA_ROOT
    if not _same_resolved_path(project_dir, home_namu):
        home_behind = check_git_behind(home_namu)
        if home_behind is not None and home_behind > 0:
            warnings.append(
                f"### ⚠ 개인 풀(~/.namu) 미동기화 — 원격에 새 커밋 {home_behind}개\n\n"
                "tasks·개인전역지식이 낡은 상태일 수 있습니다. AI는 다른 작업 전에: "
                "① 사용자에게 보고하고 승인받아 `git -C ~/.namu pull --ff-only` 실행 "
                "② pull 후 tasks/ 상태를 다시 읽어 진행 중 task·다음 작업을 재안내할 것.\n"
            )

    conflict = check_project_marker_conflict(tasks_dir, machine, str(project_dir))
    if conflict is not None:
        registered, current = conflict
        warnings.append(
            f"⚠ 프로젝트 키 충돌 — 다른 경로의 동명 프로젝트가 이 키"
            f"({tasks_dir.name})를 사용 중입니다 (등록: {registered} / 현재: {current}).\n"
        )
    record_project_marker(tasks_dir, machine, str(project_dir))

    if has_legacy_tasks(project_dir):
        warnings.append(
            f"⚠ 구 위치 task 발견 — `~/.namu/tasks/{tasks_dir.name}/`로 이관 필요.\n"
        )

    return "\n".join(warnings) if warnings else None


# 짧은 브리핑과 압축 직후 브리핑(2026-10-09 사용자 결정). 긴 브리핑은 실측 3,184자였고
# 그 세션에서 실제로 쓰인 것은 이어받을 작업의 `다음:` 한 줄이었다 — 최근 활동은 열린
# 작업의 `다음:`과 겹치고, 관련 교훈은 사용자가 할 일을 말하기 전에 골라 빗나가기
# 쉽고, 다른 방 목록은 그 방에 들어가야 의미가 있다. 그래서 세션 시작에는 이어받기와
# 쪽지만 싣고, 나머지는 `/namu`(namu_recall)로 부를 때 본다.
_FULL_BRIEFING_HINT = (
    "※ 최근 활동·다른 방 목록·관련 교훈을 담은 전체 브리핑은 `/namu`로 봅니다."
)

_BRIEF_RESUME_NOTE = (
    "사용자가 대상을 지목하지 않고 \"이어서 하자\"고만 하면 **되묻지 말고 맨 위 작업의 "
    "`다음:`부터 착수하세요**. 다음엔 이것부터라고 정해 두면 `namu_task_pin`으로 "
    "책갈피를 꽂습니다."
)


# 바로 전 세션의 인계(2026-12-05 사고). 지휘석(`project` 방)에서 "이어서 하자"를 받았는데
# 짧은 브리핑은 이 방 열린 작업만 보여 주고 "맨 위 작업부터"라고 지시했다. 이 방 맨 위는
# 11월에 꽂힌 낡은 책갈피 작업이었고, 바로 전 세션이 다른 방(`namu-voice-plugin`)에
# 남긴 `[다음]`은 "다른 방에 열린 작업 N개" 숫자 속에 묻혀 AI가 낡은 작업을 집었다.
#
# 판정: 모든 방의 열린 작업 중 마지막 기록 시각(last_ts)이 가장 늦은 것을 `latest`로
# 고른다. 이 방 맨 위 작업의 기준 시각은 max(그 작업의 last_ts, 그 작업에 꽂힌 책갈피의
# 꽂은 시각)이다 — 책갈피를 꽂은 것도 "다음엔 이것"이라는 사용자의 최근 의사이기 때문이다.
# `latest`가 맨 위 작업과 다르고 그 기준 시각보다 나중이면(이 방에 열린 작업이 없으면
# 무조건) ⏩ 칸을 세우고 지시를 ⏩ 쪽으로 돌린다. 같은 작업이면 출력은 예전 그대로다.
_BRIEF_HANDOFF_NOTE = (
    "⏩는 **바로 전 세션이 남긴 인계**입니다(모든 방을 통틀어 가장 최근에 기록된 열린 "
    "작업). 사용자가 대상을 지목하지 않고 \"이어서 하자\"고만 하면 **되묻지 말고 ⏩ "
    "바로 전 세션의 인계의 `다음:`부터 착수하세요**. 이 방 작업과 책갈피(📌)는 사용자가 "
    "지목할 때만 잡습니다."
)


def _handoff_other_room_note(project: str) -> str:
    """⏩ 작업이 다른 방 것일 때 붙이는 기록 위치 안내."""
    return (
        f"⏩ 작업은 `{project}` 방의 작업입니다 — 그 작업을 기록할 때는 namu_record의 "
        f"project 칸에 `{project}`를 적으세요."
    )


def _find_previous_handoff(
    all_rows: list[dict[str, str | None]],
    room_name: str,
    open_tasks: list[Path],
    pins: dict[str, dict[str, str]],
) -> dict[str, str | None] | None:
    """바로 전 세션의 인계(⏩)로 세울 작업 행. 세울 것이 없으면 None(판정은 위 주석).

    `all_rows`는 `open_tasks_briefing()`(모든 방) 결과, `pins`는 이 방의 `pins_by_slug`.
    시각은 둘 다 `YYYY-MM-DD HH:MM:SS` 문자열이라 문자열 비교로 선후를 가린다.
    """
    dated = [r for r in all_rows if r.get("last_ts")]
    if not dated:
        return None
    latest = max(dated, key=lambda r: r["last_ts"] or "")
    if not open_tasks:
        return latest
    top = open_tasks[0]
    if latest["project"] == room_name and latest["slug"] == top.name:
        return None
    ts = _latest_log_ts(top / "log.md")
    candidates = [f"{ts[0]} {ts[1]}"] if ts else []
    pin = pins.get(top.name)
    if pin and pin.get("ts"):
        candidates.append(pin["ts"])
    if candidates and (latest["last_ts"] or "") <= max(candidates):
        return None
    return latest


def _build_handoff_lines(row: dict[str, str | None]) -> list[str]:
    """⏩ 칸 — 머리 한 줄 + ▸와 같은 `다음:`/`왜:` 하위 줄(`_build_next_block` 재사용)."""
    last_ts = row["last_ts"] or ""
    when = last_ts[5:16]
    head = (
        f"### ⏩ 바로 전 세션의 인계 — **{row['slug']}** "
        f"({row['project']} 방, `{when}`)"
    )
    return [head + _build_next_block(row.get("next") or "", row.get("why")), ""]


def _other_room_count_line(other_rows: list[dict[str, str | None]]) -> str | None:
    """다른 방은 개수 한 줄만 — 목록은 그 방에 들어가거나 `/namu`로 볼 때 의미가 있다."""
    if not other_rows:
        return None
    pinned = sum(1 for r in other_rows if r.get("pin_machine"))
    pin_note = f"(책갈피 {pinned}개)" if pinned else ""
    return f"다른 방에 열린 작업 {len(other_rows)}개{pin_note}"


def build_brief_markdown(
    conn, machine: str, project_dir: str | Path, for_human: bool = False
) -> str | None:
    """세션을 처음 열 때의 짧은 브리핑 — 경고·쪽지·이 방 작업(맨 위만 `다음:`)·다른 방 개수.

    `for_human=True`는 사용자 화면(systemMessage)용이다 — 내용은 같고 AI에게 하는
    지시 문장 넷(쪽지 떼기·이어서 하자·상세 먼저 읽기·`/namu` 안내)만 뺀다
    (2026-11-27 사용자 요청: `/clear` 뒤 출력이 너무 많다). 화면용 요약을 따로 만들지
    않고 같은 함수에서 지시만 빼는 이유는, 두 벌을 따로 두면 내용이 갈라지기 때문이다.

    교훈과 최근 활동은 싣지 않는다(위 주석). 이 방에 열린 작업이 없으면 닫힌 작업의
    이월 후보를 싣는다 — 그것도 이어받기라서다. 보일 것이 하나도 없고 교훈도 0건이면
    신규 설치로 보고 환영 안내를 낸다(긴 판과 같은 이유, namu-25/26).
    """
    import db
    import config as cfg

    tasks_dir = cfg.tasks_dir_for(project_dir)
    warning = _collect_warnings(project_dir, machine, tasks_dir)

    parts: list[str] = ["## 🌳 NAMU — 이어받기\n"]
    memo_section = _build_memo_section(brief=True, for_human=for_human)
    parts.extend(memo_section)

    open_tasks = find_open_tasks(tasks_dir)
    all_rows = open_tasks_briefing()
    other_rows = [r for r in all_rows if r["project"] != tasks_dir.name]
    other_line = _other_room_count_line(other_rows)
    pins = pins_by_slug(tasks_dir)

    # 바로 전 세션의 인계(2026-12-05 사고, `_BRIEF_HANDOFF_NOTE` 위 주석) — 있으면 쪽지
    # 다음·이 방 목록 앞에 ⏩ 칸을 세우고 AI 지시를 그쪽으로 돌린다.
    handoff = _find_previous_handoff(all_rows, tasks_dir.name, open_tasks, pins)
    handoff_notes: list[str] = []
    if handoff is not None:
        parts.extend(_build_handoff_lines(handoff))
        handoff_notes.append(_BRIEF_HANDOFF_NOTE)
        if handoff["project"] != tasks_dir.name:
            handoff_notes.append(_handoff_other_room_note(handoff["project"] or ""))
        handoff_notes.append(_RESUME_READ_FIRST_NOTE)

    if open_tasks:
        room_lines, missing_next = _build_this_room_lines(open_tasks, pins, rest_next=False)
        parts.append(f"### 📂 이 방 열린 작업 {len(open_tasks)}개")
        parts.extend(room_lines)
        if not for_human:
            parts.append("")
            if handoff_notes:
                parts.extend(handoff_notes)
            else:
                parts.append(_BRIEF_RESUME_NOTE)
                parts.append(_RESUME_READ_FIRST_NOTE)
        if missing_next:
            parts.append(f"⚠ \"다음\" 기록이 없는 작업 {missing_next}개")
    else:
        closed_task = _find_latest_closed_task(tasks_dir)
        carryover = _extract_carryover(closed_task / "log.md") if closed_task else None
        if carryover:
            parts.append(f"### ⏭ 다음 작업 후보 (마감 task 이월: {closed_task.name})")
            parts.append(f"- {carryover}")
        elif (
            handoff is None
            and not memo_section
            and not other_line
            and not db.recall(conn, limit=1)
        ):
            return (warning + "\n" if warning else "") + _WELCOME_MARKDOWN
        else:
            parts.append(f"이 방({tasks_dir.name})에는 열린 작업이 없습니다.")
        if handoff_notes and not for_human:
            parts.append("")
            parts.extend(handoff_notes)

    if other_line:
        parts.append("")
        parts.append(other_line)
    if not for_human:
        parts.append(f"\n---\n{_FULL_BRIEFING_HINT}")
    result = "\n".join(parts)
    if warning:
        result = warning + "\n" + result
    return result


def build_compact_markdown(project_dir: str | Path) -> str | None:
    """대화를 압축한 직후의 한 덩어리 — 이어받을 작업의 `다음:` 블록만.

    압축 요약에 대화 흐름이 이미 담기므로 쪽지·경고·다른 방은 다시 싣지 않는다(쪽지와
    경고는 세션을 열 때 한 번 보였다). 이 방에 열린 작업이 없으면 낼 것이 없어 None.
    git을 묻거나 색인을 다시 만들지 않는다 — 압축은 한 세션에서 수십 번 일어난다.
    """
    import config as cfg

    tasks_dir = cfg.tasks_dir_for(project_dir)
    open_tasks = find_open_tasks(tasks_dir)
    if not open_tasks:
        return None
    room_lines, _ = _build_this_room_lines(open_tasks[:1], pins_by_slug(tasks_dir))
    return "\n".join(
        ["## 🌳 NAMU — 압축 뒤 이어받기", *room_lines, "", _FULL_BRIEFING_HINT]
    )


def build_context_markdown(conn, machine: str, project_dir: str | Path) -> str | None:
    """세션 컨텍스트 마크다운 조립.

    project_dir(현재 프로젝트 폴더) 기준 개인 풀 tasks 루트(`cfg.tasks_dir_for`,
    `~/.namu/tasks/<basename>/`, namu-34)에서 진행 중 task를 찾는다 — tasks는
    저장 위치가 메모리(conn, cfg.NAMU_DATA_ROOT 기준)와 분리돼 있다.

    진행 중 task도 교훈도 0건이면 완전한 침묵(None) 대신 짧은 환영 안내를 반환한다
    (신규 설치 사용자가 무응답을 "설치 실패"로 오인하는 문제 방지, namu-25/26).

    원격 저장소가 behind 상태면(fetch로 감지) 브리핑 맨 앞에 경고 섹션을 붙인다 —
    사용자가 CC를 켜기 전 git pull을 잊으면 이 브리핑 자체가 낡은 상태로 만들어지는
    문제(namu-27) 방지. 감지 불가/실패는 무음 스킵(check_git_behind가 보장).
    tasks·개인전역지식이 실제로 놓이는 `~/.namu`(개인 풀, namu-34) 저장소도 같은
    방식으로 behind 여부를 확인해 경고를 덧붙인다 — project_dir 저장소와 `~/.namu`는
    별개 git 저장소라 하나만 pull해선 다른 쪽 낡은 상태를 못 잡기 때문이다.

    프로젝트 키 충돌(다른 경로의 동명 프로젝트가 같은 machine에서 같은 키를 쓰는
    경우, namu-34 ②)과 구 위치(`project_dir/tasks/`) 잔존(namu-34 ⑤)도 여기서
    감지해 경고 1줄씩 붙인다 — 둘 다 감지·보고 전용이며 자동 조치는 하지 않는다.
    """
    import db
    import config as cfg

    tasks_dir = cfg.tasks_dir_for(project_dir)
    warning = _collect_warnings(project_dir, machine, tasks_dir)

    task_section, top_title = _build_task_section(project_dir, tasks_dir)
    parts: list[str] = ["## 🌳 NAMU — 세션 컨텍스트 자동 로딩\n"]
    memo_section = _build_memo_section()
    parts.extend(memo_section)

    if task_section:
        parts.extend(task_section)

    # top_title 기준(namu-63) — task_section이 아니다. 이 방(현재 프로젝트)에
    # 열린 task가 하나도 없으면 다른 방 task가 있어도 top_title은 None이고(다른
    # 방 task는 "지금 이어갈 대상"이 아니다), 이월·환영 분기가 그대로 살아남으며
    # 다른 방 블록(task_section)도 함께 실린다(완료조건 6번 — 섹션이 통째로
    # 사라지던 결함 수정).
    if top_title:
        # 교훈 검색어는 맨 위(가장 최근 활동) task 제목 — 열린 task 전부로 검색하면
        # 관련도가 흐려진다.
        learnings = db.recall(conn, query=top_title, limit=3)
        if learnings:
            parts.append("### 💡 관련 교훈")
            for it in learnings:
                parts.append(f"- [{it['outcome']}] {it['task']}: {it['reason']}")
    else:
        learnings = db.recall(conn, limit=5)

        closed_task = _find_latest_closed_task(tasks_dir)
        carryover = _extract_carryover(closed_task / "log.md") if closed_task else None

        if not learnings and not carryover and not task_section:
            # 보여줄 게 환영 안내뿐인 상황이라도 붙여둔 메모는 반드시 살린다 —
            # 사용자가 맡긴 것이 "아직 아무 기록도 없다"는 이유로 사라지면 안 된다.
            memo_block = ("\n".join(memo_section) + "\n") if memo_section else ""
            if warning:
                return warning + "\n" + memo_block + _WELCOME_MARKDOWN
            return memo_block + _WELCOME_MARKDOWN

        if learnings:
            parts.append("### 💡 최근 교훈")
            for it in learnings:
                parts.append(f"- [{it['outcome']}] {it['task']}: {it['reason']}")

        if carryover:
            parts.append(f"\n### ⏭ 다음 작업 후보 (마감 task 이월: {closed_task.name})")
            parts.append(f"- {carryover}")

    parts.append("\n---\n※ 새 교훈이 생기면 namu_record 도구로 저장하세요.")
    result = "\n".join(parts)
    if warning:
        result = warning + "\n" + result
    return result
