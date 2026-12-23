"""Running Bash-tool shell commands of the current Claude Code session.

Claude runs each Bash-tool command as `<shell> -c 'source …/shell-snapshots/
snapshot-….sh … && eval '<cmd>' < /dev/null && pwd -P >| /tmp/claude-…-cwd'`
directly under the claude process. This module finds those processes, sums
cpu and memory over each subtree, and labels them background or foreground.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Collection, Iterable, TypedDict

from yas.constants import SHELL_FLIGHT_FOLD_VERSION, _sanitize, claude_sessions_dir, shell_cpu_cache_path
from yas.info import bash_inflight
from yas.info.parsecache import fold_file

if TYPE_CHECKING:
    from yas.config import ResourceUsageConfig
    from yas.info.parsecache import TranscriptCache

FIXTURE_ENV = 'YAS_SHELL_COMMANDS_FIXTURE'
CLAUDE_NAME = 'claude'
SHELL_NAMES = ('bash', 'zsh', 'sh')
PID_REUSE_TOLERANCE_S = 3.0
MAX_BG_COMMANDS = 200
MAX_WALK = 64
# Clients whose work runs elsewhere (a container, a remote host, a pod): the client process
# itself says nothing about the real cpu and memory. Maps the client name to the subcommands
# that run work there; ANY_SUBCOMMAND means every invocation counts.
ANY_SUBCOMMAND = ('*',)
_CONTAINER_SUBS = ('exec', 'run', 'compose', 'attach')
REMOTE_WORK_CLIENTS: dict[str, tuple[str, ...]] = {
    'docker':         _CONTAINER_SUBS,
    'podman':         _CONTAINER_SUBS,
    'nerdctl':        _CONTAINER_SUBS,
    'docker-compose': ANY_SUBCOMMAND,
    'ssh':            ANY_SUBCOMMAND,
    'kubectl':        ('exec', 'run', 'attach'),
}
# Global flags that take a separate value (`docker --context x exec`): the flag and its value are
# skipped when looking for the subcommand. `--flag=value` and `-Xvalue` are one token already.
_DOCKER_VALUE_FLAGS = frozenset((
    '--config', '-c', '--context', '-H', '--host', '-l', '--log-level',
    '--tlscacert', '--tlscert', '--tlskey',
))
CLIENT_VALUE_FLAGS: dict[str, frozenset[str]] = {
    'docker':  _DOCKER_VALUE_FLAGS,
    'podman':  frozenset((
        '-c', '--connection', '-H', '--host', '--url', '--identity', '--log-level', '--root',
        '--runroot', '--storage-driver', '--storage-opt', '--cgroup-manager', '--conmon',
        '--events-backend', '--hooks-dir', '--namespace', '--runtime', '--ssh', '--tmpdir',
    )),
    'nerdctl': frozenset((
        '-a', '--address', '-H', '--host', '-n', '--namespace', '--cgroup-manager', '--data-root',
        '--cni-path', '--cni-netconfpath', '--hosts-dir', '--snapshotter', '--storage-driver',
    )),
    'kubectl': frozenset((
        '-n', '--namespace', '--context', '--kubeconfig', '--cluster', '--user', '-s', '--server',
        '--token', '--as', '--as-group', '--certificate-authority', '--client-certificate',
        '--client-key', '--cache-dir', '--request-timeout', '--tls-server-name', '--username',
        '--password', '-v', '--v',
    )),
}
# Subcommand groups that prefix the real subcommand: `docker container exec`.
CLIENT_GROUPS: dict[str, tuple[str, ...]] = {
    'docker':  ('container',),
    'podman':  ('container',),
    'nerdctl': ('container',),
}
START_ATTACH_CLIENTS = ('docker', 'podman', 'nerdctl')  # `start -a` / `-i` stay attached to the container
START_ATTACH_FLAGS = ('a', 'i')
INFO_ONLY_FLAGS = ('-V', '-h')  # `ssh -V` / `ssh -h` run no remote work
GIT_SSH_SERVICES = ('git-upload-pack', 'git-receive-pack', 'git-upload-archive')
SSH_VALUE_FLAGS = frozenset('BbcDEeFIiJLlmOopQRSWw')  # ssh option letters that take a value
SSH_TUNNEL_FLAGS = frozenset('NW')  # no command, no session: a pure tunnel
OWNER_TIE_S = 1.0  # two owners' calls this close in time are indistinguishable
MAIN_AGENT_ID = '__main__'  # synthetic owner key for the main Claude session

# Anchored at the end: heredoc commands have no `< /dev/null` before `&& pwd -P`,
# and the command body may itself contain `< /dev/null` or `&& pwd -P`.
_EVAL_RE = re.compile(
    r'shell-snapshots/snapshot-.*?&&\s*eval\s+(?P<cmd>.*?)(?:\s*<\s*/dev/null)?\s*&&\s*pwd\s+-P\s*>\|\s*\S+\s*$',
    re.DOTALL,
)


@dataclass(frozen=True)
class ProcEntry:
    pid:       int
    ppid:      int
    rss_kb:    int
    cpu_s:     float
    elapsed_s: float
    argv:      str
    start_ticks: int | None = None  # /proc start time in clock ticks since boot (Linux only)


@dataclass(frozen=True)
class ShellCommand:
    pid:             int
    command:         str      # the full Bash-tool chain, used for ownership matching
    background:      bool
    elapsed_s:       float
    cpu_percent:     float | None
    rss_kb:          int
    display_command: str = ''  # the live process shown for the command
    live_command:    str = ''  # the live process / first command, regardless of display
    work_elsewhere:  bool = False  # the work runs in a container / on a remote host: cpu and mem of this command are unknown

    @property
    def shown_command(self) -> str:
        'Display text: the live process, else the full chain.'
        return self.display_command or self.command

    @property
    def preview_command(self) -> str:
        """Agent-row preview: the live process, else the first command in the chain.

        Rows describe current activity, so they never show the whole
        `&&`/`;`/`|` chain; the first command also covers an already-exited
        builtin such as `cd`.
        """
        return self.live_command or self.display_command or first_command(self.command)

    @property
    def line_text(self) -> str:
        'The live process text a background command line shows (no leading `cd`).'
        return strip_leading_cd(self.preview_command)


@dataclass(frozen=True)
class AgentUsage:
    """CPU, memory and longest elapsed time summed over one owner's processes.

    The totals cover every command, foreground and background. The shown
    `command` and its `command_count` cover foreground commands only: a
    background command has its own line under the agent. An owner with only
    background commands is `waiting` on them.
    """
    cpu_percent:   float | None
    rss_kb:        int
    elapsed_s:     float
    command:       str = ''    # display text of the longest-running command
    command_count: int = 0     # commands aggregated into this usage block
    thinking:      bool = False
    waiting:       bool = False
    unknown_resources: bool = False  # a command's work runs elsewhere: cpu and mem are unknown

    @classmethod
    def of(cls, commands: tuple[ShellCommand, ...]) -> AgentUsage:
        cpus = [c.cpu_percent for c in commands if c.cpu_percent is not None]
        longest = max(commands, key=lambda c: c.elapsed_s)
        foreground = [c for c in commands if not c.background]
        shown = max(foreground, key=lambda c: c.elapsed_s) if foreground else None
        return cls(
            cpu_percent   = sum(cpus) if cpus else None,
            rss_kb        = sum(c.rss_kb for c in commands),
            elapsed_s     = longest.elapsed_s,
            command       = shown.line_text if shown is not None else '',
            command_count = len(foreground),
            waiting       = shown is None,
            unknown_resources = any(c.work_elsewhere for c in commands),
        )

    @classmethod
    def thinking_for(cls, elapsed_s: float) -> AgentUsage:
        'A thinking agent: no process, so zero CPU and memory, and a thinking timer.'
        return cls(
            cpu_percent   = 0.0,
            rss_kb        = 0,
            elapsed_s     = max(0.0, elapsed_s),
            thinking      = True,
        )

    @classmethod
    def waiting_for(cls, elapsed_s: float) -> AgentUsage:
        'An agent blocked on a live child: no process of its own, so zero resources and a waiting timer.'
        return cls(
            cpu_percent   = 0.0,
            rss_kb        = 0,
            elapsed_s     = max(0.0, elapsed_s),
            waiting       = True,
        )


@dataclass(frozen=True)
class RunningShellCommands:
    commands: tuple[ShellCommand, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.commands)

    @property
    def count(self) -> int:
        return len(self.commands)

    @property
    def longest_elapsed_s(self) -> float:
        return max((c.elapsed_s for c in self.commands), default=0.0)

    @property
    def total_cpu_percent(self) -> float | None:
        vals = [c.cpu_percent for c in self.commands if c.cpu_percent is not None]
        return sum(vals) if vals else None

    @property
    def total_rss_kb(self) -> int:
        return sum(c.rss_kb for c in self.commands)

    @classmethod
    def from_session(
        cls,
        session_id: str,
        transcript_path: str | None,
        cfg: ResourceUsageConfig,
        now: float | None = None,
        table: list[ProcEntry] | None = None,
        self_pid: int | None = None,
        cache: TranscriptCache | None = None,
        session_inflight: Callable[[], Iterable[str]] | None = None,
    ) -> RunningShellCommands:
        try:
            return cls._gather(session_id, transcript_path, cfg, now, table, self_pid, cache, session_inflight)
        except Exception:
            return cls()

    @classmethod
    def _gather(
        cls,
        session_id: str,
        transcript_path: str | None,
        cfg: ResourceUsageConfig,
        now: float | None,
        table: list[ProcEntry] | None,
        self_pid: int | None,
        cache: TranscriptCache | None = None,
        session_inflight: Callable[[], Iterable[str]] | None = None,
    ) -> RunningShellCommands:
        now = time.time() if now is None else now
        if table is None:
            table = read_process_table()
        if self_pid is None:
            self_pid = fixture_self_pid() or os.getpid()

        by_pid = {e.pid: e for e in table}
        kids: dict[int, list[int]] = {}
        for e in table:
            kids.setdefault(e.ppid, []).append(e.pid)

        claude_pid = find_claude_pid(by_pid, self_pid)
        if claude_pid is None:
            return cls()

        found: list[tuple[ProcEntry, str, list[ProcEntry]]] = []
        for pid in kids.get(claude_pid, ()):
            entry = by_pid[pid]
            cmd = extract_command(entry.argv)
            if cmd is None:
                continue
            tree = subtree(pid, by_pid, kids)
            if any(t.pid == self_pid for t in tree):
                continue
            found.append((entry, cmd, tree))
        try:
            found.extend(related_shells(
                session_id, claude_pid, self_pid, by_pid, kids, transcript_path, cache, session_inflight,
            ))
        except Exception:
            pass  # best effort: the own process's commands are still reported
        if not found:
            return cls()

        mode = 'average' if cfg.cpu == 'average' else 'current'
        targets: list[tuple[ProcEntry, list[ProcEntry], str]] = []
        for entry, cmd, tree in found:
            current = select_current_process(tree, entry.pid)
            live = current.argv if current is not None else first_command(cmd)
            if current is not None:
                targets.append((current, subtree(current.pid, by_pid, kids), live))
            else:
                targets.append((entry, tree, live))
        cpus = cpu_percents(
            [(target, sum(t.cpu_s for t in stats_tree)) for target, stats_tree, _ in targets],
            mode, session_id, now,
        )
        out = []
        for (entry, cmd, tree), (target, stats_tree, live), cpu in zip(found, targets, cpus):
            out.append(ShellCommand(
                pid=target.pid,
                command=_sanitize(' '.join(cmd.split())),
                background=False,  # set below, one call to one command
                elapsed_s=target.elapsed_s,
                cpu_percent=cpu,
                rss_kb=sum(t.rss_kb for t in stats_tree),
                display_command=_sanitize(' '.join(live.split())),
                live_command=_sanitize(' '.join(live.split())),
                work_elsewhere=runs_elsewhere(tree),
            ))
        return cls(commands=mark_background(tuple(out), background_call_texts(transcript_path, cache)))


def _subcommand(name: str, args: list[str]) -> tuple[str, list[str]]:
    'The subcommand of a client invocation, and the arguments after it; flag values and group prefixes are skipped.'
    value_flags = CLIENT_VALUE_FLAGS.get(name, frozenset())
    groups = CLIENT_GROUPS.get(name, ())
    sub, i = '', 0
    while i < len(args):
        arg = args[i]
        i += 1
        if arg in value_flags:
            i += 1
        elif not arg.startswith('-') and arg in groups and not sub:
            sub = arg
        elif not arg.startswith('-'):
            return arg, args[i:]
    return sub, []


def _ssh_runs_work(args: list[str]) -> bool:
    'True for an ssh invocation that runs a remote command or an interactive session (not -V/-h, tunnels, control).'
    if args and all(a in INFO_ONLY_FLAGS for a in args):
        return False
    i = 0
    while i < len(args) and args[i].startswith('-') and len(args[i]) > 1:
        cluster = args[i][1:]
        i += 1
        for pos, ch in enumerate(cluster):
            if ch == 'O' or ch in SSH_TUNNEL_FLAGS:
                return False
            if ch in SSH_VALUE_FLAGS:
                i += 1 if pos == len(cluster) - 1 else 0
                break
    return True


def is_remote_work_client(argv: str, parent: str = '') -> bool:
    """True for a client invocation whose work runs elsewhere (see `REMOTE_WORK_CLIENTS`).

    `parent` is the parent process's name: ssh under git is git transport, not remote work.
    """
    parts = argv.split()
    if not parts:
        return False
    name = os.path.basename(parts[0])
    subs = REMOTE_WORK_CLIENTS.get(name)
    if subs is None:
        return False
    args = parts[1:]
    if name == 'ssh':
        if parent == 'git' or parent.startswith('git-remote-') or any(g in argv for g in GIT_SSH_SERVICES):
            return False
        return _ssh_runs_work(args)
    if subs == ANY_SUBCOMMAND:
        return True
    sub, rest = _subcommand(name, args)
    if sub in subs:
        return True
    if sub != 'start' or name not in START_ATTACH_CLIENTS:
        return False
    flags = [a for a in rest if a.startswith('-')]
    return any(
        f in ('--attach', '--interactive')
        or (not f.startswith('--') and any(ch in f for ch in START_ATTACH_FLAGS))
        for f in flags
    )


def runs_elsewhere(tree: list[ProcEntry]) -> bool:
    'True when any process of a command\'s tree is a client doing its work elsewhere.'
    names = {p.pid: os.path.basename(p.argv.split()[0]) for p in tree if p.argv.split()}
    return any(is_remote_work_client(p.argv, names.get(p.ppid, '')) for p in tree)


def subtree(root: int, by_pid: dict[int, ProcEntry], kids: dict[int, list[int]]) -> list[ProcEntry]:
    out, stack, seen = [], [root], set()
    while stack:
        pid = stack.pop()
        if pid in seen or pid not in by_pid:
            continue
        seen.add(pid)
        out.append(by_pid[pid])
        stack.extend(kids.get(pid, ()))
    return out


def select_current_process(tree: list[ProcEntry], wrapper_pid: int) -> ProcEntry | None:
    """The most representative live descendant of a Bash-tool wrapper.

    A tool call can be a pipeline or `;`-chain. Pick the process doing the most
    work (highest cumulative CPU), then the longest-running, then the largest.
    Shell builtins (`cd`, `export`, `L=…`) have already exited and never appear.
    """
    candidates = [
        p for p in tree
        if p.pid != wrapper_pid and _basename(p.argv) != 'pwd'
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: (p.cpu_s, p.elapsed_s, p.rss_kb))


def _basename(argv: str) -> str:
    first = argv.split(' ', 1)[0] if argv else ''
    return os.path.basename(first)


def read_session_file(pid: int, needle: bytes) -> dict[str, Any] | None:
    """Claude Code's `sessions/<pid>.json` for `pid`, or None.

    Only a file whose bytes contain `needle` (the session's 8-character job
    id, a prefix of every id that can match) is parsed. A missing, unreadable
    or malformed file, or one that is not an object, is None. With the
    fixture env set, the fixture's `session_files` map is used instead.
    """
    path = os.environ.get(FIXTURE_ENV)
    if path:
        files = json.loads(Path(path).read_text()).get('session_files', {})
        data = files.get(str(pid))
        return data if isinstance(data, dict) else None
    try:
        raw = (claude_sessions_dir() / f'{pid}.json').read_bytes()
        if needle not in raw:
            return None
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def same_session(info: dict[str, Any], session_id: str) -> bool:
    'True when a session file names `session_id`, or a job id equal to its first 8 characters.'
    job = session_id[:8]
    return (
        info.get('sessionId') == session_id
        or info.get('jobId') == job
        or info.get('parkedJobId') == job
    )


def same_process(entry: ProcEntry, info: dict[str, Any]) -> bool:
    """Guard against PID reuse: the process is a `claude` whose start matches the file.

    `procStart` is the /proc start time in clock ticks since boot, the same
    number as `ProcEntry.start_ticks` (read from /proc/<pid>/stat). Where the
    table has no start ticks (ps fallback) or `procStart` is not an integer,
    only the process name check applies.
    """
    if _basename(entry.argv) != CLAUDE_NAME:
        return False
    if entry.start_ticks is None:
        return True
    try:
        return int(info.get('procStart')) == entry.start_ticks  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return True


def related_claude_pids(
    session_id: str, own_pid: int, by_pid: dict[int, ProcEntry],
) -> list[int]:
    """Other live `claude` processes serving `session_id`, found via their session files.

    One file read per live `claude` process, never a directory listing.
    """
    if len(session_id) < 8:
        return []
    needle = session_id[:8].encode()
    out = []
    for pid, entry in sorted(by_pid.items()):
        if pid == own_pid or _basename(entry.argv) != CLAUDE_NAME:
            continue
        info = read_session_file(pid, needle)
        if info is not None and same_session(info, session_id) and same_process(entry, info):
            out.append(pid)
    return out


def related_shells(
    session_id: str,
    own_pid: int,
    self_pid: int,
    by_pid: dict[int, ProcEntry],
    kids: dict[int, list[int]],
    transcript_path: str | None,
    cache: TranscriptCache | None,
    session_inflight: Callable[[], Iterable[str]] | None,
) -> list[tuple[ProcEntry, str, list[ProcEntry]]]:
    """Bash-tool shells under the session's other claude processes.

    A related process has its own session and can own shells of that other
    session, so a shell counts only when its command text equals an in-flight
    Bash call of this session (main transcript, or a subagent via
    `session_inflight`).
    """
    pids = related_claude_pids(session_id, own_pid, by_pid)
    if not pids:
        return []
    candidates = []
    for pid in pids:
        for kid in kids.get(pid, ()):
            entry = by_pid[kid]
            cmd = extract_command(entry.argv)
            if cmd is None:
                continue
            tree = subtree(kid, by_pid, kids)
            if not any(t.pid == self_pid for t in tree):
                candidates.append((entry, cmd, tree))
    if not candidates:
        return []
    texts = {text for text, _ in main_inflight(transcript_path, cache)}
    if session_inflight is not None:
        texts.update(session_inflight())
    return [c for c in candidates if _sanitize(' '.join(c[1].split())) in texts]


def find_claude_pid(by_pid: dict[int, ProcEntry], self_pid: int) -> int | None:
    """Nearest ancestor of self_pid whose command basename is `claude`."""
    me = by_pid.get(self_pid)
    pid = me.ppid if me is not None else os.getppid()
    for _ in range(MAX_WALK):
        entry = by_pid.get(pid)
        if entry is None:
            return None
        if _basename(entry.argv) == CLAUDE_NAME:
            return pid
        pid = entry.ppid
    return None


_LEADING_CD_RE = re.compile(
    r"""\s*cd(?:\s+(?:"[^"]*"|'[^']*'|[^\s;&]+))?\s*(?:&&|;|\n)""",
)


