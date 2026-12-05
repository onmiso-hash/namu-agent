"""짧은 브리핑·압축 뒤 브리핑(2026-10-09 사용자 결정) 테스트.

세션을 켤 때는 쪽지와 이어받을 작업만, 압축 직후에는 맨 위 작업의 `다음:` 블록만
싣는다. 최근 활동·관련 교훈·다른 방 목록은 `/namu`로 볼 때만 나온다.
가짜 홈·git 체크 스텁은 test_session_context의 픽스처를 그대로 쓴다.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import config as _cfg
import memo as _memo
import session_context as _sc
from test_session_context import (  # noqa: F401 — autouse 픽스처를 이 파일에도 건다
    _fake_home,
    _make_other_room_task,
    _make_task,
    _setup_mem_db,
    _stub_git_check,
)

_HOOKS = Path(__file__).parent / "hooks"


@pytest.fixture(autouse=True)
def _no_real_memos(monkeypatch):
    """쪽지 경로(cfg.MEMO_YAML_PATH)는 import 때 실제 ~/.namu로 정해진다 — 가짜 홈으로
    바꿔도 진짜 쪽지가 읽히므로 기본은 빈 목록으로 막고, 쪽지 테스트만 따로 채운다."""
    monkeypatch.setattr(_memo, "load_all", lambda paths=None: [])


def _two_tasks(tmp_path):
    tasks_root = _cfg.tasks_dir_for(tmp_path)
    _make_task(tasks_root, "older-task", "hp", "옛 작업 다음 할 일",
               log_lines=["[시작] 2026-06-28 09:00:00 hp · 시작"])
    _make_task(tasks_root, "newer-task", "hp", "새 작업 다음 할 일",
               log_lines=["[시작] 2026-06-29 09:00:00 hp · 시작"])


def test_brief_drops_activity_and_learnings(tmp_path):
    _two_tasks(tmp_path)
    conn = _setup_mem_db([
        ("FAKE0001", "2026-01-01T00:00:00+00:00", "newer-task", "other",
         "success", "이유0", "hp", "human", "[]"),
    ])
    md = _sc.build_brief_markdown(conn, "hp", tmp_path)
    conn.close()

    assert md is not None
    assert "## 🌳 NAMU — 이어받기" in md
    assert "### 🕘 최근 활동" not in md
    assert "### 💡 관련 교훈" not in md
    assert "`/namu`" in md


def test_brief_only_top_task_has_next(tmp_path):
    _two_tasks(tmp_path)
    conn = _setup_mem_db([])
    md = _sc.build_brief_markdown(conn, "hp", tmp_path)
    conn.close()

    assert "### 📂 이 방 열린 작업 2개" in md
    assert "새 작업 다음 할 일" in md
    assert "옛 작업 다음 할 일" not in md
    assert "older-task" in md  # 제목 줄은 남는다


def test_brief_other_rooms_are_one_count_line(tmp_path):
    _two_tasks(tmp_path)
    _make_other_room_task("onnamu-project", "deploy-1", "다른 방 다음",
                          log_lines=["[시작] 2026-07-01 09:00:00 hp · 시작"])
    _make_other_room_task("naite", "read-1", "나이테 다음",
                          log_lines=["[시작] 2026-07-02 09:00:00 hp · 시작"])
    conn = _setup_mem_db([])
    md = _sc.build_brief_markdown(conn, "hp", tmp_path)
    conn.close()

    assert "다른 방에 열린 작업 2개" in md
    # 다른 방 목록은 개수 한 줄뿐이다. 가장 최근인 read-1은 ⏩(바로 전 세션의 인계)
    # 칸에만 나온다(2026-12-05) — 목록 줄로는 나오지 않는다.
    assert "deploy-1" not in md
    assert [l for l in md.splitlines() if "read-1" in l] == [
        "### ⏩ 바로 전 세션의 인계 — **read-1** (naite 방, `07-02 09:00`)"
    ]


def test_brief_memo_has_id_but_no_stamp(tmp_path, monkeypatch):
    monkeypatch.setattr(_memo, "load_all", lambda paths=None: [{
        "id": "01KYKFDRAAAAAAAAAAAAAAAAAA", "timestamp": "2026-07-28T13:23:00",
        "machine": "web", "summary": "조사 자료", "reason": "생략", "body": "생략",
    }])
    conn = _setup_mem_db([])
    md = _sc.build_brief_markdown(conn, "hp", tmp_path)
    conn.close()

    memo_line = next(l for l in md.splitlines() if "조사 자료" in l)
    assert "id `" in memo_line
    assert "2026-07-28" not in memo_line and "web" not in memo_line


def test_brief_welcome_when_nothing(tmp_path):
    conn = _setup_mem_db([])
    md = _sc.build_brief_markdown(conn, "hp", tmp_path)
    conn.close()
    assert md == _sc._WELCOME_MARKDOWN


def test_brief_no_open_task_but_other_room(tmp_path):
    _make_other_room_task("onnamu-project", "deploy-1", "다른 방 다음",
                          log_lines=["[시작] 2026-07-01 09:00:00 hp · 시작"])
    conn = _setup_mem_db([])
    md = _sc.build_brief_markdown(conn, "hp", tmp_path)
    conn.close()
    assert "에는 열린 작업이 없습니다" in md
    assert "다른 방에 열린 작업 1개" in md


# ── 바로 전 세션의 인계(⏩, 2026-12-05 사고) ───────────────────────────────────
# 지휘석에서 "이어서 하자"를 받았는데 이 방 맨 위의 낡은 책갈피 작업을 집었다 — 바로 전
# 세션이 다른 방에 남긴 인계가 "다른 방 N개" 숫자 속에 묻혔기 때문이다.

_HANDOFF_HEAD = "### ⏩ 바로 전 세션의 인계"


def _set_pin(tmp_path, slug, ts):
    import task_resolve
    task_resolve.set_pin(_cfg.tasks_dir_for(tmp_path), "hp", slug, ts)


def _brief(tmp_path, for_human=False):
    conn = _setup_mem_db([])
    md = _sc.build_brief_markdown(conn, "hp", tmp_path, for_human=for_human)
    conn.close()
    return md


def test_handoff_other_room_newer(tmp_path):
    _two_tasks(tmp_path)
    _make_other_room_task(
        "namu-voice-plugin", "voice-token", "토큰 문제부터 본다",
        log_lines=["[시작] 2026-07-01 10:05:00 hp · 시작",
                   "[다음] 2026-07-01 10:06:00 hp · 토큰 문제부터 본다",
                   "  왜: 재시작마다 끊긴다"],
    )
    md = _brief(tmp_path)

    assert (f"{_HANDOFF_HEAD} — **voice-token** (namu-voice-plugin 방, `07-01 10:06`)"
            "\n  - 다음: 토큰 문제부터 본다\n  - 왜: 재시작마다 끊긴다") in md
    # ⏩는 이 방 목록 앞에 선다
    assert md.index(_HANDOFF_HEAD) < md.index("### 📂 이 방 열린 작업")
    assert _sc._BRIEF_HANDOFF_NOTE in md
    assert _sc._BRIEF_RESUME_NOTE not in md
    assert "project 칸에 `namu-voice-plugin`" in md


def test_handoff_beats_stale_pin(tmp_path):
    _two_tasks(tmp_path)
    _set_pin(tmp_path, "older-task", "2026-06-30 08:00:00")
    _make_other_room_task("namu-voice-plugin", "voice-token", "토큰 문제부터",
                          log_lines=["[시작] 2026-07-01 10:05:00 hp · 시작"])
    md = _brief(tmp_path)

    assert "#### 📌 **older-task**" in md  # 맨 위는 여전히 책갈피 작업
    assert f"{_HANDOFF_HEAD} — **voice-token**" in md
    assert _sc._BRIEF_HANDOFF_NOTE in md


def test_no_handoff_when_pin_is_newer(tmp_path):
    _two_tasks(tmp_path)
    _make_other_room_task("namu-voice-plugin", "voice-token", "토큰 문제부터",
                          log_lines=["[시작] 2026-07-01 10:05:00 hp · 시작"])
    _set_pin(tmp_path, "older-task", "2026-07-01 11:00:00")
    md = _brief(tmp_path)

    assert _HANDOFF_HEAD not in md
    assert _sc._BRIEF_RESUME_NOTE in md
    assert _sc._BRIEF_HANDOFF_NOTE not in md


def test_no_handoff_when_top_is_latest_output_unchanged(tmp_path, monkeypatch):
    _two_tasks(tmp_path)
    _make_other_room_task("onnamu-project", "deploy-1", "다른 방 다음",
                          log_lines=["[시작] 2026-06-01 09:00:00 hp · 시작"])
    md = _brief(tmp_path)

    # 인계 판정을 끈 판과 글자 하나 다르지 않아야 한다(회귀 방지)
    monkeypatch.setattr(_sc, "_find_previous_handoff", lambda *a, **k: None)
    assert md == _brief(tmp_path)
    assert _HANDOFF_HEAD not in md
    assert _sc._BRIEF_RESUME_NOTE in md


def test_handoff_when_this_room_has_no_open_task(tmp_path):
    _make_other_room_task("namu-voice-plugin", "voice-token", "토큰 문제부터",
                          log_lines=["[시작] 2026-07-01 10:05:00 hp · 시작"])
    md = _brief(tmp_path)

    assert md != _sc._WELCOME_MARKDOWN
    assert f"{_HANDOFF_HEAD} — **voice-token**" in md
    assert "에는 열린 작업이 없습니다" in md
    assert md.index(_HANDOFF_HEAD) < md.index("에는 열린 작업이 없습니다")
    assert _sc._BRIEF_HANDOFF_NOTE in md
    assert "project 칸에 `namu-voice-plugin`" in md


def test_handoff_for_human_hides_instructions(tmp_path):
    _two_tasks(tmp_path)
    _make_other_room_task("namu-voice-plugin", "voice-token", "토큰 문제부터",
                          log_lines=["[시작] 2026-07-01 10:05:00 hp · 시작"])
    md = _brief(tmp_path, for_human=True)

    assert f"{_HANDOFF_HEAD} — **voice-token**" in md
    assert _sc._BRIEF_HANDOFF_NOTE not in md
    assert _sc._BRIEF_RESUME_NOTE not in md
    assert "project 칸에" not in md
    assert _sc._RESUME_READ_FIRST_NOTE not in md


def test_handoff_for_human_no_open_task_hides_instructions(tmp_path):
    _make_other_room_task("namu-voice-plugin", "voice-token", "토큰 문제부터",
                          log_lines=["[시작] 2026-07-01 10:05:00 hp · 시작"])
    md = _brief(tmp_path, for_human=True)

    assert f"{_HANDOFF_HEAD} — **voice-token**" in md
    assert _sc._BRIEF_HANDOFF_NOTE not in md


def test_compact_only_top_task_block(tmp_path):
    _two_tasks(tmp_path)
    _make_other_room_task("onnamu-project", "deploy-1", "다른 방 다음",
                          log_lines=["[시작] 2026-07-01 09:00:00 hp · 시작"])
    md = _sc.build_compact_markdown(tmp_path)

    assert md.startswith("## 🌳 NAMU — 압축 뒤 이어받기")
    assert "newer-task" in md and "새 작업 다음 할 일" in md
    assert "older-task" not in md
    assert "deploy-1" not in md and "다른 방" not in md.replace("다른 방 목록", "")


def test_compact_none_without_open_task(tmp_path):
    assert _sc.build_compact_markdown(tmp_path) is None


def _run_recall_hook(fake_home: Path, stdin_data: dict) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop("NAMU_HOME", None)
    env.update({"HOME": str(fake_home), "NAMU_MACHINE": "hp", "PYTHONIOENCODING": "utf-8"})
    return subprocess.run(
        [sys.executable, str(_HOOKS / "session_recall.py")],
        input=json.dumps(stdin_data), capture_output=True, encoding="utf-8",
        env=env, timeout=15,
    )


def test_recall_hook_compact_source(tmp_path):
    fake_home = tmp_path / "fake_home"
    (fake_home / ".namu" / "memory").mkdir(parents=True)
    project_dir = tmp_path / "project"
    _make_task(fake_home / ".namu" / "tasks" / "project", "hook-task", "hp", "훅 다음 할 일")

    result = _run_recall_hook(fake_home, {"cwd": str(project_dir), "source": "compact"})
    assert result.returncode == 0
    data = json.loads(result.stdout)
    ctx = data["hookSpecificOutput"]["additionalContext"]
    assert "압축 뒤 이어받기" in ctx and "훅 다음 할 일" in ctx
    # 압축 경로는 색인(db)을 만들지 않는다
    assert not (fake_home / ".namu" / "db" / "namu.db").exists()


def test_recall_hook_compact_without_task_prints_nothing(tmp_path):
    fake_home = tmp_path / "fake_home"
    (fake_home / ".namu" / "memory").mkdir(parents=True)
    result = _run_recall_hook(fake_home, {"cwd": str(tmp_path / "empty"), "source": "compact"})
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_recall_hook_startup_is_brief(tmp_path):
    fake_home = tmp_path / "fake_home"
    (fake_home / ".namu" / "memory").mkdir(parents=True)
    (fake_home / ".namu" / "memory" / "learnings.yaml").write_text("", encoding="utf-8")
    project_dir = tmp_path / "project"
    _make_task(fake_home / ".namu" / "tasks" / "project", "hook-task", "hp", "훅 다음 할 일")

    result = _run_recall_hook(fake_home, {"cwd": str(project_dir), "source": "startup"})
    data = json.loads(result.stdout)
    assert "## 🌳 NAMU — 이어받기" in data["systemMessage"]


def test_hooks_json_checks_run_only_outside_compact():
    hooks = json.loads((_HOOKS / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    groups = hooks["SessionStart"]
    recall = [g for g in groups if any("session_recall.py" in h["command"] for h in g["hooks"])]
    assert len(recall) == 1 and "matcher" not in recall[0]
    checks = [g for g in groups if g is not recall[0]]
    commands = " ".join(h["command"] for g in checks for h in g["hooks"])
    for name in ("repo_sync_check.py", "version_drift_check.py", "weekly_review_check.py"):
        assert name in commands
    # Grok은 새 세션을 "new", 이어 열기를 "load"로 보낸다(2026-10-09 실측) — 빠뜨리면
    # Grok에서는 검사가 시작할 때도 안 돈다. "compact"만은 들어가면 안 된다.
    for g in checks:
        names = set(g.get("matcher", "").split("|"))
        assert names == {"startup", "resume", "clear", "new", "load"}


# ── 상시 주의 본문 블록(2026-11-29) ─────────────────────────────────────────
# 매 입력에는 prompt_reminder가 한 줄만 붙이므로, 본문 전체는 세션을 켤 때와 압축 직후에
# session_recall이 한 번 싣는다. 사용자 화면(systemMessage)에는 싣지 않는다.

def _write_always_profile(fake_home: Path, n: int = 1, body: str = "핵심은 굵게 쓴다") -> None:
    import yaml

    path = fake_home / ".namu" / "memory" / "profile.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    docs = [
        {"id": f"A{i}", "subject": f"상시 주의 — 규칙{i}", "summary": f"요약{i}",
         "reason": "생략", "body": body, "tags": ["상시"],
         "timestamp": "2026-11-29T00:00:00+09:00"}
        for i in range(n)
    ] + [
        {"id": "B", "subject": "거주지", "summary": "서울에 산다", "reason": "생략",
         "body": "생략", "tags": ["개인배경"], "timestamp": "2026-11-29T00:00:00+09:00"}
    ]
    path.write_text(
        "".join("---\n" + yaml.safe_dump(d, allow_unicode=True) for d in docs),
        encoding="utf-8",
    )


_ALWAYS_HEADING = "## ⚠ 상시 주의 (세션 앞머리 한 번 — 매 입력에는 한 줄 알림만 붙는다)"


def test_recall_hook_startup_includes_always_block(tmp_path):
    fake_home = tmp_path / "fake_home"
    (fake_home / ".namu" / "memory").mkdir(parents=True)
    (fake_home / ".namu" / "memory" / "learnings.yaml").write_text("", encoding="utf-8")
    _write_always_profile(fake_home)
    project_dir = tmp_path / "project"
    _make_task(fake_home / ".namu" / "tasks" / "project", "hook-task", "hp", "훅 다음 할 일")

    result = _run_recall_hook(fake_home, {"cwd": str(project_dir), "source": "startup"})
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    ctx = data["hookSpecificOutput"]["additionalContext"]
    assert "## 🌳 NAMU — 이어받기" in ctx
    assert _ALWAYS_HEADING + "\n- **상시 주의 — 규칙0** — 핵심은 굵게 쓴다" in ctx
    assert "서울에 산다" not in ctx
    # 화면용에는 싣지 않는다 — AI에게 하는 지시다
    assert "상시 주의" not in data["systemMessage"]


def test_recall_hook_compact_includes_always_block(tmp_path):
    fake_home = tmp_path / "fake_home"
    (fake_home / ".namu" / "memory").mkdir(parents=True)
    _write_always_profile(fake_home)
    project_dir = tmp_path / "project"
    _make_task(fake_home / ".namu" / "tasks" / "project", "hook-task", "hp", "훅 다음 할 일")

    result = _run_recall_hook(fake_home, {"cwd": str(project_dir), "source": "compact"})
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    ctx = data["hookSpecificOutput"]["additionalContext"]
    assert ctx.startswith("## 🌳 NAMU — 압축 뒤 이어받기")
    assert _ALWAYS_HEADING in ctx and "핵심은 굵게 쓴다" in ctx
    assert "상시 주의" not in data["systemMessage"]
    assert not (fake_home / ".namu" / "db" / "namu.db").exists()


def test_recall_hook_compact_without_task_still_sends_always_block(tmp_path):
    """이어받을 작업이 없어도 압축은 앞선 대화를 요약해 버리므로 상시 주의는 다시 싣는다."""
    fake_home = tmp_path / "fake_home"
    (fake_home / ".namu" / "memory").mkdir(parents=True)
    _write_always_profile(fake_home)

    result = _run_recall_hook(fake_home, {"cwd": str(tmp_path / "empty"), "source": "compact"})
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["hookSpecificOutput"]["additionalContext"].startswith(_ALWAYS_HEADING)
    assert "systemMessage" not in data


def test_recall_hook_always_block_is_capped(tmp_path):
    fake_home = tmp_path / "fake_home"
    (fake_home / ".namu" / "memory").mkdir(parents=True)
    _write_always_profile(fake_home, n=10, body="가" * 500)

    result = _run_recall_hook(fake_home, {"cwd": str(tmp_path / "empty"), "source": "compact"})
    ctx = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert ctx.endswith("- (이하 생략 — 전체는 namu_search로 조회)")
    assert len(ctx) < 2000 + 500
