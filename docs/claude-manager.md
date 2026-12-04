# Claude manager in the official application

*Slovensky: [sk/claude-manazer.md](sk/claude-manazer.md)*

`foundation/claude-manager.sh` opens the pinned, unmodified Claude Code for the Ubuntu user who
is signed in to the terminal. The application gets its own profile for the manager's main
thread. `foundation/claude_manager.py` holds the profile layout, the thread record, the notice
for the web service and the functions the web service calls. On this path Nexus sends nothing
into the application.

## Three separate marks

| Mark | Who sets it | Where it comes from |
|---|---|---|
| application ready | web service | `claude_native.installed()`: pinned checksum and root-owned path |
| personal sign-in | the owner, inside the application | `claude auth status`, measured in the owner's session and passed on in a notice |
| connected L0+ manager | the foundation only | a live connection with Nexus and a confirmed task in the right thread |

This module never sets the third mark and has no field for it. `automatic_calls` is always
`false`: unattended calls need a separate, explicit decision of the owner. `claude` is not part
of `SUBSCRIPTION_APPS` and no access method gets `nexus_mode: "subscription"`. Nothing here
reads or changes the saved manager roster or the database.

## What the launcher does

- Starts `/opt/redimo-nexus-claude/claude` only when the release has verified it.
- Runs it as the signed-in Ubuntu user in the foreground of that terminal. It refuses root and
  never runs under the web service account `nexus-console`.
- Uses the persistent profile `<home>/.local/state/redimo-nexus/nexus-claude-manager` with
  `config/` (`CLAUDE_CONFIG_DIR`), `work/` (an empty working directory) and `tmp/`, all with mode
  `0700`. `<home>` is the home directory of the account database (`pwd`, `getent passwd`), never
  `HOME` or `XDG_*`. It refuses root, a symbolic link at any level from `<home>` to the profile,
  another owner, write access for group or others on `<home>`, `.local` and `.local/state`, any
  access for group or others on `redimo-nexus` and below, and a file system other than a
  persistent local disk (`ext2/ext3`, `xfs`, `btrfs`, `zfs`; `tmpfs`, `ramfs`, network, FUSE and
  overlay file systems are refused). The file system is checked on every level, also on `config/`
  itself, so a separately mounted `config/`, `work/` or `tmp/` is refused.
- Builds the process environment from nothing: `HOME`, `CLAUDE_CONFIG_DIR`, `TMPDIR`, `PATH`,
  `LANG`, `TERM` and `DISABLE_UPDATES=1`. No API key, token, cloud provider or endpoint variable
  of the calling shell reaches the application, so its own sign-in is the only credential.
- Keeps one conversation and one process: the first start passes `--session-id`, later starts
  pass `--resume`, and a second launcher for the same profile is refused.

The profile is separate from the web service, from the profile of `claude-personal.sh`
(`<home>/.local/state/redimo-nexus/claude-personal`, same checks, kept after exit; each start
gets its own `tmp/run.XXXXXXXX` as `TMPDIR`, removed at its end, so a concurrent session keeps
its temporary files) and from the homes of other managers.

It does not read, copy or move the application's credential file, and it does not read the
sign-in output or code. It does not use print mode, bare mode or a permission bypass.

## Sign-in prompt and cancellation

The web never shows a sign-in link or a code. It shows one step, "open the official application
and sign in there", and the state from the notice. Observed with Claude Code 2.1.331 in a fresh
profile:

- On the first start the application asks for the text style and then shows `Select login
  method`. The owner chooses the Claude account with a subscription (individual, Team or
  Enterprise). This is the only sign-in the manager terminal supports. The owner's other choice,
  the Anthropic Console API, is a separate connection method in the first conversation and takes
  the owner's own key there. In a profile that is already set up the owner types `/login`.
- The sign-in itself prints `Opening browser to sign in…`, a link on `claude.ai` to open in a
  browser on any device, and the prompt `Paste code here if prompted >`. The code goes into
  that prompt of the application, never into Nexus.
- Leaving: `Esc` does nothing at the code prompt. `Ctrl+C` ends `claude auth login` with exit
  code 130; the interactive application asks `Press Ctrl-C again to exit`. After a cancelled
  sign-in `claude auth status` answers not signed in and no credential file exists.

Cancelling therefore changes nothing: `begin()` keeps no state, the notice says `idle` again,
and the owner is at the same step as before.

## Functions for the web service

| Function | Use |
|---|---|
| `begin()` | returns `{'flow': 'official_terminal', 'command': 'bash /opt/redimo-nexus/current/claude-manager.sh', 'profile': 'persistent'}`; no `url`, no `code`; starts and stores nothing |
| `status(uid)` | marks for the owner's Ubuntu uid, read from the notice |
| `read_report(uid)` | the validated notice with `age_seconds` and `fresh`, or `None` |

`status(uid)` returns:

| Field | Values |
|---|---|
| `application` | `true` or `false` |
| `login_state` | `idle` not signed in or no notice yet · `ready` signed in with a Claude account · `expired` · `unverified` signed in by another method, for example Console · `unknown` notice older than 60 seconds or the shared directory is missing · `unavailable` application not installed |
| `login_expires_at` | end of the stored sign-in as the application reports it, or `null` |
| `session_running` | the application process is open in the owner's terminal |
| `automatic_calls` | always `false` |
| `thread` | `exists`, `started`, `resets`; never the session identifier |
| `reported_at` | time of the notice, or `null` |