_BARE_CD_RE = re.compile(r"""cd(?:\s+(?:"[^"]*"|'[^']*'|[^\s;&]+))?""")


_CHAIN_STOP_CHARS = frozenset(';|\n')


def first_command(command: str) -> str:
    """The first individual command of a shell `&&` / `||` / `;` / `|` chain.

    Used as the agents-row preview when no live child process remains: the row
    is about current activity, so a whole tool-call chain hides the command it
    is trying to show. Quotes are respected, so `echo "a|b" && ls` stays
    whole in its first segment; an empty leading segment falls back to the
    complete command.
    """
    quote = ''
    i = 0
    while i < len(command):
        ch = command[i]
        if quote:
            if ch == '\\' and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = ''
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == '\\':
            i += 1  # escaped operator, not a chain boundary
        elif ch in _CHAIN_STOP_CHARS or command.startswith(('&&', '||'), i):
            head = command[:i].strip()
            return head or command.strip()
        i += 1
    return command.strip() or command


def strip_leading_cd(command: str) -> str:
    'Display form of `command` without leading `cd <path>` segments; unchanged when nothing else remains.'
    rest = command
    while m := _LEADING_CD_RE.match(rest):
        rest = rest[m.end():]
    rest = rest.strip()
    return command if not rest or _BARE_CD_RE.fullmatch(rest) else rest


