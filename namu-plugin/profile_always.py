"""상시 주의 — `상시` 태그(`cfg.PROFILE_ALWAYS_TAG`)가 붙은 개인 사실을 고르고 글로 만든다.

두 훅이 함께 쓴다(2026-11-29 나눔):
  - `hooks/session_recall.py`(SessionStart) — 본문 전체 블록(`build_block`)을 세션을 켤 때와
    대화를 압축한 직후에 한 번 싣는다.
  - `hooks/prompt_reminder.py`(UserPromptSubmit) — 매 입력에는 한 줄 알림(`build_nudge`)만 붙인다.

고르기와 본문·요약 선택을 여기 한 곳에 두는 이유: 두 훅이 따로 고르면 한쪽만 고쳐졌을 때
"한 줄 알림은 4가지라는데 앞머리 블록에는 3가지"처럼 서로 어긋난다. 왜 이렇게 나눴는지는
`hooks/prompt_reminder.py` 머리글에 적었다.

어떤 함수도 예외를 밖으로 내지 않는 것은 부르는 훅의 몫이다(두 훅 모두 exit 0을 지킨다).
"""
import re

# 앞머리 블록의 상한. 넘으면 뒤를 자르고 "(이하 생략 …)" 한 줄을 붙인다 — 길어지면
# 정작 읽히지 않는다.
MAX_TOTAL_CHARS = 2000

BLOCK_HEADING = "## ⚠ 상시 주의 (세션 앞머리 한 번 — 매 입력에는 한 줄 알림만 붙는다)"

# 한 줄 알림이 이 길이를 넘으면 주제 목록을 빼고 개수만 남긴다 — 주제가 늘어도
# 매 입력에 붙는 글이 다시 불어나지 않게 하려는 것이다.
NUDGE_MAX_CHARS = 160

# 주제 앞의 "상시 주의 — "는 한 줄 알림에서 뺀다. 알림 글이 이미 "상시 주의"로 시작한다.
_SUBJECT_PREFIX = re.compile(r"^\s*상시\s*주의\s*[—–-]\s*")


def always_facts() -> list[dict]:
    """정정되지 않은(profile.active) 사실 가운데 `상시` 태그가 붙은 것만, 원래 순서대로."""
    import config as cfg
    import profile

    always_tag = getattr(cfg, "PROFILE_ALWAYS_TAG", "상시")
    return [f for f in profile.active() if always_tag in (f.get("tags") or [])]


def fact_text(fact: dict) -> str:
    """이 사실을 앞머리 블록에 실을 한 덩어리로 만든다.

    **여기서는 요약이 아니라 본문(body)을 우선한다.** 다른 화면과 반대인데 이유가
    분명하다: 이 블록의 목적은 "규칙을 몰라서가 아니라 답을 쓰기 직전에 대조하지 않아
    어긴다"는 사고를 막는 것이라(namu-62 ②), 지켜야 할 조항 자체가 화면에 있어야
    쓸모가 있다. 요약만 띄우면 "규칙이 있다"는 사실만 알리고 규칙은 안 알리는 셈이다.

    3층 도입 전 항목(`statement` 한 칸)도 그대로 읽힌다. 폴백은 profile.layers
    한 곳에 두는 게 원칙이지만, import에 실패해도 죽지 않고 옛 이름으로 읽는다 —
    상시 주의가 조용히 꺼지는 것이 이 장치에서 가장 나쁜 실패다.
    """
    try:
        import config as _cfg
        import profile as _profile

        summary, _reason, body = _profile.layers(fact)
        omitted = _cfg.is_omitted(body)
    except Exception:
        summary = fact.get("summary") or fact.get("statement") or ""
        body = fact.get("body") or ""
        omitted = str(body).strip() == "생략"

    text = body if (body and not omitted) else summary
    return " ".join(str(text).split())


def _shown(facts: list[dict]) -> list[tuple[str, str]]:
    """(주제, 글) 목록 — 글이 비어 실을 것이 없는 사실은 뺀다. 블록과 알림이 같은 목록을 센다."""
    shown = []
    for fact in facts:
        text = fact_text(fact)
        if text:
            shown.append((str(fact.get("subject") or "").strip(), text))
    return shown


def render_block(facts: list[dict]) -> str | None:
    """앞머리 블록 — 제목 한 줄 + `- **주제** — 본문` 줄들. 실을 것이 없으면 None."""
    lines = []
    used = 0
    for subject, text in _shown(facts):
        line = f"- **{subject}** — {text}" if subject else f"- {text}"
        if used + len(line) > MAX_TOTAL_CHARS:
            lines.append("- (이하 생략 — 전체는 namu_search로 조회)")
            break
        lines.append(line)
        used += len(line)
    if not lines:
        return None
    return BLOCK_HEADING + "\n" + "\n".join(lines)


def render_nudge(facts: list[dict]) -> str | None:
    """매 입력에 붙일 한 줄 — 주제에서 만들어 사실이 바뀌면 저절로 따라 바뀐다. 없으면 None."""
    shown = _shown(facts)
    if not shown:
        return None
    names = [_SUBJECT_PREFIX.sub("", s).strip() for s, _ in shown]
    names = [n for n in names if n]
    head = f"⚠ 상시 주의: 답을 쓰기 직전에 세션 앞머리의 상시 주의 {len(shown)}가지"
    tail = "와 대조한다."
    if names:
        line = f"{head}({'·'.join(names)}){tail}"
        if len(line) <= NUDGE_MAX_CHARS:
            return line
    return head + tail


def build_block() -> str | None:
    return render_block(always_facts())


def build_nudge() -> str | None:
    return render_nudge(always_facts())
