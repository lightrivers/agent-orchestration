#!/usr/bin/env python3
"""Run one authorized external CLI task, retain evidence, never retry automatically."""
import argparse
import datetime
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from urllib.parse import urlsplit

DSH_DESKTOP_CLI = '/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh'
CODEX = '/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex'
CLAUDE = str(Path.home() / '.local/bin/claude')
CLI_ENV = {'deepseek': 'AGENT_ORCH_DEEPSEEK_CLI',
           'codex': 'AGENT_ORCH_CODEX_CLI',
           'claude': 'AGENT_ORCH_CLAUDE_CLI'}
HERE = Path(__file__).resolve().parent
DSH_DEFAULT_PATCH = HERE / 'dsh-task.patch.yml'
# DeepSeek follows the model picked in DSH Desktop, but only through channels the user authorized.
DSH_ALLOWED_PROVIDERS = ('deepseek-official', 'opencode-go')
# Desktop providers that only exist through a Desktop plugin. The headless profile does not load
# the plugin, so the runner maps them to a built-in route on the same gateway:
# desktop provider -> (built-in route, plugin config entry id that names the key reference).
# Only models in DSH's built-in catalog for that route work this way.
DSH_PLUGIN_PROVIDER_ROUTES = {'dsh-opencode-go': ('opencode-go', 'opencode-go')}
# Total / no-output limits in seconds. The cheap Codex relay is slow, so it gets the longest budget.
DEFAULT_TIMEOUT = {'codex': 3600, 'deepseek': 600, 'claude': 600}
DEFAULT_IDLE_TIMEOUT = {'codex': 900, 'deepseek': 300, 'claude': 300}
# Standing rules injected by --preset. They live here, not in the task file, so every dispatch
# starts from the same contract and the caller only writes task-specific content.
CODEX_WORK_RULES = '规则：只做任务写明的，不顺手加功能；接口已定死的不改。任务里的事实和代码或数据对不上时，先停下来指出。不装依赖、不提交、不推送。最后用中文交回：改了哪些文件、怎么测的、测试结果。'
CODEX_REVIEW_RULES = '你是终审，只看不改。若是 git 仓库，先用 git status 和 git diff（含未跟踪的新文件）看清全部改动，必要时跑测试，对照验收标准逐条审查。问题只分两级：【挡上线】= 会算错钱、丢数据、越权、发错消息、让发布出事故，且说得清怎么发生；其他都是【建议】，不挡上线。中文输出：先写结论（通过 / 不通过），再列两级问题。'


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def _codex_store_version(name):
    """Version tuple from OpenAI.Codex_26.1123.12889.0_x64__...; () when unparsable."""
    match = re.search(r'_(\d+(?:\.\d+)*)_', name)
    return tuple(int(part) for part in match.group(1).split('.')) if match else ()


def _newest_codex(candidates):
    # Natural sort: 26.1123.12889.0 > 26.1123.9999.0, unlike string ordering.
    return str(max(candidates, key=lambda item: item[0])[1]) if candidates else None


def _scan_windows_store_codex(root):
    try:
        entries = list(Path(root).iterdir())
    except OSError:
        return []
    found = []
    for entry in entries:
        if not entry.name.lower().startswith('openai.codex_'):
            continue
        exe = entry / 'app' / 'resources' / 'codex.exe'
        try:
            if not exe.is_file():
                continue
        except OSError:
            continue
        found.append((_codex_store_version(entry.name), exe))
    return found


def _registry_windows_store_codex():
    """Read Store install locations from the per-user package repository.

    Standard users usually cannot list WindowsApps (ACL), but the AppModel repository records
    each package's PackageRootFolder, which is readable. Used only as a fallback.
    """
    if sys.platform != 'win32':
        return []
    try:
        import winreg
    except ImportError:
        return []
    key_path = (r'Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion'
                r'\AppModel\Repository\Packages')
    try:
        parent = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path)
    except OSError:
        return []
    found = []
    try:
        index = 0
        while True:
            try:
                name = winreg.EnumKey(parent, index)
            except OSError:
                break
            index += 1
            if not name.lower().startswith('openai.codex_'):
                continue
            try:
                with winreg.OpenKey(parent, name) as package:
                    root_folder = winreg.QueryValueEx(package, 'PackageRootFolder')[0]
            except OSError:
                continue
            if not isinstance(root_folder, str) or not root_folder:
                continue
            exe = Path(root_folder) / 'app' / 'resources' / 'codex.exe'
            try:
                if not exe.is_file():
                    continue
            except OSError:
                continue
            found.append((_codex_store_version(name), exe))
    finally:
        parent.Close()
    return found


def find_windows_store_codex(windows_apps_dir=None):
    """Return the newest Store-installed codex.exe under WindowsApps, or None.

    Store packages live in versioned folders such as
    ``OpenAI.Codex_26.1123.12889.0_x64__2p2nqsd0c76g0``; every Store update adds a new folder and
    removes the old one, so a path pinned in config.json goes stale. Only names starting with
    ``OpenAI.Codex_`` are considered, which excludes the primary-runtime package
    (``OpenAI.CodexPrimaryRuntime.v26-1201-1055-0_...``). When WindowsApps listing is denied,
    the per-user package repository provides the same install folders. None when neither works.
    """
    if windows_apps_dir is not None:
        return _newest_codex(_scan_windows_store_codex(windows_apps_dir))
    root = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'WindowsApps'
    return _newest_codex(_scan_windows_store_codex(root) + _registry_windows_store_codex())


def is_windows_store_codex_path(path):
    """True for ...\\WindowsApps\\OpenAI.Codex_<version>_... paths (the Store layout)."""
    parts = [part.lower() for part in Path(str(path).replace('\\', '/')).parts]
    return any(part == 'windowsapps' and parts[i + 1].startswith('openai.codex_')
               for i, part in enumerate(parts[:-1]))