def unquote_eval(arg: str) -> str:
    arg = arg.strip()
    if len(arg) >= 2 and arg[0] == arg[-1] == "'":
        arg = arg[1:-1]
    elif len(arg) >= 2 and arg[0] == arg[-1] == '"':
        arg = arg[1:-1].replace('\\"', '"')
    return arg.replace("'\"'\"'", "'").replace("'\\''", "'")


def extract_command(argv: str) -> str | None:
    """The user command from a Claude Bash-tool wrapper argv, else None."""
    if _basename(argv) not in SHELL_NAMES or ' -c ' not in argv:
        return None
    m = _EVAL_RE.search(argv)
    if m is None:
        return None
    return unquote_eval(m.group('cmd'))


def fixture_self_pid() -> int | None:
    path = os.environ.get(FIXTURE_ENV)
    if not path:
        return None
    try:
        return int(json.loads(Path(path).read_text()).get('self_pid'))
    except (OSError, ValueError, TypeError):
        return None


def read_process_table() -> list[ProcEntry]:
    path = os.environ.get(FIXTURE_ENV)
    if path:
        data = json.loads(Path(path).read_text())
        return [ProcEntry(**d) for d in data.get('processes', [])]
    if sys.platform.startswith('linux'):
        return read_proc_table()
    return read_ps_table()


