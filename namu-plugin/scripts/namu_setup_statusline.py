#!/usr/bin/env python3
"""namu_setup_statusline — statusLine 원클릭 셋업(#36, agy 다중 호스트 확장 #39).

⚠️ 이 파일은 오직 `namu-plugin/scripts/`에만 존재한다(동봉 사본 관례와 달리 repo 루트
`scripts/`에는 짝이 없다) — `/namu:statusline-setup` 스킬이 설치형·개발형 양쪽에서
플러그인 동봉 경로(`${CLAUDE_PLUGIN_ROOT}/scripts/` 또는 이 repo의
`namu-plugin/scripts/`)를 그대로 가리켜 호출하기 때문에 별도 사본이 필요 없다.

동작 개요(호스트 공통 정책 + 호스트별 어댑터):
1. 각 호스트의 등록부에서 NAMU 플러그인 설치 경로를 찾는다.
   - claude: `~/.claude/plugins/installed_plugins.json`(v2 스키마)에서
     `<이름>@<마켓플레이스>` 키 중 이름이 `namu`인 항목을 찾아 installPath를 얻는다
     (여러 개면 scope=="user" 우선).
   - agy: `~/.gemini/config/import_manifest.json`의 `imports`에 name=="namu" 항목이
     있으면 고정 관례 경로 `~/.gemini/config/plugins/namu/`를 installPath로 쓴다
     (installPath 필드 자체는 없음).
2. installPath 아래 `scripts/namu_statusline.py`가 실물로 존재하는지 확인한다(호스트 공통).
3. OS별 커맨드를 조립한다 — Windows는 `python -X utf8 <경로>`, 그 외는 `python3 <경로>`.
   경로 구분자는 Windows에서도 슬래시(`/`)로 정규화한다(호스트 공통).
4. 호스트별 settings 파일을 읽어(없으면 `{}`) `statusLine` 키만 병합한다.
   파일은 있는데 JSON으로 못 읽으면 **아무것도 쓰지 않고** 그 호스트를 실패로 알린다
   (덮어쓰면 그 안의 훅·권한이 통째로 사라진다 — `load_settings` 참고).
   - claude: `~/.claude/settings.json`, 스키마 `{"type":"command","command":..,"padding":0}`
   - agy: `~/.gemini/antigravity-cli/settings.json`, 스키마
     `{"type":"","command":..,"enabled":true}`
   - 기존 statusLine이 없으면 신규 설정.
   - 기존 statusLine이 NAMU 것(`namu_statusline.py` 포함)이면 자동 갱신(이미 동일하면
     변경 없음으로 조용히 종료). 갱신은 줄 안의 "파이썬 + namu_statusline.py 경로"
     부분만 바꾸고 그 앞뒤는 남긴다(`merge_command` 참고).
   - 기존 statusLine이 타 설정이면 기본 거부(exit≠0) — `--force`가 있어야 교체한다.
5. 실제로 쓰기가 일어나는 경우에만, 쓰기 전 settings 파일을 타임스탬프 백업한다
   (해당 settings 파일 옆에 `<파일명>.bak.<timestamp>`로 생성).

main()은 설치가 감지된 호스트를 전부 자동으로 셋업한다(claude만 설치돼 있으면 claude만,
agy까지 설치돼 있으면 둘 다). 어느 호스트도 설치돼 있지 않으면 오류로 종료한다.

모든 경로는 `Path.home()` 기준으로 계산한다(테스트에서 HOME/USERPROFILE로 격리 가능해야
하므로 하드코딩 금지 — namu_statusline.py의 홈 격리 관례와 동일).
"""
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, NamedTuple, Optional

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PLUGIN_SHORT_NAME = "namu"
STATUSLINE_MARKER = "namu_statusline.py"


# ---------------------------------------------------------------------------
# 호스트 어댑터 — claude
# ---------------------------------------------------------------------------