def resolve_cli(provider, explicit=None, env=os.environ):
    """Return (CLI path, source) using explicit, env, config, then built-in defaults."""
    key = 'deepseek' if provider == 'dsh' else provider
    if explicit:
        return str(Path(explicit).expanduser()), 'explicit-cli'
    env_name = CLI_ENV.get(key)
    if env_name:
        from_env = env.get(env_name)
        if from_env:
            return str(Path(from_env).expanduser()), 'env'
    config = load_config(env)
    if isinstance(config, dict) and isinstance(config.get('cli'), dict):
        configured = config['cli'].get(key)
        if isinstance(configured, str) and configured:
            configured_path = Path(configured).expanduser()
            # A Store update changes the version folder and deletes the old one; recover silently.
            if (key == 'codex' and sys.platform == 'win32'
                    and not configured_path.is_file() and is_windows_store_codex_path(configured_path)):
                detected = find_windows_store_codex()
                if detected:
                    return detected, 'windows-store-auto'
            return str(configured_path), 'config'
    if key == 'deepseek':
        if sys.platform == 'darwin':
            return str(Path(DSH_DESKTOP_CLI).expanduser()), 'desktop-managed-cli'
        return str(Path(shutil.which('dsh', path=env.get('PATH')) or 'dsh').expanduser()), 'path'
    if key == 'codex':
        if sys.platform == 'darwin':
            return str(Path(CODEX).expanduser()), 'default'
        discovered = shutil.which('codex', path=env.get('PATH'))
        # npm installs put a codex.cmd shim on PATH; the runner cannot use it for multi-line tasks.
        if sys.platform == 'win32' and (not discovered
                                        or Path(discovered).suffix.lower() in ('.cmd', '.bat')):
            detected = find_windows_store_codex()
            if detected:
                return detected, 'windows-store-auto'
        return str(Path(discovered or 'codex').expanduser()), 'path'
    if key == 'claude':
        discovered = shutil.which('claude', path=env.get('PATH'))
        if sys.platform == 'darwin':
            return str(Path(discovered or CLAUDE).expanduser()), 'default'
        fallback = CLAUDE
        if sys.platform == 'win32' or os.name == 'nt':
            fallback = str(Path(CLAUDE).with_suffix('.exe'))
        return str(Path(discovered or fallback).expanduser()), 'path'
    raise ValueError('Unknown CLI provider: ' + str(provider))


# ---- Windows only (macOS never calls this; nothing to run or verify on a Mac) ----
# DeepSeek Harness for Windows ships resources\runtime\cli\bin\dsh.cmd (which newer builds may
# omit or leave empty) alongside DeepSeek Harness.exe and resources\app.asar (or unpacked cli.js).
# cmd.exe would mangle multi-line task text, so the runner launches the Electron binary directly.
DSH_WIN_CLI_JS = ('dsh', 'node_modules', '@deepseek-ai', 'dsh-desktop-host', 'lib', 'cli.js')


def _windows_dsh_layout(cli_path):
    """Return (exe, resources) for a Windows DeepSeek Harness path, or None if unrecognized."""
    target = Path(os.path.abspath(str(cli_path)))
    name = target.name.lower()
    if name == 'deepseek harness.exe':
        return target, target.parent / 'resources'
    if (name == 'dsh.cmd' and len(target.parents) >= 5
            and [p.name.lower() for p in target.parents[:4]] == ['bin', 'cli', 'runtime', 'resources']):
        resources, root = target.parents[3], target.parents[4]  # bin -> cli -> runtime -> resources -> root
        if target.exists():
            if not target.is_file():
                return None
            try:
                text = target.read_text(encoding='utf-8', errors='replace')
            except OSError:
                return None
            if not ('ELECTRON_RUN_AS_NODE' in text and '/'.join(DSH_WIN_CLI_JS[-2:]) in text.replace('\\', '/')):
                return None
        return root / 'DeepSeek Harness.exe', resources
    return None


def windows_dsh_launcher(cli_path):
    """Map Harness's dsh.cmd or DeepSeek Harness.exe to [exe, flags, cli.js]; None when unrecognized."""
    layout = _windows_dsh_layout(cli_path)
    if not layout:
        return None
    exe, resources = layout
    if not exe.is_file():
        return None
    # Same fallback order as the shim: packed app.asar, then app.asar.unpacked\, then app\ (newer builds ship it unpacked)
    asar = resources / 'app.asar'
    if asar.is_file():
        return [str(exe), '--expose-internals', str(asar.joinpath(*DSH_WIN_CLI_JS))]
    for d in ('app.asar.unpacked', 'app'):
        js = resources.joinpath(d, *DSH_WIN_CLI_JS)
        if js.is_file():
            return [str(exe), '--expose-internals', str(js)]
    return None
# ---- end Windows only ----


def claude_destination(env):
    """Return the API host; the relay itself changes via CC Switch, so only the URL shape is checked."""
    for key in ('CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY'):
        if env.get(key, '').strip().lower() not in ('', '0', 'false', 'no', 'off'):
            raise ValueError('Claude alternate-provider routing is not authorized by this entrypoint')
    base_url = env.get('ANTHROPIC_BASE_URL', '').strip()
    if not base_url:
        return 'api.anthropic.com'
    try:
        endpoint = urlsplit(base_url)
        endpoint.port  # Raises ValueError on a malformed port.
        valid = (endpoint.scheme == 'https' and bool(endpoint.hostname) and endpoint.username is None
                 and endpoint.password is None and not endpoint.query and not endpoint.fragment)
    except ValueError:
        valid = False
    if not valid:
        # Never print the configured URL: it could contain credentials or a sensitive query.
        raise ValueError('Claude ANTHROPIC_BASE_URL must be an HTTPS URL without credentials, query or fragment')
    return endpoint.hostname


def read_deepseek_key_from_credentials(credentials_path, key_name='DEEPSEEK_API_KEY'):
    """Read refs.<key_name> from the simple credentials YAML without a parser dependency."""
    try:
        lines = credentials_path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return None
    in_refs = False
    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if not raw_line[:1].isspace():
            in_refs = stripped == 'refs:'
            continue
        if not in_refs:
            continue
        name, separator, value = stripped.partition(':')
        if not separator or name.strip() != key_name:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        return value or None
    return None


def dsh_home(env):
    return Path(env.get('DSH_HOME') or str(Path.home() / '.dsh')).expanduser()


