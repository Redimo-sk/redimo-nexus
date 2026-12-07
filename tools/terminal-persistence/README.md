# Personal terminal persistence candidate

The optional Ubuntu 24.04 terminal installation includes tmux 3.4, one supervised server for the enrolled personal UID, and a private Unix control socket. Only the original locally registered Ubuntu owner is enrolled. There is no new network listener. The distribution Cockpit socket stays masked. Existing owner authorization, risk consent, Cockpit PAM, and their network restrictions remain independently required.

KVT sends one short JSON object plus LF per local SOCK_STREAM connection to `/run/redimo-nexus-pty-control/<uid>.sock`. The client checks the root-owned protected directory, exact socket type/ownership (`nexus-console:nexus-owners`, 0660), and kernel peer UID 0 (systemd created the listener). For each accepted connection the controller independently compares SO_PEERCRED to its own non-root UID or the exact service UID of nexus-console. The UID comes from the authenticated account mapping, never web input. JSON bodies carry no UID, command, executable path, label, shell output or credential.

| Request fields | Result |
| --- | --- |
| `op:create, id, purpose` | `{ok:true,state:"created" or "existing",id,purpose}`. The server validates shell or claude_manager, an exact 32-character lowercase hex window ID, and the same purpose on replay. |
| `op:enumerate` | `{ok:true,windows:[{id,purpose}]}` containing only registered active windows. |
| `op:close, id` | `{ok:true,state:"closed",id}` for a known registration including a repeated close. An unknown ID returns `{ok:false,error:"unknown_window"}`. |

The console generates a random ID for each new window. The web broker binds it to the authorized Unix owner and persists it before requesting a fresh PAM transport. After a reload, logout, reboot or interrupted operation, use **attach-existing** for a remembered window. In the actual authenticated Cockpit PTY, spawn exactly:

```text
/usr/bin/python3 -I /usr/lib/redimo-nexus/attach-personal-terminal.py attach-existing <id> <expected-uid>
```

The attach helper checks the actual real/effective UID and the server-supplied expected numeric UID. It cannot create a shell. The socket response is always a single JSON line. A closed window yields `window_ended` upon a repeated create. A different purpose for a live ID yields `purpose_mismatch`; at six active sessions a new create yields `window_capacity`. An interrupted incomplete registration fails closed. KVT owns the display names and their private authorized account/device mapping. Changing or recycling a tmux display name cannot redirect a close. Registrations and tombstones live in the UID's private runtime directory.

For `claude_manager` the controller uses the active release's existing pinned `manager_launcher()` resolver. The TMUX server spawns only the fixed argv `/usr/bin/bash <trusted-release>/claude-manager.sh open` under the enrolled personal user. Cockpit authorization and the separate agent readiness contract still apply. The software does not read or forward provider credentials.

Logging out revokes the web transport; reconnect requires the original authorization. Use one exclusively assigned personal UID. Stop and disable its managed socket and stop the managed tmux unit before revoking enrollment or recycling the UID. Host restart, explicit service stop or a service failure can discard the pane and RAM history. The tmux history buffer is bounded (default 2000 lines). Pre-existing unwrapped shells and cross-boot restoration are outside this scope.

On a disposable Ubuntu with systemd, logind and tmux 3.4, run the focused integration test as the test administrator:

```sh
python3 tools/terminal-persistence/test_personal_terminal.py --disposable-ubuntu
```

It creates and removes a unique locked local test account and a temporary instance unit. Five synthetic PAM login sessions exercise two windows; password authentication is outside the trial. A double create yields one shell, a long job finishes while both windows are detached, and both PIDs, working directories and prior output remain available. Closing one window after a deliberate name collision leaves the other running and reattachable. A real stale PTY attach, a replayed create for the closed registration, and access by a different Ubuntu UID are denied. Closing the final window is idempotent and leaves the empty managed tmux server available until its explicit stop. No login policy, browser or network changes are required.

To exercise the real pinned Claude application as well, pass `--verified-claude-binary <official-ELF>` to the same test. The test isolates networking, uses synthetic accounts and a private root-owned release tree, and checks only executable identity and OS ownership.
