"""Hermetic tests for ops/install.sh.

All tests run against a fresh CLAUDE_CONFIG_DIR and (where wire-only)
CLAUDE_PLUGIN_ROOT in tmp_path, so nothing touches ~/.claude.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / 'ops' / 'install.sh'


def run_install(
    *args: str,
    env_extra: dict | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess:
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run(
        ['bash', str(INSTALL_SH), *args],
        env            = env,
        capture_output = True,
        text           = True,
    )


# ---------------------------------------------------------------------------
# Task 4.1 — hermetic wire-only tests
# ---------------------------------------------------------------------------

@pytest.fixture
def wire_env(tmp_path: Path) -> tuple[Path, Path, dict]:
    """Returns (claude_config_dir, plugin_root, env_extra)."""
    config_dir  = tmp_path / 'claude_config'
    config_dir.mkdir()
    plugin_root = tmp_path / 'plugin_root'
    (plugin_root / 'claude').mkdir(parents=True)
    (plugin_root / 'claude' / 'statusline_command.py').write_text('# fake renderer\n')
    env = {
        'CLAUDE_CONFIG_DIR': str(config_dir),
        'CLAUDE_PLUGIN_ROOT': str(plugin_root),
        'HOME': str(tmp_path),
        # Force non-interactive so the mutating (non --dry-run) wire-only tests
        # never enter the wizard. is_interactive() opens /dev/tty (intentional,
        # for `curl | bash`), which succeeds whenever the suite runs attached to
        # a real terminal — without this the wizard blocks on `read < /dev/tty`
        # and the test hangs.
        'YAS_NO_TTY': '1',
    }
    return config_dir, plugin_root, env


def test_wire_only_writes_settings(wire_env):
    config_dir, plugin_root, env = wire_env
    result = run_install(env_extra=env)
    assert result.returncode == 0, result.stderr
    settings    = json.loads((config_dir / 'settings.json').read_text())
    script_path = str(plugin_root / 'claude' / 'statusline_command.py')
    # command should be: "<python>" "<script_path>"
    cmd = settings['statusLine']['command']
    assert script_path in cmd
    assert settings['statusLine']['async'] is True
    assert settings['statusLine']['type'] == 'command'


def test_wire_only_backup_created(wire_env):
    config_dir, plugin_root, env = wire_env
    # Pre-seed settings.json with a different command so a backup is taken.
    (config_dir / 'settings.json').write_text(
        json.dumps({'statusLine': {'command': '"python" "/old/path.py"'}})
    )
    result = run_install(env_extra=env)
    assert result.returncode == 0, result.stderr
    baks = list(config_dir.glob('settings.json.bak-yas-*'))
    assert len(baks) == 1


def test_wire_only_exact_match_skip(wire_env):
    config_dir, plugin_root, env = wire_env
    # First run: write the correct command.
    result1 = run_install(env_extra=env)
    assert result1.returncode == 0, result1.stderr
    mtime1 = (config_dir / 'settings.json').stat().st_mtime
    # Second run: settings already match — should skip.
    result2 = run_install(env_extra=env)
    assert result2.returncode == 0, result2.stderr
    assert 'skipping' in result2.stdout.lower()
    mtime2 = (config_dir / 'settings.json').stat().st_mtime
    assert mtime1 == mtime2  # file not re-written


def test_wire_only_removes_legacy_files(wire_env):
    config_dir, plugin_root, env = wire_env
    legacy1 = config_dir / 'statusline-info-abc123'
    legacy2 = config_dir / 'statusline-info-xyz789.json'
    legacy1.write_text('old')
    legacy2.write_text('old')
    result = run_install(env_extra=env)
    assert result.returncode == 0, result.stderr
    assert not legacy1.exists()
    assert not legacy2.exists()


def test_wire_only_output_is_valid_json(wire_env):
    config_dir, plugin_root, env = wire_env
    # Pre-seed with valid JSON that carries extra keys — they must survive.
    (config_dir / 'settings.json').write_text(
        json.dumps({'theme': 'dark', 'other': 123})
    )
    result = run_install(env_extra=env)
    assert result.returncode == 0, result.stderr
    data = json.loads((config_dir / 'settings.json').read_text())
    assert 'statusLine' in data
    assert data['theme'] == 'dark'   # existing key preserved
    assert data['other'] == 123


def _plugin_cache_root(config_dir: Path) -> Path:
    """A plugin root laid out like a real marketplace install, hooks.json included."""
    root = config_dir / 'plugins' / 'cache' / 'yet-another-statusline' / 'yas' / '9.9.9'
    (root / 'claude').mkdir(parents=True)
    (root / 'claude' / 'statusline_command.py').write_text('# fake renderer\n')
    (root / 'hooks').mkdir()
    (root / 'hooks' / 'hooks.json').write_text('{"hooks": {}}\n')
    return root


def test_wire_only_enabled_plugin_leaves_hook_to_hooks_json(wire_env):
    config_dir, _, env = wire_env
    root = _plugin_cache_root(config_dir)
    stale = {'matcher': '', 'hooks': [{'type': 'command',
             'command': '"python3" "/old/0.9.3/hooks/yas-prompt-hook.py"'}]}
    (config_dir / 'settings.json').write_text(json.dumps({
        'enabledPlugins': {'yas@yet-another-statusline': True},
        'hooks': {'UserPromptSubmit': [stale]},
    }))
    result = run_install(env_extra={**env, 'CLAUDE_PLUGIN_ROOT': str(root)})
    assert result.returncode == 0, result.stderr
    data = json.loads((config_dir / 'settings.json').read_text())
    assert data['statusLine']['command'].endswith('statusline_command.py"')
    assert 'hooks' not in data  # stale YAS copy removed, nothing re-added
    assert 'Removed duplicate settings.json prompt hook' in result.stdout


def test_wire_only_disabled_plugin_still_wires_hook(wire_env):
    config_dir, _, env = wire_env
    root = _plugin_cache_root(config_dir)
    (config_dir / 'settings.json').write_text(json.dumps({
        'enabledPlugins': {'yas@yet-another-statusline': False},
    }))
    result = run_install(env_extra={**env, 'CLAUDE_PLUGIN_ROOT': str(root)})
    assert result.returncode == 0, result.stderr
    data = json.loads((config_dir / 'settings.json').read_text())
    [entry] = data['hooks']['UserPromptSubmit']
    assert 'yas-prompt-hook.py' in entry['hooks'][0]['command']


def _local_checkout(tmp_path: Path) -> Path:
    root = tmp_path / 'checkout'
    (root / 'claude').mkdir(parents=True)
    (root / 'claude' / 'statusline_command.py').write_text('# fake renderer\n')
    (root / 'hooks').mkdir()
    (root / 'hooks' / 'hooks.json').write_text('{"hooks": {}}\n')
    return root


def _seed_marketplace(config_dir: Path, source: dict) -> None:
    (config_dir / 'plugins').mkdir(exist_ok=True)
    (config_dir / 'plugins' / 'known_marketplaces.json').write_text(
        json.dumps({'yet-another-statusline': {'source': source}})
    )
    (config_dir / 'settings.json').write_text(json.dumps({
        'enabledPlugins': {'yas@yet-another-statusline': True},
    }))


def test_wire_only_directory_marketplace_leaves_hook_to_hooks_json(wire_env, tmp_path):
    # A local-directory marketplace runs the plugin in place from its checkout.
    config_dir, _, env = wire_env
    root = _local_checkout(tmp_path)
    _seed_marketplace(config_dir, {'source': 'directory', 'path': str(root)})
    result = run_install(env_extra={**env, 'CLAUDE_PLUGIN_ROOT': str(root)})
    assert result.returncode == 0, result.stderr
    data = json.loads((config_dir / 'settings.json').read_text())
    assert 'hooks' not in data


def test_wire_only_dev_checkout_still_wires_hook(wire_env, tmp_path):
    # `make dev/wire`: the enabled plugin comes from GitHub, so the checkout's
    # own hooks.json is not loaded and the settings.json copy is needed.
    config_dir, _, env = wire_env
    root = _local_checkout(tmp_path)
    _seed_marketplace(config_dir, {'source': 'github', 'repo': 'tmck-code/yet-another-statusline'})
    result = run_install(env_extra={**env, 'CLAUDE_PLUGIN_ROOT': str(root)})
    assert result.returncode == 0, result.stderr
    data = json.loads((config_dir / 'settings.json').read_text())
    [entry] = data['hooks']['UserPromptSubmit']
    assert 'yas-prompt-hook.py' in entry['hooks'][0]['command']


# ---------------------------------------------------------------------------
# Task 7.2 — wire-only proves no jq dependency
# ---------------------------------------------------------------------------

def test_wire_only_works_without_jq(wire_env, tmp_path):
    """Run wire-only with a `jq` stub that always fails (and is first on PATH).

    If install.sh shelled `jq` anywhere, the stub's non-zero exit would corrupt
    the read/merge/validate and the wiring would break. A clean exit 0 with a
    correctly wired settings.json proves all JSON now goes through Python.
    """
    config_dir, plugin_root, env = wire_env
    stub_bin = tmp_path / 'stub_bin'
    stub_bin.mkdir()
    jq_stub = stub_bin / 'jq'
    jq_stub.write_text('#!/usr/bin/env bash\necho "jq must not be called" >&2\nexit 127\n')
    jq_stub.chmod(0o755)
    env = {**env, 'PATH': f'{stub_bin}:{os.environ["PATH"]}'}
    result = run_install(env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'jq must not be called' not in result.stderr
    settings = json.loads((config_dir / 'settings.json').read_text())
    script_path = str(plugin_root / 'claude' / 'statusline_command.py')
    assert script_path in settings['statusLine']['command']
    assert settings['statusLine']['type'] == 'command'


# ---------------------------------------------------------------------------
# Task 7.3 — uv bootstrap dry-run preview (hermetic, no network)
# ---------------------------------------------------------------------------

def test_wire_only_dry_run_previews_uv_bootstrap_when_uv_absent(wire_env, tmp_path):
    """With `uv` absent from PATH and --dry-run set, provision_python must report
    it would bootstrap uv → .uv, write nothing, and make no network call.

    PATH is scrubbed to a curated dir holding only the binaries install.sh needs
    (bash, python3, coreutils, find, grep, sed) plus a `curl` stub that fails if
    called — proving the dry-run path never fetches the installer.
    """
    config_dir, plugin_root, env = wire_env

    curated = tmp_path / 'curated_bin'
    curated.mkdir()
    # Symlink the real interpreters/coreutils install.sh relies on, but NOT uv.
    needed = [
        'bash', 'sh', 'env', 'python3', 'find', 'grep', 'sed', 'sort', 'head',
        'mktemp', 'date', 'dirname', 'basename', 'rm', 'cp', 'mv', 'cat',
        'printf', 'xargs', 'which',
    ]
    for tool in needed:
        src = subprocess.run(['which', tool], capture_output=True, text=True).stdout.strip()
        if src:
            (curated / tool).symlink_to(src)
    # curl stub: any invocation is a failure (the dry-run path must not fetch).
    curl_stub = curated / 'curl'
    curl_stub.write_text('#!/usr/bin/env bash\necho "curl must not be called in dry-run" >&2\nexit 99\n')
    curl_stub.chmod(0o755)

    env = {**env, 'PATH': str(curated)}
    result = run_install('--wire-only', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    combined = result.stdout + result.stderr
    assert 'Would bootstrap uv' in combined
    assert '.uv' in combined
    assert 'curl must not be called' not in combined
    # Dry-run writes nothing.
    assert not (config_dir / 'settings.json').exists()
    assert not (plugin_root / '.uv').exists()
    assert not (plugin_root / '.python').exists()


# ---------------------------------------------------------------------------
# Task 4.2 — dry-run assertions (full-mode decision logic)
#
# These tests run `--full --dry-run`.  They need `claude` and `curl`
# on PATH (preflight_full runs before --dry-run takes effect), plus a fake
# plugin root for do_wire to discover.
#
# `ensure_plugin` checks `.plugins | has("yas@yet-another-statusline")`.
# `do_wire` scans `.plugins` for any key whose ascii-lower contains "yas" to
# find the renderer installPath.  The fixtures seed installed_plugins.json with
# the yas key under `.plugins` to satisfy both checks.
# ---------------------------------------------------------------------------

# Guard: preflight_full requires claude and curl to be on PATH (jq is no longer
# a dependency — JSON goes through the resolved Python interpreter via json_py).
_PREFLIGHT_MISSING = [
    t for t in ('claude', 'curl')
    if subprocess.run(['which', t], capture_output=True).returncode != 0
]
requires_full_preflight = pytest.mark.skipif(
    bool(_PREFLIGHT_MISSING),
    reason=f'full-mode preflight tools missing from PATH: {_PREFLIGHT_MISSING}',
)


@pytest.fixture
def full_dry_env(tmp_path: Path) -> tuple[Path, Path, dict]:
    """Returns (config_dir, plugin_root, env_extra).

    plugin_root has a real fake renderer so do_wire can resolve PLUGIN_ROOT
    from the seeded installed_plugins.json entry.
    """
    config_dir  = tmp_path / 'claude_config'
    plugin_root = tmp_path / 'plugin_root'
    (config_dir / 'plugins').mkdir(parents=True)
    (plugin_root / 'claude').mkdir(parents=True)
    (plugin_root / 'claude' / 'statusline_command.py').write_text('# fake renderer\n')
    env = {
        'CLAUDE_CONFIG_DIR': str(config_dir),
        'HOME':              str(tmp_path),
        # Empty string → [ -n "" ] is false → mode auto-detect falls to full.
        # --full is passed explicitly anyway, but keep this for clarity.
        'CLAUDE_PLUGIN_ROOT': '',
    }
    return config_dir, plugin_root, env


def _seed_installed_plugins(config_dir: Path, plugin_root: Path) -> None:
    """Write installed_plugins.json so both ensure_plugin and do_wire are happy.

    ensure_plugin reads: .plugins | has("yas@yet-another-statusline")
    do_wire reads:       .plugins[key with "yas"][].installPath
    """
    data = {
        'plugins': {
            'yas@yet-another-statusline': [{'installPath': str(plugin_root)}],
        },
    }
    (config_dir / 'plugins' / 'installed_plugins.json').write_text(json.dumps(data))


MARKETPLACE_SOURCE = 'tmck-code/yet-another-statusline#main'
DEV_MARKETPLACE_SOURCE = 'tmck-code/yet-another-statusline#dev'


def _seed_known_marketplace(config_dir: Path, source: dict) -> None:
    """Write known_marketplaces.json with a yet-another-statusline entry."""
    (config_dir / 'plugins' / 'known_marketplaces.json').write_text(
        json.dumps({'yet-another-statusline': {'source': source, 'installLocation': 'x'}})
    )


@requires_full_preflight
def test_dry_run_would_add_marketplace_when_absent(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    # No known_marketplaces.json → absent → "Would add marketplace"
    result = run_install('--full', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert f'Would add marketplace: {MARKETPLACE_SOURCE}' in result.stdout


@requires_full_preflight
def test_dry_run_marketplace_already_present(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    _seed_known_marketplace(
        config_dir, {'source': 'github', 'repo': 'tmck-code/yet-another-statusline', 'ref': 'main'}
    )
    result = run_install('--full', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'Would update marketplace: yet-another-statusline' in result.stdout
    assert 'Would add marketplace' not in result.stdout


@requires_full_preflight
@pytest.mark.parametrize(
    'source, recorded',
    [
        ({'source': 'github', 'repo': 'tmck-code/yet-another-statusline'}, 'none'),
        ({'source': 'github', 'repo': 'tmck-code/yet-another-statusline', 'ref': 'docs'}, 'docs'),
    ],
    ids=['no-ref', 'docs-ref'],
)
def test_dry_run_replaces_marketplace_not_on_main(full_dry_env, source, recorded):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    _seed_known_marketplace(config_dir, source)
    result = run_install('--full', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert f"Would replace marketplace on ref '{recorded}' with main" in result.stdout
    assert f'Would add marketplace: {MARKETPLACE_SOURCE}' in result.stdout


@requires_full_preflight
def test_dry_run_dev_flag_adds_the_dev_marketplace(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    result = run_install('--full', '--dev', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert f'Would add marketplace: {DEV_MARKETPLACE_SOURCE}' in result.stdout


@requires_full_preflight
def test_dry_run_yas_ref_selects_the_same_ref(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    result = run_install('--full', '--dry-run', env_extra={**env, 'YAS_REF': 'dev'})
    assert result.returncode == 0, result.stderr
    assert f'Would add marketplace: {DEV_MARKETPLACE_SOURCE}' in result.stdout


@requires_full_preflight
def test_dry_run_switches_an_existing_main_install_to_dev(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    _seed_known_marketplace(
        config_dir, {'source': 'github', 'repo': 'tmck-code/yet-another-statusline', 'ref': 'main'}
    )
    result = run_install('--full', '--dev', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert "Would replace marketplace on ref 'main' with dev" in result.stdout
    assert f'Would add marketplace: {DEV_MARKETPLACE_SOURCE}' in result.stdout


@requires_full_preflight
def test_dry_run_updates_an_install_already_on_dev(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    _seed_known_marketplace(
        config_dir, {'source': 'github', 'repo': 'tmck-code/yet-another-statusline', 'ref': 'dev'}
    )
    result = run_install('--full', '--dev', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'Would update marketplace: yet-another-statusline' in result.stdout
    assert 'Would replace marketplace' not in result.stdout


@requires_full_preflight
def test_main_flag_overrides_yas_ref(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    result = run_install('--full', '--main', '--dry-run', env_extra={**env, 'YAS_REF': 'dev'})
    assert result.returncode == 0, result.stderr
    assert f'Would add marketplace: {MARKETPLACE_SOURCE}' in result.stdout


@requires_full_preflight
def test_invalid_release_ref_is_rejected(full_dry_env):
    _config_dir, _plugin_root, env = full_dry_env
    result = run_install('--full', '--dry-run', env_extra={**env, 'YAS_REF': 'bad ref'})
    assert result.returncode != 0
    assert 'invalid release ref' in result.stdout


@requires_full_preflight
def test_dry_run_would_install_when_plugin_absent(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    # ensure_plugin checks `.plugins | has("yas@yet-another-statusline")`.
    # do_wire scans `.plugins` for any key where ascii_downcase contains "yas".
    # Use a different key name so ensure_plugin sees absent (→ "Would install")
    # while do_wire can still resolve the renderer path via the "yas"-containing key.
    data = {
        'plugins': {
            'yas-cached@yet-another-statusline': [{'installPath': str(plugin_root)}],
        },
    }
    (config_dir / 'plugins' / 'installed_plugins.json').write_text(json.dumps(data))
    result = run_install('--full', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'Would install' in result.stdout


@requires_full_preflight
def test_dry_run_would_update_when_plugin_present(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    result = run_install('--full', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'Would update' in result.stdout


@requires_full_preflight
def test_dry_run_does_not_touch_settings(full_dry_env):
    config_dir, plugin_root, env = full_dry_env
    _seed_installed_plugins(config_dir, plugin_root)
    settings_path = config_dir / 'settings.json'
    result = run_install('--full', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert not settings_path.exists()


# ---------------------------------------------------------------------------
# Uninstall tests
# ---------------------------------------------------------------------------

@pytest.fixture
def uninstall_env(tmp_path: Path) -> tuple[Path, dict]:
    """Returns (config_dir, env_extra) with settings.json pre-wired."""
    config_dir = tmp_path / 'claude_config'
    config_dir.mkdir()
    (config_dir / 'plugins').mkdir()
    settings = {
        'theme': 'dark',
        'statusLine': {
            'async': True,
            'command': '"python3" "/some/path/statusline_command.py"',
            'refreshInterval': 1,
            'type': 'command',
        },
    }
    (config_dir / 'settings.json').write_text(json.dumps(settings))
    env = {
        'CLAUDE_CONFIG_DIR': str(config_dir),
        'HOME':              str(tmp_path),
        'CLAUDE_PLUGIN_ROOT': '',
    }
    return config_dir, env


def test_uninstall_removes_status_line(uninstall_env):
    config_dir, env = uninstall_env
    result = run_install('--uninstall', env_extra=env)
    assert result.returncode == 0, result.stderr
    data = json.loads((config_dir / 'settings.json').read_text())
    assert 'statusLine' not in data
    assert data.get('theme') == 'dark'  # other keys preserved


def test_uninstall_creates_backup(uninstall_env):
    config_dir, env = uninstall_env
    result = run_install('--uninstall', env_extra=env)
    assert result.returncode == 0, result.stderr
    baks = list(config_dir.glob('settings.json.bak-yas-*'))
    assert len(baks) == 1


def test_uninstall_no_settings_is_noop(tmp_path):
    config_dir = tmp_path / 'claude_config'
    config_dir.mkdir()
    env = {'CLAUDE_CONFIG_DIR': str(config_dir), 'HOME': str(tmp_path), 'CLAUDE_PLUGIN_ROOT': ''}
    result = run_install('--uninstall', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'nothing to unwire' in result.stdout.lower()


def test_uninstall_no_status_line_key_is_noop(tmp_path):
    config_dir = tmp_path / 'claude_config'
    config_dir.mkdir()
    (config_dir / 'settings.json').write_text(json.dumps({'theme': 'dark'}))
    env = {'CLAUDE_CONFIG_DIR': str(config_dir), 'HOME': str(tmp_path), 'CLAUDE_PLUGIN_ROOT': ''}
    result = run_install('--uninstall', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'nothing to unwire' in result.stdout.lower()
    # File is unchanged
    data = json.loads((config_dir / 'settings.json').read_text())
    assert data == {'theme': 'dark'}


def test_uninstall_removes_legacy_files(uninstall_env):
    config_dir, env = uninstall_env
    legacy = config_dir / 'statusline-info-abc123'
    legacy.write_text('old')
    result = run_install('--uninstall', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert not legacy.exists()


def test_uninstall_dry_run_no_changes(uninstall_env):
    config_dir, env = uninstall_env
    mtime_before = (config_dir / 'settings.json').stat().st_mtime
    result = run_install('--uninstall', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'Would remove statusLine' in result.stdout
    # File untouched
    mtime_after = (config_dir / 'settings.json').stat().st_mtime
    assert mtime_before == mtime_after
    assert not list(config_dir.glob('settings.json.bak-yas-*'))

OLD_BACKUPS = tuple(f'settings.json.bak-yas-2020010{day}T000000Z' for day in range(1, 6))
FOREIGN_BACKUPS = ('settings.json.bak', 'settings.json.bak-other-20260101T000000Z')


def _seed_backups(config_dir: Path, names: tuple[str, ...]) -> None:
    for name in names:
        (config_dir / name).write_text('{}\n')


def _yas_backups(config_dir: Path) -> list[str]:
    return sorted(p.name for p in config_dir.glob('settings.json.bak-yas-*'))


@pytest.fixture(params=['wire', 'uninstall'])
def prune_env(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Path, list[str], dict]:
    'Returns (config_dir, mode_args, env) with a settings.json that the mode will rewrite.'
    config_dir  = tmp_path / 'claude config'
    plugin_root = tmp_path / 'plugin_root'
    config_dir.mkdir()
    (plugin_root / 'claude').mkdir(parents=True)
    (plugin_root / 'claude' / 'statusline_command.py').write_text('# fake renderer\n')
    (config_dir / 'settings.json').write_text(
        json.dumps({'statusLine': {'command': '"python" "/old/statusline_command.py"'}})
    )
    env = {
        'CLAUDE_CONFIG_DIR':  str(config_dir),
        'CLAUDE_PLUGIN_ROOT': str(plugin_root),
        'HOME':               str(tmp_path),
        'YAS_NO_TTY':         '1',
    }
    args = ['--uninstall'] if request.param == 'uninstall' else []
    return config_dir, args, env


def test_settings_write_keeps_only_newest_two_backups(prune_env):
    config_dir, args, env = prune_env
    _seed_backups(config_dir, OLD_BACKUPS + FOREIGN_BACKUPS)
    result = run_install(*args, env_extra=env)
    assert result.returncode == 0, result.stderr
    kept = _yas_backups(config_dir)
    assert kept == [OLD_BACKUPS[-1], kept[-1]]
    assert '/old/statusline_command.py' in (config_dir / kept[-1]).read_text()
    assert 'Removed 4 old settings.json backup(s)' in result.stdout
    assert all((config_dir / name).exists() for name in FOREIGN_BACKUPS)


def test_settings_write_with_one_old_backup_removes_nothing(prune_env):
    config_dir, args, env = prune_env
    _seed_backups(config_dir, OLD_BACKUPS[:1])
    result = run_install(*args, env_extra=env)
    assert result.returncode == 0, result.stderr
    assert len(_yas_backups(config_dir)) == 2
    assert 'old settings.json backup' not in result.stdout


def test_dry_run_removes_no_backups(prune_env):
    config_dir, args, env = prune_env
    _seed_backups(config_dir, OLD_BACKUPS)
    result = run_install(*args, '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert _yas_backups(config_dir) == list(OLD_BACKUPS)


# ---------------------------------------------------------------------------
# Task 7.4 — uninstall reports it would remove the .uv dir (dry-run, hermetic)
# ---------------------------------------------------------------------------

def test_uninstall_dry_run_reports_uv_dir_removal(uninstall_env, tmp_path):
    config_dir, env = uninstall_env
    plugin_root = tmp_path / 'plugin_root'
    uv_dir = plugin_root / '.uv'
    uv_dir.mkdir(parents=True)
    (uv_dir / 'uv').write_text('# fake bootstrapped uv\n')
    env = {**env, 'CLAUDE_PLUGIN_ROOT': str(plugin_root)}
    result = run_install('--uninstall', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'Would remove bootstrapped uv dir' in result.stdout
    assert str(uv_dir) in result.stdout
    # Dry-run leaves the dir in place.
    assert uv_dir.exists()


def test_uninstall_removes_uv_dir(uninstall_env, tmp_path):
    config_dir, env = uninstall_env
    plugin_root = tmp_path / 'plugin_root'
    uv_dir = plugin_root / '.uv'
    uv_dir.mkdir(parents=True)
    (uv_dir / 'uv').write_text('# fake bootstrapped uv\n')
    env = {**env, 'CLAUDE_PLUGIN_ROOT': str(plugin_root)}
    result = run_install('--uninstall', env_extra=env)
    assert result.returncode == 0, result.stderr
    assert 'Removed bootstrapped uv dir' in result.stdout
    assert not uv_dir.exists()


# ---------------------------------------------------------------------------
# Interactive installer — Python version policy + TTY gating
#
# NOTE: the live interactive TTY render path is NOT CI-testable (no terminal).
# These tests exercise the non-interactive / --dry-run branches only. --dry-run
# is treated as non-interactive by install.sh (a non-mutating preview never
# prompts), so even on a developer's real terminal these stay deterministic.
# ---------------------------------------------------------------------------

def test_dry_run_default_provisions_3_13(wire_env):
    """Task 10.1 — the non-interactive default provisions the stable 3.13."""
    config_dir, plugin_root, env = wire_env
    result = run_install('--wire-only', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    combined = result.stdout + result.stderr
    assert 'CPython 3.13' in combined
    assert 'private uv-managed 3.13' in combined
    # The default must NOT silently provision the prerelease 3.15. (The preflight
    # line legitimately reports the *system* Python version, which may itself be
    # 3.15 on some machines — only the provisioning messages must avoid it.)
    assert 'uv-managed 3.15' not in combined
    assert 'CPython 3.15' not in combined


def test_yas_no_tty_forces_non_interactive(wire_env):
    """Task 10.2 — YAS_NO_TTY=1 issues no prompts, writes no yas.toml, completes."""
    config_dir, plugin_root, env = wire_env
    env = {**env, 'YAS_NO_TTY': '1'}
    result = run_install('--wire-only', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    # No prompt text leaked, and no yas.toml was written under the config dir.
    assert 'Use Python 3.15' not in (result.stdout + result.stderr)
    assert not (config_dir / 'yas.toml').exists()


def test_yas_python_3_15_overrides_version(wire_env):
    """Task 10.3 — YAS_PYTHON=3.15 overrides the dry-run preview version."""
    config_dir, plugin_root, env = wire_env
    env = {**env, 'YAS_PYTHON': '3.15'}
    result = run_install('--wire-only', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    combined = result.stdout + result.stderr
    assert 'CPython 3.15' in combined
    assert 'private uv-managed 3.15' in combined


def test_reconfigure_non_interactive_errors_cleanly(wire_env):
    """Task 10.4 — --reconfigure with no TTY errors out without touching plugins.

    Reconfigure has no useful non-interactive behaviour, so it must error rather
    than silently doing nothing — and must never attempt marketplace/plugin mgmt.
    """
    config_dir, plugin_root, env = wire_env
    env = {**env, 'YAS_NO_TTY': '1'}
    result = run_install('--reconfigure', env_extra=env)
    assert result.returncode != 0
    combined = (result.stdout + result.stderr).lower()
    assert 'interactive' in combined
    # No plugin management attempted.
    assert 'marketplace' not in combined
    assert 'installing yas plugin' not in combined
    assert 'updating yas plugin' not in combined
    # Reconfigure writes no yas.toml when it cannot run.
    assert not (config_dir / 'yas.toml').exists()


def _source_build_yas_toml() -> str:
    """Extract the build_yas_toml bash function body from install.sh.

    The live interactive wizard cannot be driven in CI (no tty), so we exercise
    the pure template builder directly by sourcing just this function.
    """
    lines = INSTALL_SH.read_text().splitlines()
    out: list[str] = []
    capturing = False
    for line in lines:
        if line.startswith('build_yas_toml() {'):
            capturing = True
        if capturing:
            out.append(line)
            if line == '}':
                break
    assert out and out[-1] == '}', 'build_yas_toml not found in install.sh'
    return '\n'.join(out)


def _source_bash_func(name: str) -> str:
    """Extract a single top-level bash function body (by its `name() {` opener
    and matching bare `}` closer) from install.sh, for hermetic unit tests of
    pure logic that the live installer can't otherwise be driven through in CI."""
    lines = INSTALL_SH.read_text().splitlines()
    out: list[str] = []
    capturing = False
    for line in lines:
        if line.startswith(f'{name}() {{'):
            capturing = True
        if capturing:
            out.append(line)
            if line == '}':
                break
    assert out and out[-1] == '}', f'{name} not found in install.sh'
    return '\n'.join(out)