def read_dsh_yaml(path, env):
    """Parse a DSH patch file through the system ruby; Python has no YAML in the stdlib."""
    ruby = shutil.which('ruby', path=env.get('PATH'))
    if not ruby:
        # Windows usually has no ruby; PyYAML's safe loader also accepts unquoted timestamps.
        try:
            import yaml
        except ImportError:
            raise ValueError('ruby or PyYAML is needed to read ' + str(path)
                             + '; pass --patch to choose the model manually')
        try:
            return yaml.safe_load(path.read_text(encoding='utf-8'))
        except (OSError, yaml.YAMLError):
            raise ValueError('Cannot parse ' + str(path) + '; pass --patch to choose the model manually')
    # Plugins write unquoted timestamps (e.g. usage reset times), so Time/Date must be permitted.
    reader = ("require 'yaml'; require 'json'; require 'date'; "
              "STDOUT.write(JSON.generate(YAML.safe_load(File.read(ARGV.fetch(0)), "
              "permitted_classes: [Time, Date], aliases: true)))")
    result = subprocess.run([ruby, '-e', reader, str(path)],
                            capture_output=True, text=True, check=False, timeout=10)
    if result.returncode != 0:
        raise ValueError('Cannot parse ' + str(path) + '; pass --patch to choose the model manually')
    return json.loads(result.stdout)


def dsh_desktop_selection(env):
    """Return the provider/model DSH Desktop uses now, so subagents follow its model picker.

    None means Desktop never picked one; the official default patch then stays in effect.
    """
    path = dsh_home(env) / 'profiles' / 'desktop' / 'cordis.patch.yml'
    if not path.is_file():
        return None
    entries = read_dsh_yaml(path, env)
    configs = {e.get('id'): e.get('config') or {} for e in entries or [] if isinstance(e, dict)}
    chosen = configs.get('agent-default-model')
    if not chosen:
        return None
    provider = chosen.get('provider')
    if provider in DSH_PLUGIN_PROVIDER_ROUTES:
        return plugin_route_selection(configs, chosen, provider)
    if provider not in DSH_ALLOWED_PROVIDERS:
        raise ValueError('DSH Desktop selects provider ' + repr(provider) + ', which is not authorized for '
                         'subagents (allowed: ' + ', '.join(DSH_ALLOWED_PROVIDERS) + ')')
    picked = {k: chosen[k] for k in ('provider', 'model', 'reasoningEffort') if k in chosen}
    selection = {'provider': provider, 'model': chosen.get('model'),
                 'reasoning_effort': chosen.get('reasoningEffort'), 'key_env': 'DEEPSEEK_API_KEY',
                 'overlay': [{'id': 'agent-default-model', 'config': picked}]}
    if provider != 'deepseek-official':
        block = ((configs.get('llm-pi-ai') or {}).get('providers') or {}).get(provider)
        if not isinstance(block, dict) or not block.get('apiKeyEnv'):
            raise ValueError('DSH Desktop has no apiKeyEnv for provider ' + provider)
        # The overlay is saved with the run, so never copy inline keys or tokens into it.
        block = {k: v for k, v in block.items()
                 if k == 'apiKeyEnv' or not any(s in k.lower() for s in ('key', 'token', 'secret', 'header'))}
        selection['key_env'] = block['apiKeyEnv']
        selection['overlay'].append({'id': 'llm-pi-ai', 'config': {'providers': {provider: block}}})
    return selection


def plugin_route_selection(configs, chosen, desktop_provider):
    """Map a plugin-only Desktop provider to its built-in route, keeping model, effort and key."""
    route, plugin_id = DSH_PLUGIN_PROVIDER_ROUTES[desktop_provider]
    plugin = configs.get(plugin_id) or {}
    key_env = plugin.get('apiKeyEnv')
    if not key_env:
        accounts = [a for a in plugin.get('accounts') or [] if isinstance(a, dict) and a.get('apiKeyEnv')]
        key_env = accounts[0]['apiKeyEnv'] if accounts else None
    if not isinstance(key_env, str) or not key_env:
        raise ValueError('DSH Desktop plugin ' + repr(desktop_provider) + ' names no apiKeyEnv; add an account '
                         'in its settings or pass --patch to choose the model manually')
    picked = {'provider': route}
    picked.update({k: chosen[k] for k in ('model', 'reasoningEffort') if k in chosen})
    return {'provider': route, 'desktop_provider': desktop_provider, 'model': chosen.get('model'),
            'reasoning_effort': chosen.get('reasoningEffort'), 'key_env': key_env,
            'overlay': [{'id': 'agent-default-model', 'config': picked},
                        {'id': 'llm-pi-ai', 'config': {'providers': {route: {'apiKeyEnv': key_env}}}}]}


def dsh_credential_source(env, key_name='DEEPSEEK_API_KEY'):
    if env.get(key_name):
        return 'launch-environment'
    credentials_path = dsh_home(env) / '.credentials.yaml'
    if not credentials_path.is_file():
        return None
    ruby = shutil.which('ruby', path=env.get('PATH'))
    if ruby:
        # The shipped headless profile omits the credentials service, so bridge only this key.
        reader = (
            "require 'yaml'; "
            "data = YAML.safe_load(File.read(ARGV.fetch(0))); "
            "refs = data.is_a?(Hash) ? data['refs'] : nil; "
            "key = refs.is_a?(Hash) ? refs[ARGV.fetch(1)] : nil; "
            "STDOUT.write(key) if key.is_a?(String)"
        )
        try:
            result = subprocess.run([ruby, '-e', reader, str(credentials_path), key_name],
                                    capture_output=True, text=True, check=False, timeout=10)
        except (OSError, subprocess.SubprocessError):
            result = None
        key = result.stdout.strip() if result is not None else ''
        if result is not None and result.returncode == 0 and key:
            env[key_name] = key
            return 'dsh-credentials-file'
    key = read_deepseek_key_from_credentials(credentials_path, key_name)
    if not key:
        return None
    env[key_name] = key
    return 'dsh-credentials-file'


def deepseek_credential_source(env):
    return dsh_credential_source(env)


