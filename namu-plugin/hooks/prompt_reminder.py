#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["PyYAML>=6.0", "python-ulid>=3.0.0", "python-dotenv>=1.0.0", "tzdata>=2024.1", "typing-extensions>=4.0"]
# ///
"""UserPromptSubmit 훅 — 사용자 입력마다 상시 주의 **한 줄 알림**을 붙인다(namu-62 ②).

## 왜 매 입력에 무언가를 붙이나 (namu-62 ②, 2026-07-26 사고)

규칙이 기억에 **있는데도** 어겨진 사고가 실제로 있었다. 원인은 "몰라서"가 아니라
**답을 쓰기 직전에 대조하지 않아서**다. 세션 앞머리에 한 번 스친 규칙은 긴 세션 뒤
답을 쓰는 시점에는 화면 밖에 있다. 그래서 규칙이 필요한 바로 그 시점(=사용자가 말을
걸어 답을 쓰기 직전)에 대조하라고 알린다.

## 왜 본문 전체가 아니라 한 줄인가 (2026-11-29 나눔)

처음에는 `상시` 사실의 본문 전체(약 800자)를 매 입력에 붙였다. 2026-11-29 토큰 점검에서
이 글이 **사용자가 말할 때마다 한 벌씩 대화에 쌓인다**는 것이 드러났다 — 한 세션에
40벌이 넘게 들어가 있었다. 그래서 둘로 나눴다.
  - 본문 전체는 `session_recall.py`(SessionStart)가 세션을 켤 때 **한 번** 싣는다.
    대화를 압축한 직후(`source == "compact"`)에도 다시 싣는다 — 압축이 앞선 대화를
    요약해 버리므로, 거기서 다시 실어야 본문이 얼마나 멀리 밀려날 수 있는지가 압축 한
    번 사이로 묶인다.
  - 이 훅은 매 입력에 주제만 담은 한 줄을 붙인다. 원래 목적(답을 쓰기 직전의 대조)은
    "지금 대조하라"는 이 한 줄로 지켜지고, 대조할 조항은 앞머리 블록에 있다.

한 줄은 사실의 주제(`subject`)에서 만들어 사실을 고치면 저절로 따라 바뀐다. 고르기와
글 만들기는 `profile_always.py` 한 곳에 있다 — 두 훅이 따로 고르면 "알림은 4가지라는데
앞머리에는 3가지"처럼 어긋난다.

무엇을 고르나: `profile.yaml`에서 `상시` 태그가 붙은 사실만. 그릇을 새로 만들지
않는 이유는 이런 규칙이 이미 profile(사실·선호)의 내용이기 때문이고, 태그로 고르는
이유는 profile 전체를 올리면 무거워서 아무도 안 읽기 때문이다. 등록은
`namu_record(bowl='profile', tags=['상시'], ...)` 한 번이면 된다. 상시 사실이 없으면
아무것도 붙이지 않는다.

어떤 에러가 나도 exit 0 (훅이 입력을 막으면 안 된다).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        # stdin은 읽어서 버린다 — 안 읽으면 쓰는 쪽이 파이프에서 막힐 수 있다.
        try:
            sys.stdin.read()
        except Exception:
            pass

        import profile_always

        line = profile_always.build_nudge()
        if not line:
            sys.exit(0)

        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "UserPromptSubmit",
                        "additionalContext": line,
                    }
                },
                ensure_ascii=False,
            )
        )
    except Exception:
        sys.exit(0)


if __name__ == "__main__":
    main()