def _run_fold_legacy_theme(tmp_path: Path, existing_toml: str | None, legacy_theme: str) -> Path:
    """Source fold_legacy_theme with minimal stand-ins for its dependencies
    (fail(), the C_* color vars, DRY_RUN, PYTHON_BIN) and run it against a
    scratch CLAUDE_CONFIG_DIR. Returns the resulting yas.toml path."""
    config_dir = tmp_path / 'claude_config'
    config_dir.mkdir()
    (config_dir / 'statusline-theme').write_text(legacy_theme + '\n')
    toml_path = config_dir / 'yas.toml'
    if existing_toml is not None:
        toml_path.write_text(existing_toml)

    func = _source_bash_func('fold_legacy_theme')
    script = f'''
fail() {{ printf 'FAIL: %s\\n' "$*" >&2; return 1; }}
C_DIM=''
C_GREEN=''
C_RESET=''
DRY_RUN=0
CLAUDE_CONFIG_DIR="{config_dir}"
PYTHON_BIN="{sys.executable}"
{func}
fold_legacy_theme
'''
    result = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return toml_path


def test_fold_legacy_theme_inserts_into_existing_appearance_table(tmp_path: Path):
    """F1(a) — folding into a yas.toml that already has an [appearance] table
    (but no theme=) must insert the theme line inside that table, not append
    a second [appearance] header (which tomllib rejects as a duplicate table)."""
    tomllib = pytest.importorskip('tomllib')
    toml_path = _run_fold_legacy_theme(
        tmp_path,
        existing_toml='[appearance]\nglyphs = "nerd"\n\n[layout]\nmax_width = 200\n',
        legacy_theme='dracula',
    )
    text = toml_path.read_text()
    assert text.count('[appearance]') == 1
    data = tomllib.loads(text)
    assert data['appearance']['theme'] == 'dracula'
    assert data['appearance']['glyphs'] == 'nerd'
    assert data['layout']['max_width'] == 200