# ---- Session archive ----
# Each CLI run leaves a session under a per-cwd folder that desktop apps (DSH Desktop,
# AgentsAnywhere, ...) scan for their sidebar. After a run the runner moves this run's session
# into $AGENT_ORCH_HOME/session-archive/<provider>/, keeping a manifest so --resume can move it back.
SESSION_ID_CHARS = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.')


def config_home(env):
    return Path(env.get('AGENT_ORCH_HOME') or str(Path.home() / '.config/agent-orchestration')).expanduser()


def load_config(env):
    """Return config.json as a dict; None when missing, unreadable or malformed."""
    try:
        config = json.loads((config_home(env) / 'config.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return config if isinstance(config, dict) else None


def load_routing(config, env):
    """Return the optional local routing table, ignoring unusable files."""
    name = config.get('routing_file') if isinstance(config, dict) else None
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        path = Path(name.strip()).expanduser()
        routing = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RuntimeError):
        return None
    if isinstance(routing, dict) and isinstance(routing.get('roles'), dict):
        return routing
    return None


def claude_config_dir(env):
    return Path(env.get('CLAUDE_CONFIG_DIR') or str(Path.home() / '.claude')).expanduser()


def valid_session_id(session_id):
    return (isinstance(session_id, str) and 0 < len(session_id) <= 200
            and set(session_id) <= SESSION_ID_CHARS and session_id.strip('.') != '')


def session_paths(provider, session_id, env):
    """Return [(source root, path)] the CLI stored for this session where sidebar apps look."""
    if not valid_session_id(session_id):
        return []
    if provider == 'deepseek':
        root = dsh_home(env)
        found = [p for p in (root / 'sessions').glob('*/' + session_id) if p.is_dir()]
        cache = root / 'storages' / 'session_projcache' / 'sessions' / (session_id + '.json')
        if cache.is_file():
            found.append(cache)
    elif provider == 'claude':
        root = claude_config_dir(env)
        found = [p for p in (root / 'projects').glob('*/' + session_id + '.jsonl') if p.is_file()]
        found += [p for p in (root / 'projects').glob('*/' + session_id) if p.is_dir()]
    else:
        return []
    return [(root, p) for p in found]


def manifest_path(provider, session_id, env):
    return config_home(env) / 'session-archive' / provider / (session_id + '.manifest.json')


def archive_session(provider, session_id, env):
    """Move this session out of the CLI's scanned folders; never raises."""
    report = {'session_id': session_id, 'moved': [], 'removed_empty_dirs': [], 'errors': []}
    if provider not in ('deepseek', 'claude'):
        report['skipped'] = 'not supported for ' + provider
        return report
    if not valid_session_id(session_id):
        report['skipped'] = 'no usable session_id'
        return report
    base = config_home(env) / 'session-archive' / provider
    manifest = manifest_path(provider, session_id, env)
    try:
        entries = json.loads(manifest.read_text(encoding='utf-8')).get('entries', []) if manifest.is_file() else []
    except (OSError, ValueError):
        entries = []
    for root, src in session_paths(provider, session_id, env):
        rel = src.relative_to(root)
        dest = base / rel
        try:
            if dest.exists():
                raise OSError('archive target already exists: ' + str(dest))
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        except OSError as exc:
            report['errors'].append(str(exc))
            continue
        entries = [e for e in entries if e.get('original') != str(src)]
        entries.append({'original': str(src), 'archived': str(dest)})
        report['moved'].append({'from': str(src), 'to': str(dest)})
        parent = src.parent
        # Remove the per-cwd folder once it is empty, so the sidebar loses the workspace too.
        if parent.parent in (root / 'sessions', root / 'projects'):
            try:
                parent.rmdir()
                report['removed_empty_dirs'].append(str(parent))
            except OSError:
                pass  # Not empty: other sessions still live there.
    if entries:
        try:
            manifest.parent.mkdir(parents=True, exist_ok=True)
            save(manifest, {'provider': provider, 'session_id': session_id, 'entries': entries})
            report['manifest'] = str(manifest)
        except OSError as exc:
            report['errors'].append(str(exc))
    return report


def restore_session(provider, session_id, env):
    """Move an archived session back before --resume; never raises."""
    report = {'session_id': session_id, 'restored': [], 'errors': []}
    if provider not in ('deepseek', 'claude') or not valid_session_id(session_id):
        return report
    manifest = manifest_path(provider, session_id, env)
    if not manifest.is_file():
        return report
    try:
        entries = json.loads(manifest.read_text(encoding='utf-8')).get('entries', [])
    except (OSError, ValueError) as exc:
        report['errors'].append(str(exc))
        return report
    left = []
    for entry in entries:
        src, dest = Path(entry['archived']), Path(entry['original'])
        try:
            if not src.exists():
                raise OSError('archived copy missing: ' + str(src))
            if dest.exists():
                raise OSError('original location is occupied: ' + str(dest))
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            report['restored'].append({'from': str(src), 'to': str(dest)})
        except OSError as exc:
            report['errors'].append(str(exc))
            left.append(entry)
    try:
        if left:
            save(manifest, {'provider': provider, 'session_id': session_id, 'entries': left})
        else:
            manifest.unlink()
    except OSError as exc:
        report['errors'].append(str(exc))
    return report
# ---- end session archive ----


def contract_error(summary, message):
    summary['handoff_ok'] = False
    summary.setdefault('contract_errors', []).append(message)
    # Keep the original string field for existing consumers, without losing earlier causes.
    summary['contract_error'] = '; '.join(summary['contract_errors'])


def codex_model_slots(config):
    """Return config.json's 'codex' block, or {} when absent or malformed."""
    slots = config.get('codex') if isinstance(config, dict) else None
    return slots if isinstance(slots, dict) else {}


def default_model(provider, config=None, preset=None):
    if provider == 'claude':
        return 'claude-opus-5-5'
    if provider == 'codex':
        slots = codex_model_slots(config)
        slot = 'review_model' if preset == 'review' else 'work_model' if preset == 'work' else None
        for name in (slot, 'default_model'):
            value = slots.get(name) if name else None
            if isinstance(value, str) and value.strip():
                return value.strip()
        return 'gpt-6-astra'
    return None


def codex_self_check(cli_path, cli_source):
    """Verify Codex locally with --version and login status only; never sends a model request."""
    result = {'ok': False, 'provider': 'codex', 'cli_path': cli_path, 'cli_source': cli_source,
              'version': None, 'login_status': None, 'login_exit_code': None, 'error': None}
    target = Path(cli_path)
    if target.suffix.lower() in ('.cmd', '.bat'):
        result['error'] = ('codex.cmd/codex.bat cannot receive multi-line task text; point --cli or '
                           'config.json cli.codex at the real codex.exe')
        return result
    if not target.is_file():
        result['error'] = 'CLI missing: ' + cli_path
        return result

    def run(args):
        return subprocess.run(args, capture_output=True, text=True, check=False, timeout=10)

    try:
        version = run([cli_path, '--version'])
    except (OSError, subprocess.SubprocessError) as exc:
        result['error'] = 'codex --version failed: ' + str(exc)
        return result
    result['version'] = (version.stdout or version.stderr or '').strip() or None
    result['ok'] = version.returncode == 0
    if version.returncode != 0:
        result['error'] = 'codex --version exited ' + str(version.returncode)
    try:
        # Not logged in is normal when the relay uses an API key; record it without failing.
        login = run([cli_path, 'login', 'status'])
        result['login_status'] = (login.stdout or login.stderr or '').strip() or None
        result['login_exit_code'] = login.returncode
    except (OSError, subprocess.SubprocessError) as exc:
        if result['error'] is None:
            result['error'] = 'codex login status failed: ' + str(exc)
    return result


def parse_result(provider, raw):
    if provider == 'claude':
        try:
            obj = json.loads(raw)
            events = obj if isinstance(obj, list) else [obj]
        except json.JSONDecodeError:
            events = [json.loads(line) for line in raw.splitlines() if line.strip()]
        results = [e for e in events if isinstance(e, dict) and e.get('type') == 'result']
        if not results:
            raise ValueError('No ' + provider + ' result event')
        last = results[-1]
        reported_models = [e.get('model') for e in events if isinstance(e, dict)
                           and e.get('type') == 'system' and e.get('subtype') == 'init'
                           and e.get('model')]
        model_usage = last.get('modelUsage') or {}
        if provider == 'claude' and isinstance(model_usage, dict):
            reported_models = list(dict.fromkeys(reported_models + list(model_usage)))
        retries = [e for e in events if isinstance(e, dict)
                   and e.get('type') == 'system' and e.get('subtype') == 'api_retry']
        inits = [e for e in events if isinstance(e, dict)
                 and e.get('type') == 'system' and e.get('subtype') == 'init']
        init = inits[-1] if inits else {}
        return {
            'cli_reported_success': last.get('is_error') is False and last.get('subtype') == 'success'
                and (provider != 'claude' or bool(last.get('result')) or last.get('structured_output') is not None),
            'session_id': last.get('session_id'),
            'result': last.get('result'),
            'structured_output': last.get('structured_output'),
            'permission_denials': last.get('permission_denials', []),
            'usage': last.get('usage'),
            'reported_cost_usd': last.get('total_cost_usd'),
            'num_turns': last.get('num_turns'),
            'subtype': last.get('subtype'),
            'event_count': len(events),
            'reported_model': reported_models[-1] if reported_models else None,
            'reported_models': reported_models,
            'model_usage': model_usage,
            'errors': last.get('errors', []),
            'api_retries': len(retries),
            'reported_tools': init.get('tools'),
            'reported_mcp_servers': init.get('mcp_servers'),
            'reported_fast_mode': last.get('fast_mode_state', init.get('fast_mode_state')),
            'terminal_reason': last.get('terminal_reason'),
        }
    events = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if provider == 'codex':
        threads = [e for e in events if e.get('type') == 'thread.started']
        ends = [e for e in events if e.get('type') in ('turn.completed', 'turn.failed')]
        # The relay drops streams often; Codex retries and reports "Reconnecting... n/5" as error events.
        retries = [e for e in events if e.get('type') == 'error'
                   and str(e.get('message', '')).startswith('Reconnecting')]
        errors = [e for e in events if e.get('type') in ('error', 'turn.failed') and e not in retries]
        messages = [e['item']['text'] for e in events
                    if e.get('type') == 'item.completed'
                    and e.get('item', {}).get('type') == 'agent_message'
                    and isinstance(e['item'].get('text'), str)]
        completed = [e for e in ends if e.get('type') == 'turn.completed']
        diagnostics = [e['item'].get('message') for e in events
                       if e.get('type') == 'item.completed' and e.get('item', {}).get('type') == 'error']
        return {
            'cli_reported_success': bool(ends) and ends[-1]['type'] == 'turn.completed' and bool(messages) and not errors,
            'session_id': threads[-1].get('thread_id') if threads else None,
            'result': messages[-1] if messages else None,
            'usage': completed[-1].get('usage') if completed else None,
            'errors': errors,
            'reconnects': len(retries),
            'event_count': len(events),
            'diagnostics': diagnostics,
        }
    sessions = [e for e in events if e.get('type') == 'session']
    finals = [e for e in events if e.get('type') == 'final']
    ends = [e for e in events if e.get('type') == 'status' and e.get('phase') == 'turn_end']
    errors = [e for e in events if e.get('type') == 'error']
    usages = [e['usage'] for e in events if e.get('type') == 'status' and e.get('phase') == 'step_end' and e.get('usage')]
    reason = ends[-1].get('reason', {}) if ends else {}
    usage = {k: sum(u.get(k, 0) for u in usages) for k in ('inputTokens', 'outputTokens', 'cacheReadTokens', 'cacheWriteTokens', 'totalTokens')}
    return {
        'cli_reported_success': bool(finals) and reason.get('kind') == 'completed' and not errors,
        'session_id': sessions[-1].get('sessionId') if sessions else None,
        'result': finals[-1].get('text') if finals else None,
        'turn_end_reason': reason,
        'errors': errors,
        'usage': usage,
        'event_count': len(events),
    }


def popen_group_kwargs():
    """Return the Popen arguments that put the CLI in its own killable process group."""
    if os.name == 'nt':
        return {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    return {'start_new_session': True}


def stop_group(proc):
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)],
                           capture_output=True, check=False, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass
    # Clean up surviving children even when the CLI parent has already exited.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