def parse_proc_stat(text: str) -> tuple[int, int, int, int]:
    """(ppid, cpu_ticks, start_ticks, rss_pages) from /proc/<pid>/stat text."""
    rest = text[text.rindex(')') + 1:].split()
    return int(rest[1]), int(rest[11]) + int(rest[12]), int(rest[19]), int(rest[21])


def read_proc_table(
    root: str = '/proc',
    now: float | None = None,
    clk_tck: int | None = None,
    page_kb: int | None = None,
) -> list[ProcEntry]:
    now = time.time() if now is None else now
    clk = clk_tck or os.sysconf('SC_CLK_TCK')
    page = page_kb or os.sysconf('SC_PAGE_SIZE') // 1024
    btime = 0.0
    with open(f'{root}/stat') as f:
        for line in f:
            if line.startswith('btime '):
                btime = float(line.split()[1])
                break
    out = []
    for name in os.listdir(root):
        if not name.isdigit():
            continue
        try:
            with open(f'{root}/{name}/stat') as f:
                ppid, cpu, start, rss = parse_proc_stat(f.read())
            with open(f'{root}/{name}/cmdline', 'rb') as f:
                raw = f.read()
        except (OSError, ValueError, IndexError):
            continue
        argv = raw.replace(b'\0', b' ').decode('utf-8', 'replace').strip()
        out.append(ProcEntry(
            pid=int(name), ppid=ppid, rss_kb=rss * page, cpu_s=cpu / clk,
            elapsed_s=max(0.0, now - (btime + start / clk)), argv=argv, start_ticks=start,
        ))
    return out


