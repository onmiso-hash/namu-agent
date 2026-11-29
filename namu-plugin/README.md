# NAMU Plugin

NAMU 메모리 서버 + 오케스트레이션 스킬 + 세션 훅을 Claude Code / agy / Grok 플러그인으로 패키징한 것.

> **설치하려는 분은 이 문서가 아닙니다** → [설치하기](https://onmiso-hash.github.io/namu-agent/docs/install_guide.html).
> 이 문서는 이 폴더의 코드를 고치는 사람을 위한 구성 설명이다.

## 구성물

| 파일 | 역할 |
|------|------|
| `mcp_server.py` | MCPServer(구 FastMCP) 메모리 서버. MCP 도구 23종 노출, stdio 전송 — 기억 9종(`namu_recall`/`namu_search`/`namu_record`/`namu_memo_remove`/`namu_task_pin`/`namu_task_unpin`/`namu_task_move`/`namu_sync_setup`/`namu_record_session`) + 첨부 7종(`namu_upload_file`/`namu_list_files`/`namu_download_file`/`namu_delete_file`/`namu_create_upload_ticket`/`namu_create_download_ticket`/`namu_check_ticket`) + 캐릭터 7종(`namu_character_list`/`namu_character_schema`/`namu_character_save`/`namu_character_load`/`namu_character_diary`/`namu_character_core`/`namu_character_forget`) |
| `http_server.py` | 셀프호스팅용 HTTP 서버. 같은 코어를 원격에 노출하되 19종으로 제한한다(`HTTP_EXPOSED_TOOLS` — 기억 3종 + `namu_task_move` + `namu_record_session` + 첨부 7종 + 캐릭터 7종). 빠지는 넷은 플러그인 전용이다: `namu_sync_setup`(서버의 저장소 배선을 바꿔 remote 탈취로 이어짐)과 쪽지 떼기·책갈피 2종 |
| `db.py` | `~/.namu/memory/learnings.yaml` ↔ SQLite 코어 + **다섯 그릇 색인**(`ensure_indexes`·`_bowl_signature`·`_bowl_rows`·`search_bowl`). 읽기(recall/search)는 conn 인자를 받고, 쓰기(record/init_db/rebuild)는 함수 내부에서 conn을 열고 닫는다. 낱말 규칙(`query_tokens`·`matches_all_tokens`)은 **공개 함수로 내준다** — 색인을 못 타는 경로가 규칙을 베껴 가면 두 서버가 갈라지기 때문(`docs/search_index_unify.md` 10.6) |
| `config.py` | 경로·`NAMU_MACHINE`·그릇 레지스트리(`BOWLS`)·기록 칸 정의(`FIELDS`) 일원화. 데이터 루트는 고정 상수 `NAMU_DATA_ROOT`(`~/.namu`, namu-35로 환경변수 분기 폐지). 기록 시각은 반드시 `cfg.now()` |
| `memo.py` | 쪽지 그릇(namu-56). 유일한 mutable 저장소. **자기 표를 갖고 색인된다** — namu-56이 금지한 것은 "교훈 색인에 섞이는 것"이지 색인을 갖는 것이 아니었다 |
| `profile.py` | 개인 사실 그릇. `상시` 태그가 붙은 항목은 세션 앞머리(시작·압축 직후)에 본문 전체가, 매 입력에는 주제 한 줄 알림이 실린다 |
| `profile_always.py` | `상시` 사실 고르기와 글 만들기 — 앞머리 본문 블록(`build_block`)과 매 입력 한 줄 알림(`build_nudge`). 두 훅이 함께 쓴다 |
| `attachments.py` | 첨부 기록 그릇(`attachments.yaml`). 파일 **이력만** 담고 몸통은 없다. append-only라 "지금 살아 있는 파일 목록"은 `status`(올림/새 판/지움)를 훑어 계산한다(`current_files`). `bytes` 칸이 필수인 이유가 이 그릇의 급소다 |
| `character.py` | 나무 캐릭터 코어 — 카드 모양·검사(`schema`·`normalize_card`), 저장·목록·불러오기, 일기·핵심 기억, 잊기. 기록은 `character` 그릇(`web_exposed=False, cached=False`)의 `memory/character/<id>/{card,diary,core,pending,archive}/<ULID>.yaml`에 항목 하나당 파일 하나로 쌓이며, recall·search·record에는 나오지 않는다 |
| `attach_local.py` · `attach_text.py` | 첨부 파일을 회원 저장소 `attach_file/`에 넣고 빼는 git 조작(`--sparse` 계열) / 글자 원문을 파일로 만드는 경로 |
| `tickets.py` · `ticket_web.py` | 일회용 올리기·받기 주소. 파일 몸통이 AI의 출력을 안 거치게 하는 길이며, 티켓 주소는 **인증 미들웨어 바깥**에 선다(추측 불가능한 티켓 번호 자체가 그 자리의 인증) |
| `memory_sync.py` | `~/.namu`의 선택적 git 자동 동기화(record 직후 auto push, 세션 시작 시 auto pull). `namu_sync_setup`으로 명시 활성화해야 동작. `.gitattributes` union 라인은 `config.BOWLS`에서 파생된다 |
| `task_resolve.py` | stdlib-only 활성 task 탐색(`log.md` 타임스탬프 기준 단일 출처). statusLine과 `session_context.py`가 공용으로 import |
| `record_input.py` | `namu_record`의 입력 정규화·검증과 도구 설명문 생성(`tool_description()`) |
| `session_context.py` | 세션 브리핑 마크다운 빌더. 훅은 짧은 판(`build_brief_markdown` — 쪽지 + 이어받을 작업)과 압축 뒤 판(`build_compact_markdown`)을 쓰고, 긴 판(`build_context_markdown`)은 기존 시험이 지킨다 |
| `hooks/session_recall.py` | Claude Code SessionStart 훅 — 세션 브리핑 주입. 시작과 압축 직후 모두 끝에 상시 주의 본문 블록을 덧붙인다. Grok도 이 훅을 돌리지만 표준출력을 모델에 넣지 않아 브리핑이 뜨지 않는다 |
| `hooks/closing_guard.py` | Stop 훅 — "마무리해"인데 이번 세션에 `[다음]` 줄이 없으면 한 번 막는다(namu-62) |
| `hooks/prompt_reminder.py` | UserPromptSubmit 훅 — `상시` 사실의 주제로 만든 한 줄 알림을 매 입력에 붙인다(본문은 앞머리 블록에 있다) |
| `hooks/session_inject.py` | agy PreInvocation 훅 — 같은 내용을 agy 방식(ephemeralMessage)으로 주입 |
| `hooks/hook_input.py` | 훅 stdin 칸 이름 맞추기 — 클로드의 snake_case와 그록의 camelCase를 한 함수로 읽고, 그록 세션 폴더에서 마지막 발화·세션 시작 시각을 읽는다 |
| `hooks/hooks.json` · `hooks.json`(루트) | 훅 등록 봉투 (Claude Code·Grok용 / agy용) |
| `skills/` | `namu-task`(오케스트레이션) · `namu-update`(원클릭 업데이트) · `statusline-setup`(하단 한 줄 연결) · `namu`(세션 브리핑을 `/namu`로 부른다 — Grok에서 자동 브리핑이 뜨지 않아 만들었다) |
| `.mcp.json` · `mcp_config.json` | MCP 서버 등록 봉투 (Claude Code·Grok 절대경로 / agy 워크스페이스 상대경로) |
| `plugin.json` · `.claude-plugin/marketplace.json` | 플러그인 메타데이터 · 마켓플레이스 매니페스트 |
| `test_*.py` | pytest 단위 테스트 |

**훅 3종은 기록하지 않는다** — 알리고 막을 뿐이며, 판단과 `namu_record` 호출은 AI 몫이다.

## 필요 조건

- [uv](https://docs.astral.sh/uv/) — PEP 723 inline 메타데이터로 `mcp_server.py`가 의존성을 자급자족한다
- 데이터 루트는 고정 상수(`~/.namu`, `config.NAMU_DATA_ROOT`)다 — 지정할 환경변수가 없다
- `NAMU_MACHINE` — 현재 PC 식별자(미설정 시 호스트명, 그마저 없으면 `unknown`). 여러 PC를 쓴다면 명시 설정을 권장

## 개발용 설치

이 폴더 자체를 수정·검증할 때 쓰는 절차다. 로컬 경로를 마켓플레이스로 등록한다.

```
claude plugin marketplace add /path/to/namu-agent/namu-plugin
claude plugin install namu@namu-marketplace
```

agy는 `agy plugin install ./namu-plugin`. 설치 로그의
`agents: skipped (not found)`는 정상이다 — 워커 정의는 플러그인 봉투가 아니라
워크스페이스(`.claude/agents/`·`.agents/agents/`)에 두기로 했기 때문이다.

Grok은 같은 폴더를 읽는다(`.claude-plugin/marketplace.json`을 마켓플레이스 색인으로 인정한다).

```
grok plugin marketplace add /path/to/namu-agent
grok plugin install namu --trust
```

개발 폴더만 바로 붙일 때는 `grok plugin install /path/to/namu-agent/namu-plugin --trust`.

**설치본은 복사본이다.** GitHub 원격으로 설치한 상태라면 이 폴더를 고쳐도 반영되지
않는다 — Claude Code에서 로컬 경로로 등록했을 때만 즉시 반영된다.

**Grok은 로컬 경로로 설치해도 즉시 반영되지 않는다.** 등록부의 `kind`가 `Local`이어도
몸통은 `~/.grok/installed-plugins/<이름>-<해시>/`로 복사되며, 원본과 아이노드가 다르다.
고친 뒤에는 `grok plugin update namu`를 돌려야 설치본이 따라온다(2026-09-24 실측:
원본 0.1.90 · 설치본 0.1.89).

MCP 서버 수동 실행(디버그용):

```bash
uv run --script mcp_server.py
```

## 함께 볼 것

- [기억 설계도](https://onmiso-hash.github.io/namu-agent/docs/memory_architecture.html) — 다섯 그릇·3층 기록·원격 두 경로
- [`docs/memory_schema_v2.md`](../docs/memory_schema_v2.md) — 현행 기록 구조 설명서. **기록 관련 작업 전 반드시 읽을 것**
- [`docs/attach_files.md`](../docs/attach_files.md) — 첨부 기능 완료 보고서. **첨부 관련 작업 전 반드시 읽을 것**(특히 4절 "크기를 저장소에 물으면 격리가 뚫린다")
- [`docs/character_design.md`](../docs/character_design.md) — 나무 캐릭터 설계서. 0절이 확정 사항과 1~3단계 구현 기록이다. **캐릭터 관련 작업 전 반드시 읽을 것**
- [`docs/search_index_unify.md`](../docs/search_index_unify.md) — 다섯 그릇 색인 통일. **검색 관련 작업 전 반드시 읽을 것**
- [루트 README](../README.ko.md) — 폴더 구조·개발용 셋업·버전 bump 규율