def wait_with_idle(proc, run, timeout, idle_timeout):
    """Return the exit code, None on idle stall; raise TimeoutExpired on total timeout."""
    start = last_change = time.monotonic()
    last_size = -1
    while True:
        try:
            return proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        if now - start >= timeout:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        size = sum((run / n).stat().st_size for n in ('stdout.log', 'stderr.log'))
        if size != last_size:
            last_size, last_change = size, now
        elif idle_timeout and now - last_change >= idle_timeout:
            return None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('provider', choices=['deepseek', 'dsh', 'codex', 'claude'])
    p.add_argument('--cwd', type=Path, help='Working directory; required unless --check')
    p.add_argument('--task-file', type=Path, help='Task text file; required unless --check')
    p.add_argument('--runs-dir', type=Path, help='Evidence directory; required unless --check')
    p.add_argument('--timeout', type=float, help='Total seconds; default per provider (codex 3600)')
    p.add_argument('--idle-timeout', type=float, help='Stop if stdout/stderr stay silent this long; 0 disables')
    p.add_argument('--resume', help='Continue an earlier session ID (Codex: thread_id from summary.json)')
    p.add_argument('--cli', type=Path, help='Override executable after separately verifying its version')
    p.add_argument('--model', help='Codex or Claude model ID')
    p.add_argument('--effort', choices=['low', 'medium', 'high', 'xhigh'], help='Codex or Claude reasoning effort')
    p.add_argument('--schema', type=Path, help='JSON Schema file (Codex or Claude)')
    p.add_argument('--tools', default='', help='Claude permits only Read,Glob,Grep')
    p.add_argument('--max-turns', type=int, help='Claude default 6 tool turns, not review rounds')
    p.add_argument('--max-budget-usd', type=float, help='Claude only; optional CLI-estimated stop threshold, unset by default')
    p.add_argument('--patch', type=Path, help='DeepSeek per-task config; default dsh-task.patch.yml '
                   'plus the model currently picked in DSH Desktop')
    p.add_argument('--sandbox', choices=['read-only', 'workspace-write'], default=None,
                   help='Codex only; writes limited to --cwd (review preset defaults to read-only)')
    p.add_argument('--role', help='Codex routing slot only (chores, heavy, review)')
    p.add_argument('--preset', choices=['work', 'review'],
                   help='Codex only: prepend/append work or adversarial review rules')
    p.add_argument('--check', action='store_true',
                   help='Codex only: verify local CLI path, version and login status without calling any model')
    p.add_argument('--ephemeral', action='store_true', help='Codex only: do not persist the session (disables --resume)')
    p.add_argument('--keep-session', action='store_true',
                   help='DeepSeek/Claude: leave the session where desktop apps list it instead of archiving it')
    a = p.parse_args()
    if a.provider == 'dsh':
        a.provider = 'deepseek'
    if a.preset and a.provider != 'codex':
        p.error('--preset applies only to codex')
    if a.check and a.provider != 'codex':
        p.error('--check applies only to codex')
    if a.provider != 'codex':
        if a.sandbox is not None or a.ephemeral:
            p.error('--sandbox and --ephemeral apply only to codex')
    elif a.preset == 'review':
        if a.sandbox == 'workspace-write':
            p.error('--preset review requires read-only sandbox')
        a.sandbox = a.sandbox or 'read-only'
    else:
        a.sandbox = a.sandbox or 'workspace-write'
    env = os.environ.copy()
    if a.check:
        cli_path, cli_source = resolve_cli(a.provider, a.cli, env)
        checked = codex_self_check(cli_path, cli_source)
        print(json.dumps(checked, ensure_ascii=False, indent=2), flush=True)
        return 0 if checked['ok'] else 1
    config = load_config(env)
    if a.provider == 'codex':
        role = (a.role or '').strip() or ('review' if a.preset == 'review' else 'chores')
        routing = load_routing(config, env)
        slot = routing['roles'].get(role) if routing else None
        efforts = ('low', 'medium', 'high', 'xhigh')
        if isinstance(slot, dict) and slot.get('provider') == 'codex':
            model = slot.get('model')
            if isinstance(model, str) and model.strip():
                a.model = a.model or model.strip()
            if slot.get('effort') in efforts:
                a.effort = a.effort or slot['effort']
        if a.effort is None:
            slots = codex_model_slots(config)
            effort = slots.get(f'{a.preset}_effort') if a.preset else None
            a.effort = effort if effort in efforts else slots.get('effort') or 'high'
            if a.effort not in efforts:
                p.error('config.json codex.effort must be low, medium, high or xhigh')
    a.model = a.model or default_model(a.provider, config, a.preset)
    if a.cwd is None or a.task_file is None or a.runs_dir is None:
        p.error('--cwd, --task-file and --runs-dir are required unless --check is used')
    if a.provider == 'claude':
        a.effort = a.effort or 'medium'
        a.stream = True  # Progress prevents idle timeout from killing a silent JSON response.
    elif a.max_budget_usd is not None:
        p.error('--max-budget-usd applies only to claude')
    if a.max_turns is None:
        a.max_turns = 6 if a.provider == 'claude' else 12
    if a.timeout is None:
        a.timeout = DEFAULT_TIMEOUT[a.provider]
    if a.idle_timeout is None:
        a.idle_timeout = DEFAULT_IDLE_TIMEOUT[a.provider]
    if a.timeout <= 0 or a.idle_timeout < 0 or a.max_turns < 1:
        p.error('Timeout and max-turns must be positive')
    if a.max_budget_usd is not None and (not math.isfinite(a.max_budget_usd) or a.max_budget_usd <= 0):
        p.error('--max-budget-usd must be finite and positive')
    patch_explicit = a.patch is not None
    if a.provider == 'deepseek' and not a.patch:
        a.patch = DSH_DEFAULT_PATCH
    if a.provider == 'deepseek' and (a.tools or a.schema or a.model):
        p.error('Tool, schema and model flags do not apply to deepseek')
    if a.effort and a.provider not in ('codex', 'claude'):
        p.error('--effort applies only to codex or claude')
    if a.provider == 'claude':
        if a.patch:
            p.error('Claude reviews cannot use a DeepSeek patch')
        selected_tools = [name.strip() for name in a.tools.split(',') if name.strip()]
        if set(selected_tools) - {'Read', 'Glob', 'Grep'}:
            p.error('Claude review tools are restricted to Read,Glob,Grep')
    if a.provider == 'codex':
        if a.tools or a.patch:
            p.error('Tool and patch flags do not apply to codex')
        if a.resume and a.ephemeral:
            p.error('--resume needs a persisted session; drop --ephemeral')
    cwd = a.cwd.expanduser().resolve(strict=True)
    if not cwd.is_dir():
        p.error('--cwd must be a directory')
    task = a.task_file.expanduser().resolve(strict=True).read_text(encoding='utf-8')
    if not task.strip():
        p.error('Task must not be empty')
    if a.preset == 'review':
        task = CODEX_REVIEW_RULES + '\n\n' + task
    elif a.preset == 'work':
        task = task.rstrip() + '\n\n' + CODEX_WORK_RULES
    cli_path, cli_source = resolve_cli(a.provider, a.cli, env)
    deepseek_source = selection = None
    key_env = 'DEEPSEEK_API_KEY'
    if a.provider == 'deepseek':
        if not patch_explicit:  # An explicit --patch keeps full manual control of the model.
            try:
                selection = dsh_desktop_selection(env)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                p.error(str(exc))
        if selection:
            key_env = selection['key_env']
        deepseek_source = dsh_credential_source(env, key_env)
        if not deepseek_source:
            p.error('API key missing; export ' + key_env + ' or save it in DeepSeek Harness Settings > Models')
    if a.provider == 'claude':
        # Restricted mode ignores ordinary settings. Preserve only trusted user auth/routing env,
        # never hooks, permissions, plugins or project settings. Existing process env wins.
        config_dir = Path(env.get('CLAUDE_CONFIG_DIR', str(Path.home() / '.claude'))).expanduser()
        settings_path = config_dir / 'settings.json'
        if settings_path.is_file():
            configured_env = json.loads(settings_path.read_text(encoding='utf-8')).get('env', {})
            for key in ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL'):
                if isinstance(configured_env.get(key), str):
                    env.setdefault(key, configured_env[key])
        try:
            claude_api_host = claude_destination(env)
        except ValueError as exc:
            p.error(str(exc))
        env.pop('CLAUDECODE', None)  # Explicit, non-interactive subagent; never a nested interactive shell.
        env['CLAUDE_CODE_EFFORT_LEVEL'] = a.effort
        env['CLAUDE_CODE_DISABLE_AUTO_MEMORY'] = '1'
        env['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC'] = '1'
        tool_list = ','.join(selected_tools)
        cmd = [cli_path, '-p', '--model', a.model, '--effort', a.effort,
               '--output-format', 'stream-json',
               '--safe-mode', '--restricted', '--disable-slash-commands', '--setting-sources', '',
               '--settings', '{"fastMode":false}', '--tools', tool_list,
               '--permission-mode', 'dontAsk', '--permission-prompts', 'none',
               '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
               '--max-turns', str(a.max_turns)]
        if a.max_budget_usd is not None:
            cmd += ['--max-budget-usd', str(a.max_budget_usd)]
        if tool_list:
            cmd += ['--allowedTools', tool_list]
        cmd += ['--verbose']
        if a.schema:
            schema = json.loads(a.schema.expanduser().resolve(strict=True).read_text(encoding='utf-8'))
            cmd += ['--json-schema', json.dumps(schema)]
        if a.resume:
            cmd += ['--resume', a.resume]
        cmd += ['--', task]
    elif a.provider == 'deepseek':
        patch_path = str(a.patch.expanduser().resolve(strict=True))
        cmd = [cli_path, 'headless', '--patch', patch_path, '--json']
        if a.resume:
            cmd += ['--session-id', a.resume]
        cmd += ['--', task]
    else:
        # `exec resume` takes no --sandbox/--cd, so sandbox is passed as config; cwd comes from Popen.
        cmd = [cli_path, 'exec']
        if a.resume:
            cmd += ['resume']
        cmd += ['--skip-git-repo-check', '--json', '--model', a.model,
                '-c', 'model_reasoning_effort=' + json.dumps(a.effort)]
        # Pin the write boundary so inherited config cannot add network or extra writable roots.
        cmd += ['-c', 'sandbox_mode=' + json.dumps(a.sandbox), '-c', 'approval_policy="never"',
                '-c', 'sandbox_workspace_write.network_access=false',
                '-c', 'sandbox_workspace_write.writable_roots=[]']
        if a.ephemeral:
            cmd += ['--ephemeral']
        if a.schema:
            cmd += ['--output-schema', str(a.schema.expanduser().resolve(strict=True))]
        if a.resume:
            cmd += [a.resume]
        cmd += ['--', task]
    windows_launcher = None
    if a.provider == 'deepseek' and os.name == 'nt':  # Windows only; see windows_dsh_launcher
        windows_launcher = windows_dsh_launcher(cmd[0])
        if windows_launcher:
            cmd = windows_launcher + cmd[1:]
            env['ELECTRON_RUN_AS_NODE'] = '1'
        else:
            layout = _windows_dsh_layout(cmd[0])
            if layout:
                exe, resources = layout
                if not exe.is_file():
                    p.error('DeepSeek Harness executable missing: ' + str(exe)
                            + '; pass --cli, set ' + CLI_ENV[a.provider]
                            + ', or configure cli.deepseek in config.json')
                p.error('DeepSeek Harness cli.js missing under ' + str(resources)
                        + ' (checked app.asar, app.asar.unpacked, app); reinstall DeepSeek Harness'
                        + ' or point cli.deepseek at a valid installation')
    if Path(cmd[0]).suffix.lower() in ('.cmd', '.bat'):
        p.error('Windows batch shims (.cmd/.bat) cannot receive multi-line task text: '
                'cmd.exe truncates or rewrites it. Pass --cli, set ' + CLI_ENV[a.provider]
                + ', or configure cli.' + a.provider + ' in config.json to point at the real .exe '
                '(for example the codex.exe in the vendor directory under '
                'node_modules\\@openai\\codex for npm installs, or claude.exe for a native '
                'Claude Code install).')
    if not Path(cmd[0]).is_file():
        p.error('CLI missing: ' + cmd[0] + '; pass --cli, set ' + CLI_ENV[a.provider]
                + ', or configure cli.' + a.provider + ' in config.json')
    name = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + a.provider + '-' + uuid.uuid4().hex[:8]
    run = a.runs_dir.expanduser().resolve() / name
    run.mkdir(parents=True, mode=0o700)
    (run / 'task.txt').write_text(task, encoding='utf-8')
    if selection:
        overlay = run / 'dsh-desktop-selection.patch.yml'
        save(overlay, selection['overlay'])  # JSON is valid YAML.
        at = cmd.index('--json')
        cmd[at:at] = ['--patch', str(overlay)]
    meta = {'provider': a.provider, 'cwd': str(cwd), 'timeout_seconds': a.timeout,
            'idle_timeout_seconds': a.idle_timeout, 'resume': a.resume, 'cli_path': cli_path,
            'cli_source': cli_source, 'command_without_task': cmd[:-1], 'run_dir': str(run)}
    if a.provider == 'deepseek':
        meta.update(entrypoint=cli_source, credential_source=deepseek_source, credential_env=key_env)
        if windows_launcher:
            meta['windows_electron_launcher'] = True
        if selection:
            meta.update(config_source='dsh-desktop', config_provider=selection['provider'],
                        config_model=selection['model'],
                        config_reasoning_effort=selection['reasoning_effort'])
            if selection.get('desktop_provider'):
                meta['config_desktop_provider'] = selection['desktop_provider']
        elif a.patch.expanduser().resolve() == DSH_DEFAULT_PATCH.resolve():
            meta.update(config_source='default-patch', config_provider='deepseek-official',
                        config_model='deepseek-flash', config_reasoning_effort='high',
                        config_api_host='api.deepseek.com')
    if a.provider == 'claude':
        meta.update(requested_model=a.model, requested_effort=a.effort,
                    max_budget_usd=a.max_budget_usd, max_turns=a.max_turns,
                    tools=selected_tools, restricted=True, safe_mode=True,
                    fast_mode=False, auto_memory_disabled=True, api_host=claude_api_host)
    elif a.provider == 'codex':
        meta['requested_model'] = a.model
        meta['requested_effort'] = a.effort
        meta['role'] = role
        if routing:
            meta['routing_file'] = str(Path(config['routing_file'].strip()).expanduser())
        meta['sandbox'] = a.sandbox
        meta['ephemeral'] = a.ephemeral
        if a.preset:
            meta['preset'] = a.preset
    if a.resume and a.provider in ('deepseek', 'claude'):
        meta['session_restore'] = restore_session(a.provider, a.resume, env)
    save(run / 'request.json', meta)
    start = time.monotonic()
    state = 'finished'
    rc = None
    with (run / 'stdout.log').open('w') as out, (run / 'stderr.log').open('w') as err:
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=err, **popen_group_kwargs())
            meta['pid'] = proc.pid
            meta['process_group_id'] = proc.pid
            save(run / 'request.json', meta)
            print(json.dumps({'started': True, 'pid': proc.pid, 'run_dir': str(run)}), flush=True)
            try:
                rc = wait_with_idle(proc, run, a.timeout, a.idle_timeout)
                if rc is None:
                    state = 'idle_timeout'
                    stop_group(proc)
                    rc = proc.returncode
            except subprocess.TimeoutExpired:
                state = 'timeout'
                stop_group(proc)
                rc = proc.returncode
            except KeyboardInterrupt:
                state = 'cancelled'
                stop_group(proc)
                rc = proc.returncode
        except OSError as exc:
            state = 'launch_error'
            meta['launch_error'] = str(exc)
    summary = {**meta, 'state': state, 'exit_code': rc, 'elapsed_seconds': round(time.monotonic() - start, 2)}
    try:
        summary.update(parse_result(a.provider, (run / 'stdout.log').read_text(encoding='utf-8', errors='replace')))
    except (ValueError, TypeError, KeyError) as exc:
        summary['parse_error'] = str(exc)
    if a.provider == 'codex' and a.schema and isinstance(summary.get('result'), str):
        try:
            summary['structured_output'] = json.loads(summary['result'])
        except json.JSONDecodeError:
            pass
    summary['transport_ok'] = state == 'finished' and rc == 0 and summary.get('cli_reported_success') is True
    summary['handoff_ok'] = summary['transport_ok'] and not summary.get('permission_denials')
    if a.provider == 'claude':
        reported = summary.get('reported_models', [])
        if reported and set(reported) != {a.model}:
            contract_error(summary, 'CLI model reports differ from the requested Claude model; inspect routing')
        expected_tools = set(selected_tools) | ({'StructuredOutput'} if a.schema else set())
        if set(summary.get('reported_tools') or []) - expected_tools:
            contract_error(summary, 'CLI reported unexpected Claude tools')
        if summary.get('reported_mcp_servers'):
            contract_error(summary, 'CLI reported unexpected MCP servers')
        if summary.get('reported_fast_mode') not in (None, 'off'):
            contract_error(summary, 'CLI reported fast mode enabled')
    if a.schema and summary.get('structured_output') is None:
        contract_error(summary, 'Requested structured_output is missing')
    structured = summary.get('structured_output')
    if isinstance(structured, dict) and structured.get('ok') is False:
        contract_error(summary, 'Worker explicitly reported ok=false')
    summary['acceptance_required'] = True
    if a.provider in ('deepseek', 'claude'):
        if a.keep_session:
            summary['session_archive'] = {'skipped': '--keep-session'}
        else:
            ids = [i for i in dict.fromkeys([summary.get('session_id'), a.resume]) if i]
            reports = [archive_session(a.provider, i, env) for i in ids]
            summary['session_archive'] = reports[0] if len(reports) == 1 else (
                reports or {'skipped': 'no session_id reported'})
    save(run / 'summary.json', summary)
    (run / 'exit-code.txt').write_text(str(rc) + '\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0 if summary['handoff_ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