def parse_ps_time(s: str) -> float:
    """Seconds from `[[dd-]hh:]mm:ss[.xx]`."""
    days = 0
    if '-' in s:
        d, s = s.split('-', 1)
        days = int(d)
    total = 0.0
    for part in s.split(':'):
        total = total * 60 + float(part)
    return days * 86400 + total


def parse_ps_output(text: str) -> list[ProcEntry]:
    out = []
    for line in text.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 5:
            continue
        try:
            out.append(ProcEntry(
                pid=int(parts[0]), ppid=int(parts[1]), rss_kb=int(parts[2]),
                cpu_s=parse_ps_time(parts[3]), elapsed_s=parse_ps_time(parts[4]),
                argv=parts[5] if len(parts) > 5 else '',
            ))
        except ValueError:
            continue
    return out


def read_ps_table() -> list[ProcEntry]:
    res = subprocess.run(
        ['ps', '-A', '-o', 'pid=,ppid=,rss=,time=,etime=,command='],
        capture_output=True, text=True, timeout=2, check=True,
    )
    return parse_ps_output(res.stdout)


def cpu_percents(
    items: list[tuple[ProcEntry, float]],
    mode: str,
    session_id: str,
    now: float,
) -> list[float | None]:
    if mode == 'average':
        return [cpu / e.elapsed_s * 100 if e.elapsed_s > 0 else None for e, cpu in items]

    path = shell_cpu_cache_path(session_id)
    try:
        prev = json.loads(path.read_text())
        if not isinstance(prev, dict):
            prev = {}
    except (OSError, ValueError):
        prev = {}

    out: list[float | None] = []
    fresh: dict[str, dict[str, float]] = {}
    for e, cpu in items:
        start = now - e.elapsed_s
        fresh[str(e.pid)] = {'start': start, 'cpu': cpu, 't': now}
        # `current` needs two samples: the first refresh (and one whose PID was
        # reused) has no delta to report, so leave the value blank rather than
        # substituting the lifetime average.
        pct: float | None = None
        old = prev.get(str(e.pid))
        try:
            if old and abs(old['start'] - start) <= PID_REUSE_TOLERANCE_S and now > old['t']:
                pct = max(0.0, (cpu - old['cpu']) / (now - old['t']) * 100)
        except (KeyError, TypeError):
            pass
        out.append(pct)

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(fresh))
        os.replace(tmp, path)
    except OSError:
        pass
    return out