## Notice from the launcher

The web service runs as `nexus-console` with `ProtectHome=yes` and cannot read the owner's
profile. The launcher therefore writes `/run/redimo-nexus/manager-status/claude.<uid>.json`
(`REPORTS` in the module) atomically with mode `0644`: version, time, `application`,
`login_state`, `login_expires_at`, `automatic_calls` (`false`), `session_running` and the thread
marks. It carries no e-mail address, organisation, plan, session identifier or credential.
While the application is open the launcher asks `claude auth status` every 15 seconds and
rewrites the notice, so a sign-in or sign-out inside the application shows up shortly
afterwards. When the application ends it writes `session_running: false`.
`claude-manager.sh status` prints the owner's own measurement as one JSON line.

`read_report(uid)` accepts only a single regular file owned by that uid, at most 1024 bytes,
not writable by group or others, with exactly the known fields, and a time that is not in the
future. A notice older than 60 seconds is returned as not fresh.

The web service application creates the directory itself at every start, before it opens any
socket (`prepare_manager_reports` in `nexus.py`, running as the unprivileged service account).
It is created inside the service `RuntimeDirectory` (`/run/redimo-nexus`, tmpfs, mode `0750`),
which systemd provisions; the unit has no extra start command for it. Result: owner
`nexus-console`, group `nexus-owners`, mode `1730`. An existing directory is accepted only on
the same tmpfs with the same owner and mode `1730`; an empty one left with mode `0700` by an
interrupted start is completed, anything else stops the start. An owner cannot list the
directory and cannot replace or remove another user's file (sticky bit). A group member can,
however, create a file under a name not yet taken, including the notice name of another UID.
Nexus rejects such a notice because it checks the owner; while it is there the rightful owner
cannot write their notice and Nexus does not show their sign-in state, until the service is
stopped and started again (`stop` and `start` give a fresh tmpfs, `restart` keeps the directory). Without a notice the launcher still opens the application and says in
one sentence that Nexus will not show the sign-in state.

## Sign-in storage and restart

On Ubuntu the application stores its sign-in in a plain file with mode `0600` inside
`CLAUDE_CONFIG_DIR`. It has no system keyring storage on Linux. By decision er 121 the official
application keeps it in the owner's private persistent profile:

- closing the application or the terminal, and a restart of the computer, keep the sign-in and
  the conversation. The owner does not sign in again;
- Nexus only creates `config/`, checks its owner and mode and passes it as `CLAUDE_CONFIG_DIR`.
  It never opens, lists, hashes, copies, backs up, moves or removes anything inside it;
- backups of the computer are encrypted only, and the monthly inventory records metadata only
  (both outside this code). API keys are never stored this way (rule 52);
- after a restart or an update of the computer (another `/proc/sys/kernel/random/boot_id`) the
  manager binding continues by itself when the live `auth status` gives the same account (pin)
  and the authorized database scope gives the same generation as the owner's last
  confirmation. The owner neither confirms nor signs in again; the launcher records the new boot.
  Another account, another generation, a failed check or missing data (no boot_id, no or a
  damaged confirmation) makes the binding `unverified`. Only then the launcher asks the owner
  to confirm (`YES`, or `claude-manager.sh confirm-account GENERATION`); there is no silent
  return. The confirmation is kept in `binding.json` (mode `0600`) with the boot of the last
  check, the generation and a hash of the account pin. The notice in `/run/redimo-nexus` still lives in memory.

## Thread

- `claude-manager.sh` continues the current conversation.
- `claude-manager.sh new` starts a new conversation. The earlier transcript stays where the
  application wrote it.
- `claude-manager.sh open THREAD` and `claude-manager.sh new THREAD` accept an opaque thread key
  (`[A-Za-z0-9_.:-]`, at most 80 characters), for example the connection and epoch of the
  foundation's manager thread. One key maps to one session. Another key starts a new session.
  The first key adopts the conversation that is already open. The foundation's own renewal of
  manager threads stays the single source of truth; the key is only where it connects.

## Where the foundation connects it

- `provider-access.json`: method `claude_manager_terminal` with flow `official_terminal`,
  billing `subscription` and `nexus_mode` `null`. Automatic calls stay a separate decision.
- `terminal_access.py`: the purpose `claude_manager` is offered only when the active release is
  `/opt/redimo-nexus/releases/<sha256>`, every directory above it is root owned and not group or
  world writable, `claude-manager.sh` and `claude_manager.py` carry the SHA-256 pinned in
  `MANAGER_FILES`, and `claude_native.installed()` holds. The terminal starts it as
  `/usr/bin/bash claude-manager.sh open` under the owner's own PAM session; release files are
  `0644` and are never executed directly. `/terminal/status` adds the owner's `login_state`
  and `reported_at` from `claude_manager.status(uid)`.
- `onboarding.js`: the method shows "Open Ubuntu terminal" and polls `/terminal/status` every
  15 seconds.
- `nexus.py`: `prepare_manager_reports` creates the shared directory above at service start;
  `redimo-nexus.service` only provides its `RuntimeDirectory`.

A change to either launcher file needs a reviewed update of `MANAGER_FILES`;
`tools/test_terminal_access.py` fails until the pin matches the shipped bytes.

## Tests

`python3 -B tools/test_claude_manager.py` uses a synthetic application. It needs no vendor
binary, network, sign-in or root.
