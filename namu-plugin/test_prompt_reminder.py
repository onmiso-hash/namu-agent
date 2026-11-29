"""namu-62 ② — UserPromptSubmit 훅(prompt_reminder)이 상시 주의 한 줄 알림을 매 입력에
붙이는지, 공용 모듈(profile_always)이 앞머리 블록과 알림을 같은 기준으로 만드는지 검증.

2026-11-29부터 본문 전체는 세션 앞머리(session_recall)에서 한 번만 싣고, 매 입력에는
주제로 만든 한 줄만 붙인다(경위는 hooks/prompt_reminder.py 머리글).

성질:
  1. `상시` 태그가 붙은 profile 사실만 센다(profile 전체를 올리면 무거워서 안 읽힌다).
  2. 해당 사실이 하나도 없으면 완전한 침묵 — 아무 설정도 안 한 사용자의 매 입력에
     빈 알림이 붙으면 안 된다.
  3. supersedes로 정정된 옛 사실은 세지 않는다(profile.active와 같은 기준).
  4. 매 입력에는 본문이 아니라 주제 한 줄만 붙는다 — 주제 앞 "상시 주의 — "는 뗀다.
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import profile_always  # noqa: E402

_HOOK_SRC = Path(__file__).parent / "hooks" / "prompt_reminder.py"


def _write_profile(home: Path, docs: list[dict]) -> Path:
    import yaml

    path = home / ".namu" / "memory" / "profile.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join("---\n" + yaml.safe_dump(d, allow_unicode=True) for d in docs),
        encoding="utf-8",
    )
    return path


def _run_hook(home: Path) -> subprocess.CompletedProcess:
    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PATH": "/usr/bin:/bin",
        "NAMU_MACHINE": "test",
        "PYTHONIOENCODING": "utf-8",
    }
    return subprocess.run(
        [sys.executable, str(_HOOK_SRC)],
        input=json.dumps({"prompt": "안녕", "hook_event_name": "UserPromptSubmit"}),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def _fact(fid: str, subject: str, statement: str, tags: list[str], supersedes=None) -> dict:
    return {
        "id": fid,
        "subject": subject,
        "statement": statement,
        "source": "테스트",
        "tags": tags,
        "supersedes": supersedes,
        "machine": "test",
        "verified_by": "human",
        "timestamp": "2026-07-27T00:00:00+00:00",
        "via": None,
    }


def _ctx(result: subprocess.CompletedProcess) -> str:
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    return out["hookSpecificOutput"]["additionalContext"]


def test_injects_one_line_from_always_subjects(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _write_profile(
        home,
        [
            _fact("A", "상시 주의 — 출력 형식", "핵심은 굵게, 전문용어는 풀어 쓴다", ["상시", "출력형식"]),
            _fact("B", "거주지", "서울에 산다", ["개인배경"]),
            _fact("C", "상시 주의 — 물음과 지시 가르기", "물음이면 답만 한다", ["상시"]),
        ],
    )

    ctx = _ctx(_run_hook(home))
    assert ctx == (
        "⚠ 상시 주의: 답을 쓰기 직전에 세션 앞머리의 상시 주의 2가지"
        "(출력 형식·물음과 지시 가르기)와 대조한다."
    )
    assert "\n" not in ctx
    # 본문은 매 입력에 싣지 않는다 — 앞머리 블록(session_recall)의 몫이다
    assert "전문용어는 풀어 쓴다" not in ctx
    assert "거주지" not in ctx and "서울에 산다" not in ctx


def test_silent_when_no_always_facts(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _write_profile(home, [_fact("B", "거주지", "서울에 산다", ["개인배경"])])

    result = _run_hook(home)
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_silent_when_no_profile_at_all(tmp_path):
    home = tmp_path / "home"
    home.mkdir()

    result = _run_hook(home)
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_superseded_fact_is_not_counted(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _write_profile(
        home,
        [
            _fact("OLD", "옛 주제", "옛 규칙", ["상시"]),
            _fact("NEW", "새 주제", "새 규칙", ["상시"], supersedes="OLD"),
        ],
    )

    ctx = _ctx(_run_hook(home))
    assert "1가지(새 주제)" in ctx
    assert "옛 주제" not in ctx


def test_nudge_strips_subject_prefix_variants():
    facts = [
        _fact("A", "상시 주의 — 가", "본문", ["상시"]),
        _fact("B", "상시주의 - 나", "본문", ["상시"]),
        _fact("C", "다", "본문", ["상시"]),
    ]
    line = profile_always.render_nudge(facts)
    assert "3가지(가·나·다)" in line


def test_nudge_counts_fact_without_subject_but_lists_only_named():
    facts = [_fact("A", "", "본문", ["상시"]), _fact("B", "주제", "본문", ["상시"])]
    assert "2가지(주제)" in profile_always.render_nudge(facts)


def test_nudge_drops_list_when_too_long():
    """주제가 늘어도 매 입력에 붙는 글이 다시 불어나면 안 된다 — 넘치면 개수만 남긴다."""
    facts = [_fact(str(i), f"아주 긴 주제 이름 {i}번째 항목", "본문", ["상시"]) for i in range(10)]
    line = profile_always.render_nudge(facts)
    assert line == "⚠ 상시 주의: 답을 쓰기 직전에 세션 앞머리의 상시 주의 10가지와 대조한다."
    assert len(line) <= profile_always.NUDGE_MAX_CHARS


def test_nudge_none_for_empty():
    assert profile_always.render_nudge([]) is None
    assert profile_always.render_nudge([_fact("A", "주제", "   ", ["상시"])]) is None


def test_block_renders_body_lines_under_heading():
    facts = [_fact("A", "상시 주의 — 출력", "핵심은 굵게", ["상시"])]
    block = profile_always.render_block(facts)
    assert block == profile_always.BLOCK_HEADING + "\n- **상시 주의 — 출력** — 핵심은 굵게"


def test_block_prefers_body_over_summary():
    fact = {"id": "A", "subject": "주제", "summary": "요약", "reason": "왜", "body": "본문 조항", "tags": ["상시"]}
    block = profile_always.render_block([fact])
    assert "본문 조항" in block and "요약" not in block
    fact["body"] = "생략"
    assert "요약" in profile_always.render_block([fact])


def test_render_caps_total_length():
    """앞머리 블록에도 상한이 있어야 한다 — 길면 정작 안 읽힌다."""
    facts = [_fact(str(i), f"주제{i}", "가" * 500, ["상시"]) for i in range(10)]
    md = profile_always.render_block(facts)
    assert len(md) < profile_always.MAX_TOTAL_CHARS + 500
    assert md.endswith("- (이하 생략 — 전체는 namu_search로 조회)")
    # 알림은 잘린 것과 무관하게 전부를 센다
    assert "10가지" in profile_always.render_nudge(facts)


def test_render_returns_none_for_empty():
    assert profile_always.render_block([]) is None
    assert profile_always.render_block([_fact("A", "주제", "   ", ["상시"])]) is None