class _BackgroundState(TypedDict):
    cmds: list[str]


def _bg_init() -> _BackgroundState:
    return {'cmds': []}


def _bg_fold(state: _BackgroundState, lines: list[bytes]) -> _BackgroundState:
    cmds = state.setdefault('cmds', [])
    for raw in lines:
        if b'run_in_background' not in raw:
            continue
        try:
            d = json.loads(raw.decode('utf-8', 'ignore'))
        except ValueError:
            continue
        content = (d.get('message') or {}).get('content')
        if not isinstance(content, list):
            continue
        for c in content:
            if not isinstance(c, dict) or c.get('type') != 'tool_use' or c.get('name') != 'Bash':
                continue
            inp = c.get('input') or {}
            if inp.get('run_in_background') is True and isinstance(inp.get('command'), str):
                cmds.append(inp['command'].strip())
    del cmds[:-MAX_BG_COMMANDS]
    return state


def background_call_texts(transcript_path: str | None, cache: TranscriptCache | None = None) -> list[str]:
    'Command text of every `run_in_background` Bash call in the transcript, one entry per call.'
    if not transcript_path:
        return []
    try:
        st = os.stat(transcript_path) if cache is not None else None
        return list(fold_file(cache, transcript_path, st, 'shellbg', '', _bg_init, _bg_fold).get('cmds', []))
    except Exception:
        return []