def test_fold_legacy_theme_appends_stanza_when_no_appearance_table(tmp_path: Path):
    tomllib = pytest.importorskip('tomllib')
    toml_path = _run_fold_legacy_theme(
        tmp_path,
        existing_toml='[layout]\nmax_width = 200\n',
        legacy_theme='dracula',
    )
    text = toml_path.read_text()
    assert text.count('[appearance]') == 1
    data = tomllib.loads(text)
    assert data['appearance']['theme'] == 'dracula'
    assert data['layout']['max_width'] == 200


def test_fold_legacy_theme_creates_new_file_when_none_exists(tmp_path: Path):
    tomllib = pytest.importorskip('tomllib')
    toml_path = _run_fold_legacy_theme(tmp_path, existing_toml=None, legacy_theme='dracula')
    data = tomllib.loads(toml_path.read_text())
    assert data['appearance']['theme'] == 'dracula'


def test_build_yas_toml_carries_four_values_and_parses():
    """Task 10.5 — the generated yas.toml carries the four chosen values and is
    valid TOML (parsed with tomllib)."""
    # tomllib is stdlib only on 3.11+; the project supports 3.10, so import it
    # lazily and skip there rather than breaking collection for the whole module.
    tomllib = pytest.importorskip('tomllib')
    func = _source_build_yas_toml()
    script = f'{func}\nbuild_yas_toml "ascii" "true" "dracula" "500000"\n'
    result = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    data = tomllib.loads(result.stdout)
    assert data['appearance']['glyphs']['mode'] == 'ascii'
    assert data['layout']['labels'] is True
    assert data['appearance']['theme'] == 'dracula'
    assert data['tokens']['soft_limit'] == 500000


