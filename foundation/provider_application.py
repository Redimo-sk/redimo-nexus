# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Launch a native provider application with a private profile."""
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@dataclass(frozen=True)
class Connection:
    id: str  # connection UUID of the bridge
    provider: str
    login: str
    account: int
    level: str


@dataclass(frozen=True)
class LoginMethod:
    command: tuple[str, ...] = ()
    probe: tuple[str, str] | None = None
    # Official CLI arguments that report the local sign-in state without a model turn,
    # and the exact output that means signed out. Unknown output is treated as signed in;
    # the turn itself still fails closed.
    status: tuple[tuple[str, ...], bytes] | None = None
    api_key_env: str | None = None
    environment: Mapping[str, str] = field(default_factory=dict)


def plain_text(output: bytes) -> str:
    return output.decode("utf-8").strip()


@dataclass(frozen=True)
class Provider:
    key: str
    binary: Path
    command: tuple[str, ...]
    environment: Callable[[Path], dict[str, str]]
    login_methods: Mapping[str, LoginMethod]
    decode_reply: Callable[[bytes], str] = plain_text
    available: Callable[[], bool] | None = None
    profile_directories: tuple[str, ...] = ()
    prepare_turn: Callable[[Path], None] | None = None
    resume_command: tuple[str, ...] = ()
    turn_timeout: float = 120
    # The prompt never goes into argv. It reaches the CLI as {prompt_file} (0600, private turn
    # directory) or, with prompt_stdin, on standard input.
    prompt_stdin: bool = False
    # A provider with its own conversation protocol (Grok over ACP) runs the turn itself:
    # run_turn(binary, profile, env, prompt, conversation, timeout, on_started) -> answer. The prompt goes on
    # the protocol's stdin; the conversation key is the bridge connection, so one manager connection
    # keeps one provider conversation.
    run_turn: Callable[..., str] | None = None
    # Account-aware transports must never be constructed as generic native applications.
    addressed_link: Callable | None = None


class ProviderFailure(RuntimeError):
    """A fixed code safe to return to the bridge."""


class ProviderOutcomeUnknown(ProviderFailure):
    """The CLI started, but no validated reply is available."""


def private_directory(path: Path) -> Path:
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ProviderFailure("provider_profile_unavailable")
    return path


def _die_with_parent():
    # PR_SET_PDEATHSIG(SIGKILL): the CLI leaves its own session, so the caller's killpg cannot reach it.
    import ctypes
    if ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL, 0, 0, 0) != 0:
        os._exit(127)


def _execute(argv, env, cwd, timeout, *, on_output=None, stdin_path=None, on_started=None, die_with_parent=False,
             check=True):
    deadline = time.monotonic() + timeout
    output = bytearray()
    source = None
    try:
        if stdin_path is not None:
            source = open(stdin_path, "rb")              # a private file, never a pipe that could block
        with subprocess.Popen(
            argv, env=env, cwd=cwd, stdin=source if source is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL if on_output is None else subprocess.STDOUT,
            start_new_session=True, umask=0o077, preexec_fn=_die_with_parent if die_with_parent else None,
        ) as process:
            try:
                if on_started is not None:
                    on_started()
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise ProviderFailure("provider_timeout")
                        chunk = os.read(process.stdout.fileno(), 8192)
                        if not chunk:
                            break
                        output.extend(chunk)
                        if len(output) > 256 * 1024:
                            raise ProviderFailure("provider_output_too_large")
                        if on_output is not None:
                            on_output(chunk)
                if process.wait(timeout=max(0, deadline - time.monotonic())) and check:
                    raise ProviderFailure("provider_failed")
                return bytes(output)
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    except subprocess.TimeoutExpired:
        raise ProviderFailure("provider_timeout") from None
    except (OSError, ValueError):
        raise ProviderFailure("provider_failed") from None
    finally:
        if source is not None:
            source.close()


def _write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