def background_commands(transcript_path: str | None, cache: TranscriptCache | None = None) -> set[str]:
    return set(background_call_texts(transcript_path, cache))


class _FlightState(TypedDict):
    # `bash_inflight.fold_line` stores JSON triples `[command, ts, background]`.
    calls: dict[str, list[Any]]


def _flight_init() -> _FlightState:
    return {'calls': {}}


def _flight_fold(state: _FlightState, lines: list[bytes]) -> _FlightState:
    calls = state.setdefault('calls', {})
    # Cheap byte pre-filter: every line `bash_inflight.fold_line` can act on has
    # one of these: a Bash call, a tool result (`tool_use_id`), a completion
    # notice (its hyphenated `tool-use-id` tag sits inside `<task-notification>`),
    # or a stop call.
    for raw in lines:
        if b'"Bash"' in raw or b'tool_use_id' in raw or b'<task-notification>' in raw or b'"TaskStop"' in raw or b'"KillShell"' in raw:
            bash_inflight.fold_line(calls, raw.decode('utf-8', 'ignore'))
    return state


def main_inflight(transcript_path: str | None, cache: TranscriptCache | None = None) -> tuple[tuple[str, float], ...]:
    'In-flight `(command, timestamp)` Bash calls of the main transcript.'
    if not transcript_path:
        return ()
    try:
        st = os.stat(transcript_path) if cache is not None else None
        state = fold_file(cache, transcript_path, st, 'shellflight', '', _flight_init, _flight_fold, SHELL_FLIGHT_FOLD_VERSION)
        return bash_inflight.inflight(state.get('calls', {}))
    except Exception:
        return ()