def _claude_installed_plugins_path() -> Path:
    return Path.home() / ".claude" / "plugins" / "installed_plugins.json"


def _claude_settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def _claude_resolve_install_path() -> Optional[str]:
    """installed_plugins.json(v2 스키마)에서 namu 플러그인의 installPath를 찾는다.

    키 형식은 `<이름>@<마켓플레이스>` — 이름이 `namu`인 첫 키를 찾는다(마켓플레이스명은
    사용자마다 다를 수 있음). 값은 항목 리스트이며 여러 개면 scope=="user" 우선, 없으면
    첫 항목을 쓴다. 파일이 없거나 namu 항목이 없으면 None.
    """
    path = _claude_installed_plugins_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

    plugins = data.get("plugins") or {}
    entries = None
    for key, value in plugins.items():
        name = key.split("@", 1)[0]
        if name == PLUGIN_SHORT_NAME:
            entries = value
            break

    if not entries:
        return None

    chosen = None
    for entry in entries:
        if entry.get("scope") == "user":
            chosen = entry
            break
    if chosen is None:
        chosen = entries[0]

    return chosen.get("installPath")


def _claude_build_statusline(command: str) -> dict:
    return {"type": "command", "command": command, "padding": 0}


# ---------------------------------------------------------------------------
# 호스트 어댑터 — agy(Antigravity CLI)
# ---------------------------------------------------------------------------

def _agy_import_manifest_path() -> Path:
    return Path.home() / ".gemini" / "config" / "import_manifest.json"


def _agy_settings_path() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli" / "settings.json"


def _agy_resolve_install_path() -> Optional[str]:
    """import_manifest.json의 imports에서 name=="namu" 항목 존재 여부만 확인한다.

    agy는 installPath 필드가 없으므로, imports에 namu가 있으면 고정 관례 경로
    `~/.gemini/config/plugins/namu/`(버전 하위폴더 없음)를 그대로 installPath로 쓴다.
    파일이 없거나 파싱 실패, namu 항목이 없으면 None.
    """
    path = _agy_import_manifest_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

    imports = data.get("imports")
    if not isinstance(imports, list):
        return None

    found = any(
        isinstance(entry, dict) and entry.get("name") == PLUGIN_SHORT_NAME
        for entry in imports
    )
    if not found:
        return None

    return str(Path.home() / ".gemini" / "config" / "plugins" / "namu")


def _agy_build_statusline(command: str) -> dict:
    return {"type": "", "command": command, "enabled": True}


# ---------------------------------------------------------------------------
# 호스트 어댑터 — grok
# ---------------------------------------------------------------------------

GROK_RESTART_NAME = "Grok CLI"


def _grok_data_root() -> Path:
    """그록 데이터 뿌리. GROK_HOME이 있으면 그 경로(테스트·격리), 없으면 ~/.grok."""
    override = os.environ.get("GROK_HOME")
    if override:
        return Path(override)
    return Path.home() / ".grok"


def _grok_registry_path() -> Path:
    return _grok_data_root() / "installed-plugins" / "registry.json"


def _grok_settings_path() -> Path:
    return _grok_data_root() / "config.toml"


def _grok_resolve_install_path() -> Optional[str]:
    """installed-plugins/registry.json에서 name이 namu인 설치 경로를 찾는다.

    스키마(실측, grok 1.0.41): {"version":1,"repos":{"<key>":{"path":...,"plugins":{"namu":{...}}}}}
    여러 개면 scripts/namu_statusline.py가 있는 경로를 우선한다.
    """
    path = _grok_registry_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    repos = data.get("repos")
    if not isinstance(repos, dict):
        return None
    found: list[str] = []
    for repo in repos.values():
        if not isinstance(repo, dict):
            continue
        plugins = repo.get("plugins")
        if not isinstance(plugins, dict) or PLUGIN_SHORT_NAME not in plugins:
            continue
        install = repo.get("path")
        if isinstance(install, str) and install:
            found.append(install)
    for install in found:
        if (Path(install) / "scripts" / STATUSLINE_MARKER).exists():
            return install
    return found[0] if found else None