# ---------------------------------------------------------------------------
# ANSI colorization — gating + alignment safety
#
# The installer emits 16-color SGR for its messages, gated on:
#   color ON iff (stdout is a tty AND NO_COLOR unset AND TERM != dumb)
#               OR YAS_FORCE_COLOR=1   — and NO_COLOR set always wins (off).
#
# Under pytest stdout is captured (not a tty) and the suite never sets
# YAS_FORCE_COLOR, so color is OFF by default and every plain-text assertion
# above still holds. The tests below force color on the message paths (the
# "YAS!" logo is interactive-only and unreachable from these non-tty paths) and
# prove (a) the gate and (b) that color wrapping never splits a phrase.
# ---------------------------------------------------------------------------

def test_no_color_when_piped_by_default(uninstall_env):
    """Captured (non-tty) output with no YAS_FORCE_COLOR carries no ESC byte."""
    config_dir, env = uninstall_env
    result = run_install('--uninstall', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    combined = result.stdout + result.stderr
    assert '\x1b' not in combined


def test_no_color_respects_NO_COLOR_env(uninstall_env):
    """NO_COLOR wins even when YAS_FORCE_COLOR=1 is also set — output stays plain."""
    config_dir, env = uninstall_env
    env = {**env, 'YAS_FORCE_COLOR': '1', 'NO_COLOR': '1'}
    result = run_install('--uninstall', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    combined = result.stdout + result.stderr
    assert '\x1b' not in combined


def test_force_color_emits_ansi(uninstall_env):
    """YAS_FORCE_COLOR=1 emits an ESC byte on a message path, phrase intact."""
    config_dir, env = uninstall_env
    env = {**env, 'YAS_FORCE_COLOR': '1'}
    result = run_install('--uninstall', '--dry-run', env_extra=env)
    assert result.returncode == 0, result.stderr
    combined = result.stdout + result.stderr
    assert '\x1b' in combined
    # Color wrapping must not split the phrase apart.
    assert 'Would remove statusLine' in result.stdout


def test_force_color_failure_is_red(wire_env):
    """A forced-color failure path emits the red SGR code, error phrase intact.

    --reconfigure with no TTY is the most deterministic/hermetic failure path:
    it errors before any plugin/marketplace work and needs no claude/curl/uv.
    """
    config_dir, plugin_root, env = wire_env
    env = {**env, 'YAS_NO_TTY': '1', 'YAS_FORCE_COLOR': '1'}
    result = run_install('--reconfigure', env_extra=env)
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert '\x1b[31m' in combined
    # The error message survives color wrapping.
    assert 'interactive' in combined.lower()


def test_existing_phrases_survive_under_force_color(uninstall_env):
    """Existing dry-run substrings remain verbatim under YAS_FORCE_COLOR=1.

    Proves SGR escapes wrap whole messages and are never interleaved into the
    phrases the rest of the suite relies on. Covers both an uninstall dry-run
    phrase and a wire-only dry-run phrase (built in a sibling dir so the two
    runs stay hermetically separate).
    """
    config_dir, env = uninstall_env

    # Uninstall dry-run phrase.
    un_env = {**env, 'YAS_FORCE_COLOR': '1'}
    un_result = run_install('--uninstall', '--dry-run', env_extra=un_env)
    assert un_result.returncode == 0, un_result.stderr
    assert 'Would remove statusLine' in un_result.stdout

    # Wire-only dry-run phrase (default 3.13). Build a fresh plugin root + a
    # distinct config dir under the same tmp tree to avoid clobbering above.
    home        = Path(env['HOME'])
    wire_config = home / 'wire_config'
    wire_config.mkdir()
    plugin_root = home / 'wire_plugin_root'
    (plugin_root / 'claude').mkdir(parents=True)
    (plugin_root / 'claude' / 'statusline_command.py').write_text('# fake renderer\n')
    wire_env_extra = {
        'CLAUDE_CONFIG_DIR':  str(wire_config),
        'CLAUDE_PLUGIN_ROOT': str(plugin_root),
        'HOME':               str(home),
        'YAS_FORCE_COLOR':    '1',
    }
    wire_result = run_install('--wire-only', '--dry-run', env_extra=wire_env_extra)
    assert wire_result.returncode == 0, wire_result.stderr
    combined = wire_result.stdout + wire_result.stderr
    assert 'private uv-managed 3.13' in combined
    # Color codes must never inject the prerelease version into the default path.
    # NB: a bare `'3.15' not in combined` is a false-positive trap — the preflight
    # line prints the *patch* version too (e.g. "CPython 3.13.15 found"), and the
    # substring "3.15" sits right inside "3.13.15". Assert on the delimited
    # selection phrases instead, matching the pattern used above (~line 459-460).
    assert 'private uv-managed 3.15' not in combined
    assert 'CPython 3.15' not in combined


_OLD_TOML = '''[appearance]
theme = "nord"

[shell_commands]
git = "git status"

[shell_commands.extra]
x = 1

[agents]
tree_max_height = 5
finished_linger_seconds = 30
resource_usage = true

[layout]
max_width = 200
'''


def _run_migrate_removed_keys(tmp_path: Path, toml: str, runs: int = 1) -> list[str]:
    config_dir = tmp_path / 'claude_config'
    config_dir.mkdir()
    toml_path = config_dir / 'yas.toml'
    toml_path.write_text(toml)
    func = _source_bash_func('migrate_removed_keys')
    script = f'''
fail() {{ printf 'FAIL: %s\\n' "$*" >&2; return 1; }}
C_DIM=''; C_GREEN=''; C_RESET=''; DRY_RUN=0
CLAUDE_CONFIG_DIR="{config_dir}"
PYTHON_BIN="{sys.executable}"
{func}
migrate_removed_keys
'''
    snapshots = []
    for _ in range(runs):
        result = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        snapshots.append(toml_path.read_text())
    return snapshots


def test_migrate_removed_keys_comments_out_and_stays_valid(tmp_path: Path):
    tomllib = pytest.importorskip('tomllib')
    first, second = _run_migrate_removed_keys(tmp_path, _OLD_TOML, runs=2)
    data = tomllib.loads(first)
    assert 'shell_commands' not in data
    assert data['agents'] == {'tree_max_height': 5}
    assert data['layout']['max_width'] == 200
    assert '# [shell_commands]' in first
    assert '# [shell_commands.extra]' in first
    assert '# git = "git status"' in first
    assert '# finished_linger_seconds = 30' in first
    assert '# resource_usage = true' in first
    assert 'renamed to finished_display_seconds' in first
    assert first.count('# yas:') == 4
    assert 'resource_usage now takes cpu/memory/elapsed strings' in first
    assert second == first


def test_migrate_removed_keys_adjacent_keys_each_get_own_note(tmp_path: Path):
    tomllib = pytest.importorskip('tomllib')
    src = '[agents]\nfinished_linger_seconds = 30\nresource_usage = true\ntree_max_height = 4\n'
    out, again = _run_migrate_removed_keys(tmp_path, src, runs=2)
    lines = out.splitlines()
    i = lines.index('# finished_linger_seconds = 30')
    assert lines[i - 1].startswith('# yas: finished_linger_seconds renamed')
    assert lines[i + 1].startswith('# yas: resource_usage now takes cpu/memory/elapsed strings')
    assert lines[i + 2] == '# resource_usage = true'
    assert tomllib.loads(out)['agents'] == {'tree_max_height': 4}
    assert again == out


def test_migrate_removed_keys_old_resource_usage_table(tmp_path: Path):
    tomllib = pytest.importorskip('tomllib')
    src = '[agents]\ntree_max_height = 3\n\n[agents.resource_usage]\nenabled = true\ncpu = true\n\n[layout]\nmax_width = 100\n'
    out, again = _run_migrate_removed_keys(tmp_path, src, runs=2)
    data = tomllib.loads(out)
    assert data['agents'] == {'tree_max_height': 3}
    assert '# [agents.resource_usage]' in out
    assert '# enabled = true' in out
    assert data['layout']['max_width'] == 100
    assert again == out


def test_migrate_removed_keys_old_inline_and_dotted(tmp_path: Path):
    tomllib = pytest.importorskip('tomllib')
    src = 'shell_commands.a = "x"\n\n[agents]\nresource_usage = { enabled = true }\n'
    (out,) = _run_migrate_removed_keys(tmp_path, src)
    data = tomllib.loads(out)
    assert 'shell_commands' not in data
    assert data['agents'] == {}
    assert '# resource_usage = { enabled = true }' in out


@pytest.mark.parametrize('src', [
    '[agents]\ntree_max_height = 5\nfinished_display_seconds = 30\n'
    'resource_usage = { cpu = "average", memory = "current", elapsed = "enabled" }\n',
    '[agents]\ntree_max_height = 5\n\n[agents.resource_usage]\n'
    'cpu = "current"\nmemory = "disabled"\nelapsed = "enabled"\n',
])
def test_migrate_removed_keys_leaves_valid_config_untouched(tmp_path: Path, src: str):
    (out,) = _run_migrate_removed_keys(tmp_path, src)
    assert out == src


_FULL_WIDTH_LINE = (
    'full_width = false  # added by the yas installer: '
    'full_width now defaults to true, which ignores max_width\n'
)


def _run_migrate_full_width(
    tmp_path: Path,
    toml: str | None,
    runs:     int         = 1,
    dry_run:  bool        = False,
    settings: dict | None = None,
) -> tuple[Path, str]:
    config_dir = tmp_path / 'claude_config'
    config_dir.mkdir()
    toml_path = config_dir / 'yas.toml'
    if toml is not None:
        toml_path.write_bytes(toml.encode())
    if settings is not None:
        (config_dir / 'settings.json').write_text(json.dumps(settings))
    funcs = '\n'.join(
        _source_bash_func(name)
        for name in ('json_py', 'find_python', '_full_width_py', 'migrate_full_width')
    )
    script = f'''
set -euo pipefail
fail() {{ printf '%s\\n' "$*"; }}
C_DIM=''; C_GREEN=''; C_RESET=''; DRY_RUN={int(dry_run)}
CLAUDE_CONFIG_DIR="{config_dir}"
PYTHON_BIN="{sys.executable}"
{funcs}
migrate_full_width
'''
    output = ''
    for _ in range(runs):
        result = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        output += result.stdout
    return toml_path, output


@pytest.mark.parametrize(('src', 'expected'), [
    pytest.param(
        '# mine\n[layout]\nmax_width = 200   # wide\njustify = "left"\n\n[tokens]\n',
        '# mine\n[layout]\nmax_width = 200   # wide\n' + _FULL_WIDTH_LINE + 'justify = "left"\n\n[tokens]\n',
        id = 'table',
    ),
    pytest.param(
        'layout.max_width = 100\n',
        'layout.max_width = 100\nlayout.' + _FULL_WIDTH_LINE,
        id = 'dotted',
    ),
    pytest.param(
        '[layout]\r\n  max_width = 100\r\n\r\n',
        '[layout]\r\n  max_width = 100\r\n  ' + _FULL_WIDTH_LINE[:-1] + '\r\n\r\n',
        id = 'crlf-indented',
    ),
    pytest.param(
        '[layout]\nmax_width = 100',
        '[layout]\nmax_width = 100\n' + _FULL_WIDTH_LINE[:-1],
        id = 'no-trailing-newline',
    ),
    pytest.param(
        '[other]\nmax_width = 1\n[layout]\nmax_width = 100\n',
        '[other]\nmax_width = 1\n[layout]\nmax_width = 100\n' + _FULL_WIDTH_LINE,
        id = 'same-key-in-earlier-table',
    ),
])
def test_migrate_full_width_adds_line_and_preserves_other_bytes(tmp_path: Path, src: str, expected: str):
    tomllib = pytest.importorskip('tomllib')

    toml_path, _ = _run_migrate_full_width(tmp_path, src, runs=2)

    assert toml_path.read_bytes() == expected.encode()
    assert tomllib.loads(toml_path.read_text())['layout']['full_width'] is False


@pytest.mark.parametrize('src', [
    '[layout]\nmax_width = 100\nfull_width = true\n',
    '[layout]\nfull_width = false\nmax_width = 100\n',
    'layout.max_width = 100\nlayout.full_width = true\n',
    '[layout]\njustify = "left"\n',
    '[layout]\n# max_width = 100\n',
    '[other]\nmax_width = 100\n',
    '[layout]\nmax_width = \n',
])
def test_migrate_full_width_leaves_config_untouched(tmp_path: Path, src: str):
    toml_path, output = _run_migrate_full_width(tmp_path, src)

    assert toml_path.read_text() == src
    assert output == ''


def test_migrate_full_width_inline_table_asks_for_manual_edit(tmp_path: Path):
    pytest.importorskip('tomllib')
    src = 'layout = { max_width = 100 }\n'

    toml_path, output = _run_migrate_full_width(tmp_path, src)

    assert toml_path.read_text() == src
    assert 'by hand' in output


def test_migrate_full_width_dry_run_writes_nothing(tmp_path: Path):
    pytest.importorskip('tomllib')
    src = '[layout]\nmax_width = 100\n'

    toml_path, output = _run_migrate_full_width(tmp_path, src, dry_run=True)

    assert toml_path.read_text() == src
    assert 'Would add full_width = false' in output
    assert list(toml_path.parent.iterdir()) == [toml_path]


def test_migrate_full_width_without_config_file_does_nothing(tmp_path: Path):
    toml_path, output = _run_migrate_full_width(tmp_path, None)

    assert not toml_path.exists()
    assert output == ''


@pytest.mark.parametrize(('env', 'warns'), [
    ({'YAS_MAX_WIDTH': '120'}, True),
    ({'YAS_MAX_WIDTH': '120', 'YAS_FULL_WIDTH': '0'}, False),
    ({}, False),
])
def test_migrate_full_width_warns_on_env_max_width(tmp_path: Path, env: dict, warns: bool):
    settings = {'env': env}

    toml_path, output = _run_migrate_full_width(tmp_path, None, settings=settings)

    assert ('YAS_MAX_WIDTH' in output) is warns
    assert json.loads((toml_path.parent / 'settings.json').read_text()) == settings


@pytest.mark.parametrize(('flags', 'migrated'), [
    ((), True),
    (('--dry-run',), False),
])
def test_wire_only_runs_full_width_migration(wire_env, flags: tuple[str, ...], migrated: bool):
    pytest.importorskip('tomllib')
    config_dir, _, env = wire_env
    toml_path = config_dir / 'yas.toml'
    toml_path.write_text('[layout]\nmax_width = 100\n')

    result = run_install('--wire-only', *flags, env_extra=env)

    assert result.returncode == 0, result.stderr
    assert ('full_width = false' in toml_path.read_text()) is migrated
    assert 'full_width = false' in result.stdout


_NO_TERMINAL_NOTICE = 'No terminal found — using defaults.\n'


def _run_without_terminal(env_extra: dict, *args: str) -> subprocess.CompletedProcess:
    '''Run install.sh in a new session, which has no controlling terminal.'''
    env = {**os.environ, **env_extra}
    for name in ('YAS_NO_TTY', 'YAS_PYTHON'):
        env.pop(name, None)
    return subprocess.run(
        ['bash', str(INSTALL_SH), *args],
        env               = env,
        stdin             = subprocess.DEVNULL,
        capture_output    = True,
        text              = True,
        start_new_session = True,
    )


@pytest.mark.parametrize(('toml', 'expected'), [
    pytest.param(None, None, id='no-config'),
    pytest.param(
        '# mine\n[appearance]\ntheme = "nord"\n',
        '# mine\n[appearance]\ntheme = "nord"\n',
        id = 'kept',
    ),
    pytest.param(
        '[layout]\nmax_width = 100\n',
        '[layout]\nmax_width = 100\n' + _FULL_WIDTH_LINE,
        id = 'migrated',
    ),
])
def test_no_terminal_uses_defaults(wire_env, toml: str | None, expected: str | None):
    pytest.importorskip('tomllib')
    config_dir, _, env = wire_env
    toml_path = config_dir / 'yas.toml'
    if toml is not None:
        toml_path.write_bytes(toml.encode())

    result = _run_without_terminal(env, '--wire-only')

    assert result.returncode == 0, result.stderr
    assert result.stderr.count(_NO_TERMINAL_NOTICE) == 1
    assert '/dev/tty' not in result.stdout + result.stderr
    assert 'Use Python 3.15' not in result.stdout + result.stderr
    assert 'Configuration' not in result.stdout
    assert (toml_path.read_bytes().decode() if toml_path.exists() else None) == expected


def test_no_terminal_defaults_to_python_3_13(wire_env):
    _, _, env = wire_env

    result = _run_without_terminal(env, '--wire-only', '--dry-run')

    assert result.returncode == 0, result.stderr
    assert result.stderr.count(_NO_TERMINAL_NOTICE) == 1
    assert '/dev/tty' not in result.stderr
    assert 'CPython 3.13' in result.stdout + result.stderr


def test_no_terminal_reconfigure_errors_without_notice(wire_env):
    _, _, env = wire_env

    result = _run_without_terminal(env, '--reconfigure')

    assert result.returncode != 0
    assert 'requires an interactive terminal' in result.stdout
    assert _NO_TERMINAL_NOTICE not in result.stderr
    assert '/dev/tty' not in result.stdout + result.stderr


_THRESHOLDS_LINE = '# converted by the yas installer: thresholds are now token counts, not percentages of soft_limit\n'


def _run_migrate_thresholds(tmp_path: Path, toml: str | None, runs: int = 1, dry_run: bool = False) -> tuple[Path, str]:
    config_dir = tmp_path / 'claude_config'
    config_dir.mkdir()
    toml_path = config_dir / 'yas.toml'
    if toml is not None:
        toml_path.write_bytes(toml.encode())
    funcs = '\n'.join(
        _source_bash_func(name)
        for name in ('find_python', '_context_thresholds_py', 'migrate_context_thresholds')
    )
    script = f'''
set -euo pipefail
fail() {{ printf '%s\\n' "$*"; }}
C_DIM=''; C_GREEN=''; C_RESET=''; DRY_RUN={int(dry_run)}
CLAUDE_CONFIG_DIR="{config_dir}"
PYTHON_BIN="{sys.executable}"
{funcs}
migrate_context_thresholds
'''
    output = ''
    for _ in range(runs):
        result = subprocess.run(
            ['bash', '-c', script], capture_output=True, text=True, stdin=subprocess.DEVNULL, start_new_session=True,
        )
        assert result.returncode == 0, result.stderr
        output += result.stdout
    return toml_path, output


@pytest.mark.parametrize(('src', 'expected'), [
    pytest.param(
        '# mine\n[context]\nstate = true\nthresholds = [25, 50, 70, 90]   # pct\n\n[tokens]\n',
        '# mine\n[context]\nstate = true\n' + _THRESHOLDS_LINE
        + 'thresholds = [37500, 75000, 105000, 135000]   # pct\n\n[tokens]\n',
        id = 'default-soft-limit',
    ),
    pytest.param(
        '[tokens]\nsoft_limit = 200_000\n[context]\nthresholds=[10,20,30,99]\n',
        '[tokens]\nsoft_limit = 200_000\n[context]\n' + _THRESHOLDS_LINE + 'thresholds=[20000,40000,60000,198000]\n',
        id = 'custom-soft-limit',
    ),
    pytest.param(
        'context.thresholds = [25, 50, 70, 90]',
        _THRESHOLDS_LINE + 'context.thresholds = [37500, 75000, 105000, 135000]',
        id = 'dotted-no-trailing-newline',
    ),
    pytest.param(
        '[context]\r\n  thresholds = [ # low ]\r\n    25, # a 1\r\n    50,\r\n    70,\r\n    90,\r\n  ]\r\n',
        '[context]\r\n  ' + _THRESHOLDS_LINE[:-1] + '\r\n  thresholds = [ # low ]\r\n    37500, # a 1\r\n'
        '    75000,\r\n    105000,\r\n    135000,\r\n  ]\r\n',
        id = 'multiline-crlf-comments',
    ),
    pytest.param(
        '[other]\nthresholds = [1, 2, 3, 4]\n[context]\nthresholds = [25, 50, 70, 90]\n',
        '[other]\nthresholds = [1, 2, 3, 4]\n[context]\n' + _THRESHOLDS_LINE
        + 'thresholds = [37500, 75000, 105000, 135000]\n',
        id = 'same-key-in-earlier-table',
    ),
])
def test_migrate_thresholds_converts_once_and_preserves_other_bytes(tmp_path: Path, src: str, expected: str):
    toml_path, output = _run_migrate_thresholds(tmp_path, src, runs=2)

    assert toml_path.read_bytes() == expected.encode()
    assert output.count('Converted') == 1


@pytest.mark.parametrize('src', [
    '[context]\n# thresholds = [25, 50, 70, 90]\n',
    '[context]\nthresholds = [25, 50, 70]\n',
    '[context]\nthresholds = [25, 70, 50, 90]\n',
    '[context]\nthresholds = [0, 50, 70, 90]\n',
    '[context]\nthresholds = [25.0, 50, 70, 90]\n',
    '[context]\nthresholds = "25,50,70,90"\n',
    '[context]\nthresholds = [25, 50, 70, 100]\n',
    '[context]\nthresholds = [75000, 100000, 150000, 180000]\n',
    '[tokens]\nsoft_limit = 100\n[context]\nthresholds = [25, 50, 70, 90]\n',
    '[tokens]\nsoft_limit = 3\n[context]\nthresholds = [25, 50, 70, 90]\n',
    '[other]\nthresholds = [25, 50, 70, 90]\n',
    '[context]\nthresholds = \n',
])
def test_migrate_thresholds_leaves_config_untouched(tmp_path: Path, src: str):
    toml_path, output = _run_migrate_thresholds(tmp_path, src)

    assert toml_path.read_text() == src
    assert output == ''


def test_migrate_thresholds_inline_table_asks_for_manual_edit(tmp_path: Path):
    src = 'context = { thresholds = [25, 50, 70, 90] }\n'

    toml_path, output = _run_migrate_thresholds(tmp_path, src)

    assert toml_path.read_text() == src
    assert 'by hand' in output


def test_migrate_thresholds_dry_run_writes_nothing(tmp_path: Path):
    src = '[context]\nthresholds = [25, 50, 70, 90]\n'

    toml_path, output = _run_migrate_thresholds(tmp_path, src, dry_run=True)

    assert toml_path.read_text() == src
    assert 'Would convert' in output


def test_migrate_thresholds_without_config_file_does_nothing(tmp_path: Path):
    toml_path, output = _run_migrate_thresholds(tmp_path, None)

    assert not toml_path.exists()
    assert output == ''