def main_background_texts(transcript_path: str | None, cache: TranscriptCache | None = None) -> tuple[str, ...]:
    'Command texts of the main transcript\'s unresolved background Bash calls.'
    if not transcript_path:
        return ()
    try:
        st = os.stat(transcript_path) if cache is not None else None
        state = fold_file(cache, transcript_path, st, 'shellflight', '', _flight_init, _flight_fold, SHELL_FLIGHT_FOLD_VERSION)
        return bash_inflight.background_texts(state.get('calls', {}))
    except Exception:
        return ()


def mark_background(commands: tuple[ShellCommand, ...], texts: Collection[str]) -> tuple[ShellCommand, ...]:
    """Mark the commands that are unresolved background calls of their owner.

    Matching is one-to-one: each text in `texts` (one entry per call) claims at
    most one command with that text. When several commands share a text, the
    longest-running ones are the background ones.
    """
    if not texts:
        return commands
    claims = Counter(texts)
    for c in commands:
        if c.background and claims[c.command] > 0:
            claims[c.command] -= 1  # already marked: it holds its claim
    marked: set[int] = set()
    for i in sorted(range(len(commands)), key=lambda i: -commands[i].elapsed_s):
        text = commands[i].command
        if not commands[i].background and claims[text] > 0:
            claims[text] -= 1
            marked.add(i)
    return tuple(replace(c, background=True) if i in marked else c for i, c in enumerate(commands))


def split_by_owner(
    commands: tuple[ShellCommand, ...],
    owners: dict[str, tuple[tuple[str, float], ...]],
    main_calls: Callable[[], tuple[tuple[str, float], ...]],
    now: float,
) -> tuple[tuple[ShellCommand, ...], dict[str, tuple[ShellCommand, ...]]]:
    """Split `commands` into main-thread ones and ones owned by a subagent.

    A command is owned when its text equals an in-flight Bash call of exactly
    one subagent, judged by the call whose timestamp is closest to the process
    start. The main thread competes through `main_calls` (read only when a
    subagent text matches). Two different owners whose calls are within
    `OWNER_TIE_S` of each other are indistinguishable, so the command stays
    with the main thread; each in-flight call is claimed by one process.
    """
    pool: dict[str, list[tuple[str | None, float]]] = {}
    for owner, calls in owners.items():
        for text, ts in calls:
            pool.setdefault(text, []).append((owner, ts))
    if not any(c.command in pool for c in commands):
        return commands, {}
    for text, ts in main_calls():
        if text in pool:
            pool[text].append((None, ts))

    owned: dict[int, str] = {}
    for i in sorted(range(len(commands)), key=lambda i: -commands[i].elapsed_s):
        cmd = commands[i]
        start = now - cmd.elapsed_s
        ranked = sorted(pool.get(cmd.command, ()), key=lambda c: abs(c[1] - start))
        if not ranked:
            continue
        best = ranked[0]
        rival = next((c for c in ranked[1:] if c[0] != best[0]), None)
        if rival is not None and abs(rival[1] - best[1]) < OWNER_TIE_S:
            continue
        pool[cmd.command].remove(best)
        if best[0] is not None:
            owned[i] = best[0]
    mine = tuple(c for i, c in enumerate(commands) if i not in owned)
    theirs: dict[str, list[ShellCommand]] = {}
    for i, owner in sorted(owned.items()):
        theirs.setdefault(owner, []).append(commands[i])
    return mine, {o: tuple(cs) for o, cs in theirs.items()}