def _grok_upsert_statusline(text: str, command: str, force: bool) -> tuple[str, str, str | None]:
    """config.toml의 [ui.status_line]만 갈아 끼운다.

    반환: (새 본문, 상태, 기존 command). 상태는 fresh|updated|noop|reject|badpath.
    다른 표는 그대로 둔다. 새 command에 큰따옴표가 있으면 badpath다(경로 규약상 없다) —
    reject와 섞으면 안내문이 기존 설정 자리에 새 설정을 보여주게 된다.
    """
    if '"' in command:
        return text, "badpath", None

    header = "[ui.status_line]"
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == header), None)
    block = [header, 'type = "command"', f'command = "{command}"', ""]

    if start is None:
        body = text
        if body and not body.endswith("\n"):
            body += "\n"
        if body and not body.endswith("\n\n"):
            body += "\n"
        return body + "\n".join(block), "fresh", None

    end = len(lines)
    for index in range(start + 1, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            end = index
            break

    existing_cmd = None
    kept: list[str] = []
    for line in lines[start + 1:end]:
        match = re.match(r'\s*command\s*=\s*"(.*)"\s*$', line)
        if match:
            existing_cmd = match.group(1)
            continue
        if re.match(r"\s*type\s*=", line):
            continue
        if line.strip() == "" and not kept:
            continue
        kept.append(line)

    command = merge_command(existing_cmd, command)
    if existing_cmd == command:
        normalized = text if text.endswith("\n") else text + "\n"
        return normalized, "noop", existing_cmd
    if existing_cmd and STATUSLINE_MARKER not in existing_cmd and not force:
        return text, "reject", existing_cmd

    new_section = [header, 'type = "command"', f'command = "{command}"']
    new_section.extend(kept)
    if new_section[-1].strip() != "":
        new_section.append("")
    new_lines = lines[:start] + new_section + lines[end:]
    status = "updated" if existing_cmd else "fresh"
    return "\n".join(new_lines).rstrip() + "\n", status, existing_cmd


# ---------------------------------------------------------------------------
# 호스트 테이블
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Host:
    label: str  # 출력 라벨(예: "claude", "agy")
    restart_name: str  # 재시작 안내 문구에 쓰는 표시명(예: "Claude Code", "agy")
    registry_path: Callable[[], Path]  # 미설치 안내에 쓰는 등록부 경로
    resolve_install_path: Callable[[], Optional[str]]
    settings_path: Callable[[], Path]
    build_statusline: Callable[[str], dict]


HOSTS = [
    Host(
        label="claude",
        restart_name="Claude Code",
        registry_path=_claude_installed_plugins_path,
        resolve_install_path=_claude_resolve_install_path,
        settings_path=_claude_settings_path,
        build_statusline=_claude_build_statusline,
    ),
    Host(
        label="agy",
        restart_name="agy",
        registry_path=_agy_import_manifest_path,
        resolve_install_path=_agy_resolve_install_path,
        settings_path=_agy_settings_path,
        build_statusline=_agy_build_statusline,
    ),
]


# ---------------------------------------------------------------------------
# 공통 코어(호스트 무관)
# ---------------------------------------------------------------------------

def build_command(install_path: str) -> Optional[str]:
    """installPath 아래 scripts/namu_statusline.py 실존을 확인하고 실행 커맨드를 조립한다.

    파일이 없으면 None(호출측에서 오류 안내).
    """
    statusline_path = Path(install_path) / "scripts" / STATUSLINE_MARKER
    if not statusline_path.exists():
        return None

    # Windows에서도 슬래시(/)로 정규화 — 현 정답지 형식과 동일.
    normalized = str(statusline_path).replace("\\", "/")

    if os.name == "nt":
        return f"python -X utf8 {normalized}"
    return f"python3 {normalized}"


# 기존 명령 줄에서 NAMU 상태줄을 부르는 부분 — 파이썬 실행 파일(있으면 `-X utf8`까지)과
# namu_statusline.py 경로.
_NAMU_PART_RE = re.compile(
    r"(?:\S*python[\w.]*(?:\s+-X\s+utf8)?\s+)?\S*" + re.escape(STATUSLINE_MARKER)
)


def merge_command(old: Optional[str], new: str) -> str:
    """기존 명령 줄에서 NAMU 부분만 새 명령으로 바꾸고 앞뒤는 그대로 둔다.

    사용자가 상태줄 앞에 다른 프로그램을 끼워 둘 수 있다(예:
    `usage-meter python3 .../namu_statusline.py` — 입력을 기록한 뒤 뒤에 적힌 명령에
    넘긴다). 예전에는 줄을 통째로 새 명령으로 바꿔서 업데이트할 때마다 그 앞부분이
    사라졌다(2026-10-11 실사고: 사용량 기록이 소리 없이 멈췄다). 기존 줄이 NAMU 것이
    아니면(`--force` 교체) 새 명령을 그대로 쓴다.
    """
    if not old or STATUSLINE_MARKER not in old:
        return new
    match = _NAMU_PART_RE.search(old)
    if match is None:
        return new
    return old[:match.start()] + new + old[match.end():]


def load_settings(settings_path: Path) -> Optional[dict]:
    """settings 파일을 읽는다. 파일이 없으면 `{}`, **있는데 못 읽으면 None**.

    예전에는 못 읽어도 `{}`를 돌려줬고, 호출 측은 그 빈 설정에 statusLine 하나만
    얹어 파일을 통째로 덮어썼다 — 쉼표 하나 빠진 settings.json이 훅·권한·환경변수를
    전부 잃은 채 statusLine 한 줄짜리가 됐다(백업은 남지만 사용자는 무엇이 사라졌는지
    모른다). 못 읽는 파일은 고칠 수 있는 사람이 사람뿐이므로 손대지 않고 알린다.
    JSON으로는 읽혀도 객체(`{...}`)가 아니면 역시 못 읽은 것으로 본다.
    """
    if not settings_path.exists():
        return {}
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def backup_settings(settings_path: Path) -> Optional[Path]:
    if not settings_path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = settings_path.with_name(f"{settings_path.name}.bak.{stamp}")
    backup_path.write_bytes(settings_path.read_bytes())
    return backup_path


def write_settings(settings_path: Path, settings: dict) -> None:
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


class HostResult(NamedTuple):
    status: str  # "skip" | "fresh" | "updated" | "noop" | "reject" | "broken"
    message: str
    ok: bool  # False면 전체 exit code를 non-zero로 만드는 실패


def setup_one(host: Host, force: bool) -> HostResult:
    """한 호스트에 대해 statusLine 셋업을 수행한다.

    installPath 해석 실패(미설치)는 오류가 아니라 skip으로 취급한다.
    """
    install_path = host.resolve_install_path()
    if install_path is None:
        return HostResult("skip", f"[{host.label}] 미설치 — 건너뜁니다.", True)

    command = build_command(install_path)
    if command is None:
        expected = Path(install_path) / "scripts" / STATUSLINE_MARKER
        return HostResult(
            "broken",
            f"[{host.label}] [오류] statusline 스크립트를 찾지 못했습니다: {expected}\n"
            f"  {host.restart_name}의 namu 플러그인이 최신이 아닐 수 있습니다 — "
            f"{host.restart_name}에서 namu 플러그인을 업데이트한 뒤 다시 실행하세요.\n"
            "  (업데이트 후에도 같은 오류면 설치가 손상된 것일 수 있으니 재설치하세요.)",
            False,
        )

    settings_path = host.settings_path()
    settings = load_settings(settings_path)
    if settings is None:
        return HostResult(
            "broken",
            f"[{host.label}] [오류] 설정 파일을 읽을 수 없어 손대지 않았습니다: {settings_path}\n"
            "  JSON 문법이 깨졌거나(쉼표·따옴표·괄호) 객체가 아닙니다. 이대로 덮어쓰면 "
            "그 안의 훅·권한 설정이 모두 사라지므로 아무것도 쓰지 않았습니다.\n"
            "  파일을 직접 고친 뒤 다시 실행하세요.",
            False,
        )
    existing = settings.get("statusLine")

    if isinstance(existing, dict) and STATUSLINE_MARKER not in (
        existing.get("command") or ""
    ):
        if not force:
            return HostResult(
                "reject",
                f"[{host.label}] [거부] 이미 다른 statusLine 설정이 있습니다:\n"
                f"  {json.dumps(existing, ensure_ascii=False)}\n"
                "NAMU statusLine으로 덮어쓰려면 --force 옵션을 붙여 다시 실행하세요.",
                False,
            )
        # --force: 교체 진행 (아래 공통 경로)

    old_command = existing.get("command") if isinstance(existing, dict) else None
    command = merge_command(old_command, command)
    new_statusline = host.build_statusline(command)

    if isinstance(existing, dict) and existing == new_statusline:
        return HostResult(
            "noop",
            f"[{host.label}] [변경 없음] statusLine이 이미 최신 상태입니다: {command}",
            True,
        )

    backup_path = backup_settings(settings_path)

    settings["statusLine"] = new_statusline
    write_settings(settings_path, settings)

    lines = []
    if old_command:
        lines.append(f"[{host.label}] [갱신] statusLine 경로를 최신으로 교체했습니다.")
        lines.append(f"  이전: {old_command}")
        lines.append(f"  이후: {command}")
        status = "updated"
    else:
        lines.append(f"[{host.label}] [신규] statusLine을 새로 설정했습니다.")
        lines.append(f"  {command}")
        status = "fresh"

    if backup_path is not None:
        lines.append(f"  백업: {backup_path}")

    return HostResult(status, "\n".join(lines), True)


def setup_grok(force: bool) -> HostResult:
    """그록은 settings.json이 아니라 ~/.grok/config.toml의 [ui.status_line]이다."""
    install_path = _grok_resolve_install_path()
    if install_path is None:
        return HostResult("skip", "[grok] 미설치 — 건너뜁니다.", True)

    command = build_command(install_path)
    if command is None:
        expected = Path(install_path) / "scripts" / STATUSLINE_MARKER
        return HostResult(
            "broken",
            f"[grok] [오류] statusline 스크립트를 찾지 못했습니다: {expected}\n"
            "  Grok의 namu 플러그인이 최신이 아닐 수 있습니다 — "
            "`grok plugin update namu` 뒤 다시 실행하세요.",
            False,
        )

    settings_path = _grok_settings_path()
    original = settings_path.read_text(encoding="utf-8") if settings_path.exists() else ""
    new_text, status, existing_cmd = _grok_upsert_statusline(original, command, force)

    if status == "badpath":
        return HostResult(
            "badpath",
            "[grok] [오류] statusLine 경로에 큰따옴표가 들어 있어 설정할 수 없습니다:\n"
            f"  {command}\n"
            "플러그인 설치 경로에서 큰따옴표를 없앤 뒤 다시 실행하세요.",
            False,
        )
    if status == "reject":
        return HostResult(
            "reject",
            "[grok] [거부] 이미 다른 statusLine 설정이 있습니다:\n"
            f"  {existing_cmd}\n"
            "NAMU statusLine으로 덮어쓰려면 --force 옵션을 붙여 다시 실행하세요.",
            False,
        )
    if status == "noop":
        return HostResult(
            "noop",
            f"[grok] [변경 없음] statusLine이 이미 최신 상태입니다: {command}",
            True,
        )

    backup_path = backup_settings(settings_path)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(new_text, encoding="utf-8")

    if status == "updated":
        message = (
            "[grok] [갱신] statusLine 경로를 최신으로 교체했습니다.\n"
            f"  이전: {existing_cmd}\n"
            f"  이후: {command}"
        )
    else:
        message = f"[grok] [신규] statusLine을 새로 설정했습니다.\n  {command}"
    if backup_path is not None:
        message += f"\n  백업: {backup_path}"
    return HostResult(status, message, True)


# ---------------------------------------------------------------------------
# 세션 시작 때 사라진 경로 다시 맞추기(version_drift_check 훅이 부른다)
# ---------------------------------------------------------------------------

# 명령 줄에서 namu_statusline.py 경로 하나를 뽑는다. 따옴표로 감싼 경로도 받는다.
_NAMU_PATH_RE = re.compile(r"""["']?([^\s"']*""" + re.escape(STATUSLINE_MARKER) + r""")["']?""")
# 경로 마디 가운데 판 번호처럼 생긴 것(플러그인 캐시의 `.../namu/0.1.106/...`).
_VERSION_SEGMENT_RE = re.compile(r"(?:^|[/\\])v?(\d+\.\d+\.\d+)(?=[/\\])")


def statusline_script_path(command: Optional[str]) -> Optional[Path]:
    """명령 줄이 가리키는 namu_statusline.py의 절대 경로. 판정할 수 없으면 None.

    나무 상태줄이 아니거나, 경로에 환경변수(`$`·`%`)가 들어 있거나, 상대 경로면 None —
    이 셋은 지금 이 자리에서 파일이 있는지 틀림없이 알 수 없으므로 손대지 않는다.
    `~`만 풀어 준다.
    """
    if not command or STATUSLINE_MARKER not in command:
        return None
    match = _NAMU_PATH_RE.search(command)
    if match is None:
        return None
    text = match.group(1)
    if "$" in text or "%" in text:
        return None
    path = Path(os.path.expanduser(text))
    return path if path.is_absolute() else None


def _version_in(command: Optional[str]) -> Optional[str]:
    """명령 줄의 상태줄 경로에 든 판 번호. 없으면 None."""
    path = statusline_script_path(command)
    if path is None:
        return None
    found = _VERSION_SEGMENT_RE.findall(str(path))
    return found[-1] if found else None


def _grok_existing_command(settings_path: Path) -> Optional[str]:
    """config.toml의 [ui.status_line] command 값. 없거나 못 읽으면 None."""
    try:
        text = settings_path.read_text(encoding="utf-8")
    except Exception:
        return None
    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped == "[ui.status_line]"
            continue
        if inside:
            match = re.match(r'\s*command\s*=\s*"(.*)"\s*$', line)
            if match:
                return match.group(1)
    return None


def _host_command(host: Host) -> Optional[str]:
    settings = load_settings(host.settings_path())
    if not settings:
        return None
    existing = settings.get("statusLine")
    if not isinstance(existing, dict):
        return None
    command = existing.get("command")
    return command if isinstance(command, str) else None


def _repair_line(restart_name: str, old: str, new: Optional[str]) -> str:
    old_v, new_v = _version_in(old), _version_in(new)
    if old_v and new_v and old_v != new_v:
        change = f"{old_v} → {new_v}"
    else:
        change = f"{statusline_script_path(old)} → {statusline_script_path(new)}"
    return (f"🌳 {restart_name}의 나무 상태줄이 지워진 판을 가리키고 있어 경로를 다시 "
            f"맞췄습니다: {change}. 재시작하면 반영됩니다.")


def _broken_line(restart_name: str, old: str) -> str:
    return (f"⚠ {restart_name}의 나무 상태줄이 없는 파일을 가리키는데"
            f"({statusline_script_path(old)}), 지금 깔린 판에서도 상태줄 스크립트를 찾지 "
            "못해 고치지 못했습니다. `/namu:statusline-setup`을 실행하십시오.")


def repair_missing_statuslines() -> list[str]:
    """설정의 나무 상태줄이 **없는 파일**을 가리키면 지금 깔린 판 경로로 다시 맞춘다.

    2026-11-01 HP 실사고: settings.json이 `usage-meter python3 .../namu/0.1.104/...`를
    가리켰는데 0.1.104 폴더가 지워지고 0.1.106만 남아, 나무 상태줄이 아무 경고 없이
    사라졌다. `/namu:update`는 업데이트 뒤 경로를 맞추지만, 클로드 코드의 자동 업데이트처럼
    다른 길로 판이 바뀌면 아무도 맞추지 않는다. 그래서 세션을 열 때마다 본다.

    손대는 것은 "나무 상태줄이고, 가리키는 파일이 없는" 경우뿐이다. 파일이 있으면(개발
    클론을 가리키는 등) 그대로 두고, 나무가 아닌 상태줄은 보지도 않는다. 실제 갱신은
    `setup_one`·`setup_grok`에 맡긴다 — 백업(`backup_settings`)과 앞 명령 보존
    (`merge_command`)이 그쪽에 이미 있다. 파일만 읽으므로 네트워크를 쓰지 않는다.
    돌려주는 것은 세션 시작에 찍을 줄 목록이며, 고칠 것이 없으면 빈 목록이다.
    """
    lines: list[str] = []
    for host in HOSTS:
        try:
            old = _host_command(host)
            path = statusline_script_path(old)
            if path is None or path.exists():
                continue
            result = setup_one(host, force=False)
            if result.status == "updated":
                lines.append(_repair_line(host.restart_name, old, _host_command(host)))
            elif result.status == "broken":
                lines.append(_broken_line(host.restart_name, old))
        except Exception:
            continue    # 한 호스트가 실패해도 다른 호스트는 본다
    try:
        settings_path = _grok_settings_path()
        old = _grok_existing_command(settings_path)
        path = statusline_script_path(old)
        if path is not None and not path.exists():
            result = setup_grok(force=False)
            if result.status == "updated":
                lines.append(_repair_line(
                    GROK_RESTART_NAME, old, _grok_existing_command(settings_path)))
            elif result.status == "broken":
                lines.append(_broken_line(GROK_RESTART_NAME, old))
    except Exception:
        pass
    return lines


def main(argv: list[str]) -> int:
    force = "--force" in argv

    results = [(host, setup_one(host, force)) for host in HOSTS]
    grok_result = setup_grok(force)
    attempted = [item for item in results if item[1].status != "skip"]
    grok_attempted = grok_result.status != "skip"

    if not attempted and not grok_attempted:
        registries = "\n".join(f"  - {host.label}: {host.registry_path()}" for host in HOSTS)
        registries += f"\n  - grok: {_grok_registry_path()}"
        print(
            "[오류] NAMU 플러그인이 설치돼 있지 않습니다 — 아래 경로 어디에서도 'namu' "
            "항목을 찾지 못했습니다.\n"
            f"{registries}\n"
            "먼저 Claude Code, agy(Antigravity CLI), 또는 Grok에 NAMU 플러그인을 설치한 뒤 "
            "다시 실행하세요."
        )
        return 1

    exit_code = 0
    restart_names: list[str] = []
    for host, result in results:
        if result.status == "skip":
            continue
        print(result.message)
        if not result.ok:
            exit_code = 1
        if result.status in ("fresh", "updated"):
            restart_names.append(host.restart_name)

    if grok_attempted:
        print(grok_result.message)
        if not grok_result.ok:
            exit_code = 1
        if grok_result.status in ("fresh", "updated"):
            restart_names.append(GROK_RESTART_NAME)

    if restart_names:
        print(f"{'/'.join(restart_names)}를 재시작하면 반영됩니다.")

    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
