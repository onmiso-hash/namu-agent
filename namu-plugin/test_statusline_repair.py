"""세션 시작 훅이 지워진 판을 가리키는 나무 상태줄 경로를 다시 맞추는지 본다.

2026-11-01 HP 실사고: settings.json의 statusLine이
`usage-meter python3 .../namu/0.1.104/scripts/namu_statusline.py`였는데 0.1.104 폴더가
지워지고 0.1.106만 남아 나무 상태줄이 아무 경고 없이 사라졌다. 이제 version_drift_check
훅이 세션을 열 때 그것을 지금 깔린 판으로 맞추고 한 줄로 알린다.

실제 훅 파일을 가짜 홈으로 돌린다 — HOME·USERPROFILE을 둘 다 가짜 홈으로 두고(윈도우의
Path.home()은 USERPROFILE을 먼저 본다) GROK_HOME도 가짜 홈 아래로 돌려 실제 ~/.claude와
~/.grok을 절대 건드리지 않는다. 가짜 홈에는 감시 설정(version_targets.json)이 없으므로
판 대조 검사는 조용히 끝나고 네트워크도 쓰지 않는다.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).parent
_HOOK = _HERE / "hooks" / "version_drift_check.py"
_SETUP = _HERE / "scripts" / "namu_setup_statusline.py"


def _load_setup():
    spec = importlib.util.spec_from_file_location("namu_setup_statusline_t", _SETUP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _python() -> str:
    return "python -X utf8" if os.name == "nt" else "python3"


def _script(home: Path, version: str) -> Path:
    return (home / ".claude" / "plugins" / "cache" / "namu-marketplace" / "namu"
            / version / "scripts" / "namu_statusline.py")


def _slash(path: Path) -> str:
    return str(path).replace("\\", "/")


def _install(home: Path, version: str = "0.1.106") -> Path:
    """가짜 홈에 그 판의 플러그인 캐시와 installed_plugins.json을 만든다."""
    script = _script(home, version)
    script.parent.mkdir(parents=True)
    script.write_text("# stub\n", encoding="utf-8")
    registry = home / ".claude" / "plugins" / "installed_plugins.json"
    registry.write_text(json.dumps({"version": 2, "plugins": {"namu@namu-marketplace": [
        {"scope": "user", "installPath": str(script.parent.parent), "version": version},
    ]}}), encoding="utf-8")
    return script


def _write_settings(home: Path, command: str) -> Path:
    path = home / ".claude" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo 남겨둘 훅"}]}]},
        "statusLine": {"type": "command", "command": command, "padding": 0},
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _run_hook(home: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["GROK_HOME"] = str(home / ".grok")
    env["CLAUDE_PROJECT_DIR"] = str(home)
    return subprocess.run([sys.executable, str(_HOOK)], capture_output=True,
                          encoding="utf-8", env=env, cwd=str(home), timeout=30)


def _backups(path: Path) -> list[Path]:
    return sorted(path.parent.glob(path.name + ".bak.*"))


# (a) 옛 판 경로 + 앞 명령 usage-meter -> 새 판 경로, 앞 명령 보존
def test_stale_version_path_is_repaired_and_prefix_kept(tmp_path):
    home = tmp_path / "home"
    new_script = _install(home, "0.1.106")
    old_script = _script(home, "0.1.104")          # 만들지 않는다 — 지워진 판
    prefix = "/home/onmiso/.local/bin/usage-meter"
    settings = _write_settings(home, f"{prefix} python3 {_slash(old_script)}")

    r = _run_hook(home)

    assert r.returncode == 0, r.stderr
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["statusLine"]["command"] == f"{prefix} {_python()} {_slash(new_script)}"
    assert data["statusLine"]["type"] == "command"
    assert data["hooks"]["Stop"][0]["hooks"][0]["command"] == "echo 남겨둘 훅"
    assert "0.1.104 → 0.1.106" in r.stdout
    assert "재시작하면 반영됩니다" in r.stdout
    assert len(_backups(settings)) == 1             # 쓰기 전에 백업했다
    # 같은 상태로 한 번 더 열면 고칠 것이 없다
    again = _run_hook(home)
    assert again.stdout.strip() == ""
    assert len(_backups(settings)) == 1


# (b) 가리키는 파일이 있으면 변경 없음 — 등록부와 다른 경로(개발 클론 등)여도 그대로
def test_existing_file_is_left_alone(tmp_path):
    home = tmp_path / "home"
    _install(home, "0.1.106")
    dev = tmp_path / "dev" / "scripts" / "namu_statusline.py"
    dev.parent.mkdir(parents=True)
    dev.write_text("# dev\n", encoding="utf-8")
    settings = _write_settings(home, f"usage-meter python3 {_slash(dev)}")
    before = settings.read_bytes()

    r = _run_hook(home)

    assert r.returncode == 0, r.stderr
    assert settings.read_bytes() == before
    assert r.stdout.strip() == ""
    assert _backups(settings) == []


# (c) 나무가 아닌 상태줄이면 변경 없음 — 그 파일이 없어도 보지 않는다
def test_non_namu_statusline_is_left_alone(tmp_path):
    home = tmp_path / "home"
    _install(home, "0.1.106")
    settings = _write_settings(home, f"python3 {_slash(tmp_path / 'gone' / 'my_status.py')}")
    before = settings.read_bytes()

    r = _run_hook(home)

    assert r.returncode == 0, r.stderr
    assert settings.read_bytes() == before
    assert r.stdout.strip() == ""
    assert _backups(settings) == []


# 지금 깔린 판에서도 스크립트를 못 찾으면 고치지 않고 알리기만 한다
def test_unrepairable_is_reported_not_written(tmp_path):
    home = tmp_path / "home"
    new_script = _install(home, "0.1.106")
    new_script.unlink()
    settings = _write_settings(home, f"python3 {_slash(_script(home, '0.1.104'))}")
    before = settings.read_bytes()

    r = _run_hook(home)

    assert r.returncode == 0, r.stderr
    assert settings.read_bytes() == before
    assert "/namu:statusline-setup" in r.stdout


# 그록 설정(config.toml)도 같은 규칙으로 맞춘다
def test_grok_stale_path_is_repaired(tmp_path):
    home = tmp_path / "home"
    grok = home / ".grok"
    new_root = grok / "plugins" / "namu" / "0.1.106"
    (new_root / "scripts").mkdir(parents=True)
    (new_root / "scripts" / "namu_statusline.py").write_text("# stub\n", encoding="utf-8")
    registry = grok / "installed-plugins" / "registry.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"version": 1, "repos": {"r": {
        "path": str(new_root), "plugins": {"namu": {}}}}}), encoding="utf-8")
    old = _slash(grok / "plugins" / "namu" / "0.1.104" / "scripts" / "namu_statusline.py")
    config = grok / "config.toml"
    config.write_text('[ui]\ntheme = "dark"\n\n[ui.status_line]\ntype = "command"\n'
                      f'command = "usage-meter python3 {old}"\n', encoding="utf-8")

    r = _run_hook(home)

    assert r.returncode == 0, r.stderr
    text = config.read_text(encoding="utf-8")
    new = _slash(new_root / "scripts" / "namu_statusline.py")
    assert f'command = "usage-meter {_python()} {new}"' in text
    assert 'theme = "dark"' in text
    assert "0.1.104 → 0.1.106" in r.stdout


def test_statusline_script_path_judgement():
    setup = _load_setup()
    assert setup.statusline_script_path(None) is None
    assert setup.statusline_script_path("python3 /x/other.py") is None
    # 환경변수·상대 경로는 이 자리에서 판정할 수 없으므로 손대지 않는다
    assert setup.statusline_script_path("python3 ${ROOT}/scripts/namu_statusline.py") is None
    assert setup.statusline_script_path("python3 scripts/namu_statusline.py") is None
    absolute = "/opt/namu/0.1.104/scripts/namu_statusline.py"
    if os.name != "nt":
        assert setup.statusline_script_path(f'usage-meter python3 "{absolute}"') == Path(absolute)
        assert setup._version_in(f"python3 {absolute}") == "0.1.104"