class ProviderApplication:
    def __init__(
        self, provider: Provider, connection: Connection, owner_state: Path,
        *, get_api_key: Callable[[Connection], str] | None = None,
    ):
        if provider.addressed_link is not None:
            raise ValueError("provider_requires_bound_link")
        if (connection.provider != provider.key or connection.login not in provider.login_methods
                or not all(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", part)
                           for part in (provider.key, connection.login))
                or type(connection.id) is not str or not UUID.fullmatch(connection.id)
                or type(connection.account) is not int or connection.account < 1
                or not provider.binary.is_absolute()):
            raise ValueError("invalid_provider_connection")
        requested = Path(owner_state)
        if not requested.is_absolute():
            raise ValueError("provider_state_must_be_absolute")
        self.owner_state = requested.resolve(strict=True)
        if any(path.is_relative_to(runtime) for path in (requested, self.owner_state)
               for runtime in (Path("/run"), Path("/dev/shm"))):
            raise ValueError("provider_state_must_be_persistent")
        self.provider = provider
        self.connection = connection
        self.get_api_key = get_api_key
        self.method = provider.login_methods[connection.login]
        self.profile = self.owner_state.joinpath("providers", provider.key, str(connection.account), connection.login)

    @contextmanager
    def locked_profile(self, *, blocking=True):
        path = self.owner_state
        for part in self.profile.relative_to(path).parts:
            path = private_directory(path / part)
        fd = os.open(path / ".nexus.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ProviderFailure("provider_profile_busy") from None
            for name in self.provider.profile_directories:
                private_directory(path / name)
            yield
        finally:
            os.close(fd)

    def _environment(self):
        if self.provider.available is not None and not self.provider.available():
            raise ProviderFailure("provider_unavailable")
        return {**self.provider.environment(self.profile), **self.method.environment}

    def _key(self):
        if self.get_api_key is None:
            raise ProviderFailure("provider_key_unavailable")
        try:
            key = self.get_api_key(self.connection)
            if not isinstance(key, str) or not key or "\x00" in key:
                raise ValueError()
            return key
        except Exception:
            raise ProviderFailure("provider_key_unavailable") from None

    def _turn(self, prompt, provider_session_id, on_started):
        env = self._environment()
        command = self.provider.command
        if provider_session_id is not None:
            command = self.provider.resume_command
            if not command:
                raise ProviderFailure("provider_resume_unavailable")
        if any("{prompt}" in arg for arg in command):
            raise ProviderFailure("provider_prompt_in_argv")    # /proc/<pid>/cmdline is readable by others
        if self.provider.prepare_turn is not None:
            self.provider.prepare_turn(self.profile)
        key = None
        if self.method.api_key_env is not None:
            key = self._key()
        if self.provider.run_turn is not None:
            if provider_session_id is not None:
                raise ProviderFailure("provider_resume_unavailable")
            with tempfile.TemporaryDirectory(prefix="turn-", dir=self.profile) as tmp:
                env["TMPDIR"] = tmp
                if key is not None:
                    env[self.method.api_key_env] = key
                answer = self.provider.run_turn(self.provider.binary, self.profile, env, prompt, self.connection.id,
                                                self.provider.turn_timeout, on_started)
            if not isinstance(answer, str) or not answer.strip() or (key is not None and key in answer):
                raise ProviderFailure("provider_invalid_output")
            return answer
        with tempfile.TemporaryDirectory(prefix="turn-", dir=self.profile) as tmp:
            prompt_file = Path(tmp) / "prompt.txt"
            _write_private(prompt_file, prompt.encode("utf-8"))
            argv = [str(self.provider.binary), *(arg.format(prompt_file=prompt_file, profile=self.profile,
                                                            provider_session_id=provider_session_id)
                                                for arg in command)]
            if key is not None:
                if any(key in arg for arg in argv):
                    raise ProviderFailure("provider_invalid_input")
                env[self.method.api_key_env] = key
            env["TMPDIR"] = tmp
            work = private_directory(Path(tmp) / "work")
            raw = _execute(argv, env, work, self.provider.turn_timeout,
                           stdin_path=prompt_file if self.provider.prompt_stdin else None, on_started=on_started)
        try:
            answer = self.provider.decode_reply(raw)
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError()
        except Exception:
            raise ProviderFailure("provider_invalid_output") from None
        if key is not None and key in answer:
            raise ProviderFailure("provider_invalid_output")
        return answer

    def reply(self, prompt: str, provider_session_id: str | None = None) -> str:
        """Run one turn while the caller holds locked_profile()."""
        started = False

        def mark_started():
            nonlocal started
            started = True

        try:
            return self._turn(prompt, provider_session_id, mark_started)
        except ProviderFailure as exc:
            if started:
                unknown = ProviderOutcomeUnknown(str(exc))
                unknown.acp_step = getattr(exc, "acp_step", None)
                raise unknown from None
            raise
        except Exception:
            failure = ProviderOutcomeUnknown if started else ProviderFailure
            raise failure("provider_failed") from None

    def login(self, on_output: Callable[[bytes], None], *, timeout: float = 600, blocking: bool = True,
              die_with_parent: bool = False):
        """Pass the CLI device login output to the owner's approved UI and wait for its exit.
        blocking=False fails with provider_profile_busy instead of waiting for a bridge turn;
        die_with_parent ends the CLI when the calling process ends (holder login helper)."""
        if not self.method.command or self.method.api_key_env is not None:
            raise ProviderFailure("provider_login_unavailable")
        with self.locked_profile(blocking=blocking):
            argv = [str(self.provider.binary), *self.method.command]
            _execute(argv, self._environment(), self.profile, timeout, on_output=on_output,
                     die_with_parent=die_with_parent)

    def signed_in(self) -> bool:
        """Read the official CLI's local sign-in state; no prompt, no model turn."""
        if self.method.status is None or self.method.api_key_env is not None:
            raise ProviderFailure("provider_status_unavailable")
        args, signed_out = self.method.status
        with self.locked_profile():
            # A signed-out CLI may exit non-zero (Codex: 1, "Not logged in"); its output decides.
            output = _execute([str(self.provider.binary), *args], self._environment(), self.profile, 30,
                              on_output=lambda _chunk: None, check=False)
        return signed_out not in output

    def check_login(self) -> bool:
        """Check subscription access through a CLI turn configured by the provider."""
        if self.method.probe is None or self.method.api_key_env is not None:
            raise ProviderFailure("provider_login_probe_unavailable")
        prompt, expected = self.method.probe
        with self.locked_profile():
            try:
                return self.reply(prompt) == expected
            except ProviderFailure:
                return False
