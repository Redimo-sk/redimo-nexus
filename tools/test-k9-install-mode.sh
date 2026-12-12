#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# K9 accepts only the local product credential. Check fresh setup, refusal and recovery.
#   bash tools/test-k9-install-mode.sh
# Root in a disposable container only: it creates the K9 accounts and writes /etc/systemd/system and
# /etc/redimo-nexus. systemctl, systemd-analyze and mariadb are stubs that record their calls, nothing starts.
# install-k9.sh runs from a copy of foundation/ with its own SHA256SUMS, as in a release directory.
set -euo pipefail
[[ $EUID = 0 ]] || { echo 'K9 install mode: root required (disposable container).' >&2; exit 2; }
[[ -f /.dockerenv || ( $(stat -f -c %T /) = tmpfs && -f /run/k9-disposable-chroot && $(stat -c %u:%a /run/k9-disposable-chroot) = 0:400 ) ]] || { echo 'K9 install mode: only in a disposable container.' >&2; exit 2; }
foundation=$(cd -- "$(dirname -- "$0")/../foundation" && pwd)
work=$(mktemp -d /var/tmp/k9-install-mode.XXXXXX)
trap 'rm -rf -- "$work"' EXIT
stub=$work/stub
src=$work/release
export K9_TEST_CALLS=$work/calls K9_TEST_VERIFY_RC=$work/verify-rc K9_TEST_BROKER=$work/broker-state \
       K9_TEST_VERIFY_CHMOD=$work/verify-chmod K9_TEST_RELOAD_FAIL=$work/reload-fail
mkdir -p "$stub" "$src"
find "$foundation" -maxdepth 1 -type f -exec cp -p -t "$src" -- {} +
# The release copy has the vault methods of Groq and Claude, as window C brings them with eleven others, so the
# accounts nxv-<provider> and the worker instances are made and checked even on a base without vault methods.
python3 -I - "$src/provider-access.json" <<'PY'
import json
import sys
path = sys.argv[1]
doc = json.load(open(path, encoding='utf-8'))
for provider, method in (('groq', 'groq_vault_api'), ('claude', 'anthropic_vault_api')):
    methods = doc['providers'][provider]['methods']
    if not any(entry.get('id') == method for entry in methods):
        methods.append({'id': method, 'billing': 'api', 'flow': 'vault_worker_api', 'nexus_mode': 'api',
                        'label_sk': 'Kľúč API v trezore Nexusu', 'guide_sk': 'Vlož kľúč API a over spojenie.'})
with open(path, 'w', encoding='utf-8') as handle:
    json.dump(doc, handle, ensure_ascii=False, indent=1)
PY
sums() { (cd "$src" && find . -maxdepth 1 -type f ! -name SHA256SUMS -printf '%P\n' | LC_ALL=C sort \
          | xargs -d '\n' sha256sum -- > SHA256SUMS); }
sums
# systemctl show answers as a broker that keeps running (its main process from $K9_TEST_PID; a restart starts a new
# one), or with $K9_TEST_BROKER when it is not empty. A restart fails with the status in $K9_TEST_RESTART_RC and keeps
# the main process with $K9_TEST_KEEP_PID; is-active finds the broker inactive with $K9_TEST_BROKER_INACTIVE; the next
# daemon-reload fails once with $K9_TEST_RELOAD_FAIL.
export K9_TEST_PID=$work/pid K9_TEST_RESTART_RC=$work/restart-rc K9_TEST_KEEP_PID=$work/keep-pid \
       K9_TEST_BROKER_INACTIVE=$work/broker-inactive
cat > "$stub/systemctl" <<'STUB'
#!/bin/sh
echo "systemctl $*" >> "$K9_TEST_CALLS"
case "$1" in
    show)
        if [ -s "$K9_TEST_BROKER" ]; then cat "$K9_TEST_BROKER"
        else printf 'ActiveState=active\nSubState=running\nMainPID=%s\nNRestarts=0\n' "$(cat "$K9_TEST_PID" 2>/dev/null || echo 4242)"; fi ;;
    restart)
        if [ -s "$K9_TEST_RESTART_RC" ]; then exit "$(cat "$K9_TEST_RESTART_RC")"; fi
        [ -s "$K9_TEST_KEEP_PID" ] || echo $(( $(cat "$K9_TEST_PID" 2>/dev/null || echo 4242) + 1 )) > "$K9_TEST_PID" ;;
    is-active)
        if [ -s "$K9_TEST_BROKER_INACTIVE" ] && [ "$3" = redimo-nexus-k9.service ]; then exit 3; fi ;;
    daemon-reload)
        if [ -s "$K9_TEST_RELOAD_FAIL" ]; then : > "$K9_TEST_RELOAD_FAIL"; exit 1; fi ;;
esac
exit 0
STUB
# systemd-analyze verify answers with the status in $K9_TEST_VERIFY_RC; before it answers, the file named in
# $K9_TEST_VERIFY_CHMOD gets the owner 65534:65534 and the mode 0600 (a live unit whose owner, group and mode change
# while the units are replaced; real chown and chmod, also on the way back).
{ echo '#!/bin/sh'; echo 'echo "systemd-analyze $*" >> "$K9_TEST_CALLS"'
  echo 'if [ -s "$K9_TEST_VERIFY_CHMOD" ]; then f=$(cat "$K9_TEST_VERIFY_CHMOD"); chown 65534:65534 -- "$f"; chmod 0600 -- "$f"; fi'
  echo 'exit "$(cat "$K9_TEST_VERIFY_RC" 2>/dev/null || echo 0)"'; } > "$stub/systemd-analyze"
{ echo '#!/bin/sh'; echo 'echo "mariadb $*" >> "$K9_TEST_CALLS"'; echo 'exit 0'; } > "$stub/mariadb"
# install and mv pass through to the real tools (R7 of 845edb7, finding N3). A copy of the release file named in
# $K9_TEST_TAMPER gets one more line, as if that file changed between its check and its copy; a copy of the one named
# in $K9_TEST_MODE becomes group-writable and a copy of the one named in $K9_TEST_OWNER gets another owner (R365 of
# Codex); with $K9_TEST_RESTORE_FAIL a copy back from the previous units fails. A rename onto the path in
# $K9_TEST_MV_FAIL fails; before a rename onto the path in $K9_TEST_MV_CRASH the run dies without its EXIT trap, as in
# a crash of the host (SIGKILL); right after a rename onto the path in $K9_TEST_MV_TERM the run gets SIGTERM (once).
# Right after the copy into a temporary Kimi binding (.k9-device.*), the file named in $K9_TEST_RACE appears as the
# Kimi binding, as if it had been published while the run published its own.
export K9_TEST_TAMPER=$work/tamper K9_TEST_RESTORE_FAIL=$work/restore-fail K9_TEST_MV_FAIL=$work/mv-fail \
       K9_TEST_MODE=$work/mode K9_TEST_OWNER=$work/owner K9_TEST_MV_CRASH=$work/mv-crash K9_TEST_MV_TERM=$work/mv-term \
       K9_TEST_RACE=$work/race K9_TEST_REAL_INSTALL=$(command -v install) K9_TEST_REAL_MV=$(command -v mv)
cat > "$stub/install" <<'STUB'
#!/bin/sh
for last; do :; done
if [ -s "$K9_TEST_RESTORE_FAIL" ]; then
    case "$*" in */redimo-nexus-k9-install.*) exit 1 ;; esac
fi
"$K9_TEST_REAL_INSTALL" "$@" || exit $?
if [ -s "$K9_TEST_TAMPER" ]; then
    for arg; do [ "$arg" != "$(cat "$K9_TEST_TAMPER")" ] || echo '# changed after its check' >> "$last"; done
fi
if [ -s "$K9_TEST_MODE" ]; then
    for arg; do [ "$arg" != "$(cat "$K9_TEST_MODE")" ] || chmod g+w -- "$last"; done
fi
if [ -s "$K9_TEST_OWNER" ]; then
    for arg; do [ "$arg" != "$(cat "$K9_TEST_OWNER")" ] || chown 65534:65534 -- "$last"; done
fi
if [ -s "$K9_TEST_RACE" ]; then
    case "$last" in */.k9-device.*) cp -p -- "$(cat "$K9_TEST_RACE")" /etc/redimo-nexus/k9-kimi-device-id ;; esac
fi
exit 0
STUB
cat > "$stub/mv" <<'STUB'
#!/bin/sh
for last; do :; done
if [ -s "$K9_TEST_MV_FAIL" ] && [ "$last" = "$(cat "$K9_TEST_MV_FAIL")" ]; then exit 1; fi
if [ -s "$K9_TEST_MV_CRASH" ] && [ "$last" = "$(cat "$K9_TEST_MV_CRASH")" ]; then kill -KILL "$PPID"; exit 1; fi
"$K9_TEST_REAL_MV" "$@" || exit $?
if [ -s "$K9_TEST_MV_TERM" ] && [ "$last" = "$(cat "$K9_TEST_MV_TERM")" ]; then
    : > "$K9_TEST_MV_TERM"
    kill -TERM "$PPID"
fi
exit 0
STUB
# busctl answers as the manager after a reload: the broker credential of the installed drop-in, or none when
# $K9_TEST_BUSCTL is not empty (a manager that does not hold the new drop-in).
export K9_TEST_BUSCTL=$work/busctl-wrong
cat > "$stub/busctl" <<'STUB'
#!/bin/sh
echo "busctl $*" >> "$K9_TEST_CALLS"
unit=/org/freedesktop/systemd1/unit/redimo_2dnexus_2dk9_2eservice
conf=/etc/systemd/system/redimo-nexus-k9.service.d/credential.conf
case "$*" in
    "call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager LoadUnit s redimo-nexus-k9.service")
        echo "o \"$unit\"" ;;
    "get-property org.freedesktop.systemd1 $unit org.freedesktop.systemd1.Service LoadCredential LoadCredentialEncrypted")
        if [ -s "$K9_TEST_BUSCTL" ]; then
            printf 'a(ss) 0\na(ss) 0\n'
        elif grep -qx 'LoadCredential=k9-broker-token:/run/redimo-nexus-k9-cred/k9-broker-token' "$conf" 2>/dev/null; then
            printf 'a(ss) 1 "k9-broker-token" "/run/redimo-nexus-k9-cred/k9-broker-token"\na(ss) 0\n'
        elif grep -qx 'LoadCredentialEncrypted=k9-broker-token:/etc/redimo-nexus/credentials/k9-broker-token.cred' "$conf" 2>/dev/null; then
            printf 'a(ss) 0\na(ss) 1 "k9-broker-token" "/etc/redimo-nexus/credentials/k9-broker-token.cred"\n'
        else
            printf 'a(ss) 0\na(ss) 0\n'
        fi ;;
    *) exit 1 ;;
esac
STUB
for c in systemctl systemd-analyze mariadb busctl install mv; do
    chmod 0755 "$stub/$c"
    [[ $(PATH=$stub:$PATH command -v "$c") = "$stub/$c" ]] || { echo "K9 install mode: the $c stub is not used." >&2; exit 2; }
done
fail() { echo "FAIL $*" >&2; exit 1; }
units=/etc/systemd/system
install -d -m 0755 "$units"
dropin=$units/redimo-nexus-k9.service.d/credential.conf
marker=/etc/redimo-nexus/k9-credential-mode
plain=(redimo-nexus-k9.service redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket
       redimo-nexus-k9-lease-files.socket redimo-nexus-k9-lease-files.service)
run() { PATH=$stub:$PATH bash "$src/install-k9.sh" /run/mysqld/mysqld.sock "$@" < /dev/null > /dev/null; }
# The same run with what it says (stdout and stderr) as the result.
said() { PATH=$stub:$PATH bash "$src/install-k9.sh" /run/mysqld/mysqld.sock "$@" < /dev/null 2>&1; }
leftovers() {
    [[ -z $(find "$units" /etc/redimo-nexus -maxdepth 2 -name '.k9-*' -print -quit 2> /dev/null) ]] \
        || fail "$1: a temporary copy stayed beside the live units, the adapters or the mode file"
}
# The records of runs that are not over: a crash of the host leaves one, every other run takes its own away.
runs_dir=/var/lib/redimo-nexus-k9-runs
records() { find "$runs_dir" -type f -printf '%f\n' 2> /dev/null | LC_ALL=C sort; }
# The directories of previous copies a run keeps in /run (a new start of the host empties /run).
kept_runs() { find /run -maxdepth 1 -name 'redimo-nexus-k9-install.*' -print | LC_ALL=C sort; }
expect() {
    cmp -s "$dropin" "$src/redimo-nexus-k9-credential-$1.conf" || fail "$2: the drop-in is not $1"
    [[ $(< "$marker") = "$1" ]] || fail "$2: the recorded mode is not $1"
}
refused() {
    local rc=0
    run "${@:2}" || rc=$?
    [[ $rc = "$1" ]] || fail "exit $rc instead of $1 for: ${*:2}"
}
installed() {
    local name
    for name in "${plain[@]}"; do cmp -s "$src/$name" "$units/$name" || fail "$1: $name is not installed as released"; done
    cmp -s "$src/redimo-nexus-k9-worker.service" "$units/redimo-nexus-k9-worker@.service" \
        || fail "$1: the worker service template is not installed as redimo-nexus-k9-worker@.service"
    cmp -s "$src/redimo-nexus-k9-worker.socket" "$units/redimo-nexus-k9-worker@.socket" \
        || fail "$1: the worker socket template is not installed as redimo-nexus-k9-worker@.socket"
    [[ ! -e $units/redimo-nexus-k9-worker.service && ! -e $units/redimo-nexus-k9-worker.socket ]] \
        || fail "$1: a template is installed under its release name"
}

# Release names: what build_foundation.py, nexus_upgrade.py and the other release parsers accept.
for file in "$foundation"/install-k9.sh "$foundation"/k9* "$foundation"/redimo-nexus-k9*; do
    [[ $(basename -- "$file") =~ ^[a-zA-Z0-9_-][a-zA-Z0-9._-]*$ ]] || fail "release name $(basename -- "$file")"
done

rm -f -- "$marker" "$dropin"
run;              expect product 'a fresh installation without a flag'
installed 'a fresh installation'
: > "$K9_TEST_CALLS"
refused 1 --ecosystem
[[ ! -s $K9_TEST_CALLS ]] || fail 'external option reached a service tool'
run --product; expect product 'explicit product'
grep -qxF "systemd-analyze verify --man=no -- ${plain[*]/#/$units/} redimo-nexus-k9-worker@k9.socket redimo-nexus-k9-worker@k9.service" "$K9_TEST_CALLS" \
    || grep -q '^systemd-analyze verify --man=no -- .*redimo-nexus-k9-worker@[a-z0-9_-]*\.socket' "$K9_TEST_CALLS" \
    || fail 'systemd-analyze verify did not check the installed units and a worker instance'
[[ $(grep -n -m1 '^systemd-analyze verify' "$K9_TEST_CALLS" | cut -d: -f1) -lt $(grep -n -m1 '^systemctl daemon-reload' "$K9_TEST_CALLS" | cut -d: -f1) ]] \
    || fail 'daemon-reload ran before systemd-analyze verify'
# The credential is read back from systemd after the reload and before anything is enabled or started.
line() { grep -n -m1 "$1" "$K9_TEST_CALLS" | cut -d: -f1; }
# The last matching call: the state of the broker is read before its restart as well (R7 of 845edb7, finding N2).
last() { grep -n "$1" "$K9_TEST_CALLS" | tail -n 1 | cut -d: -f1; }
[[ -n $(line '^busctl get-property ') && $(line '^systemctl daemon-reload') -lt $(line '^busctl get-property ') \
   && $(line '^busctl get-property ') -lt $(line '^systemctl enable') ]] \
    || fail 'the credential was not read from systemd between the reload and the enable'
: > "$K9_TEST_CALLS"
run; expect product 'repeated local setup'
! grep -q '^systemctl stop' "$K9_TEST_CALLS" || fail 'unchanged local drop-in stopped the broker'
install -d -m 0700 /etc/redimo-nexus/credentials
# An empty credential is no credential (ConditionFileNotEmpty= of the unit): the broker is not restarted.
: > /etc/redimo-nexus/credentials/k9-broker-token.cred
: > "$K9_TEST_CALLS"
run; expect product 'an empty credential'
! grep -q '^systemctl restart' "$K9_TEST_CALLS" || fail 'the broker was restarted with an empty credential'
# R7 of 845edb7, finding N5: without its credential the run says whether a broker started earlier still runs or the
# broker waits.
out=$(said) || fail 'an empty credential with a running broker failed the run'
grep -q 'still runs with the credential it loaded then' <<< "$out" && ! grep -q 'so the broker waits' <<< "$out" \
    || fail 'a running broker without its credential was reported as waiting'
echo inactive > "$K9_TEST_BROKER_INACTIVE"
out=$(said) || fail 'an empty credential with a stopped broker failed the run'
: > "$K9_TEST_BROKER_INACTIVE"
grep -q 'so the broker waits' <<< "$out" && grep -q 'provision --first' <<< "$out" \
    || fail 'a stopped broker without its credential was not reported as waiting'
printf 'K9 QA: stands for a credential\n' > /etc/redimo-nexus/credentials/k9-broker-token.cred
: > "$K9_TEST_CALLS"
run; expect product 'local credential present'
[[ -n $(line '^systemctl reset-failed redimo-nexus-k9.service') && -n $(line '^systemctl restart redimo-nexus-k9.service') ]] || fail 'the broker was not reset and restarted'
# R7 of 1ff6e37, finding N2: the start limits are reset before the sockets start, the state of the broker is read
# after its restart, and the sockets are checked again after it.
[[ $(line '^systemctl reset-failed redimo-nexus-k9.service') -lt $(line '^systemctl start ') \
   && $(line '^systemctl reset-failed redimo-nexus-k9-console.socket') -lt $(line '^systemctl start ') ]] \
    || fail 'a start limit was not reset before the sockets started'
[[ $(line '^systemctl restart redimo-nexus-k9.service') -lt $(last '^systemctl show .*redimo-nexus-k9.service') ]] \
    || fail 'the state of the broker was not read after its restart'
# R7 of 845edb7, finding N2: its main process is read before the restart, so a restart that keeps it is seen.
[[ $(line '^systemctl show .*redimo-nexus-k9.service') -lt $(line '^systemctl restart redimo-nexus-k9.service') ]] \
    || fail 'the main process of the broker was not read before its restart'
[[ $(grep -c '^systemctl is-active --quiet redimo-nexus-k9-console.socket' "$K9_TEST_CALLS") = 2 ]] \
    || fail 'the sockets were not checked again after the start of the broker'
# R7 of 845edb7, finding N2: a restart that systemd refuses stops the run, and so does a broker that still has the
# main process it had before the restart; the mode stays recorded and a run with a real restart completes.
echo 1 > "$K9_TEST_RESTART_RC"
out=$(said) && fail 'a refused restart passed'
: > "$K9_TEST_RESTART_RC"
grep -q 'systemd did not restart the broker' <<< "$out" || fail 'a refused restart was not named'
expect product 'a refused restart'
echo keep > "$K9_TEST_KEEP_PID"
out=$(said) && fail 'a broker that kept its main process passed'
: > "$K9_TEST_KEEP_PID"
grep -q 'still runs the main process' <<< "$out" || fail 'a broker that kept its main process was not named'
expect product 'a broker that kept its main process'
out=$(said) || fail 'a restart with a new main process failed'
grep -Eq 'was restarted with its credential \(main process [0-9]+ -> [0-9]+\)' <<< "$out" \
    || fail 'a restart did not name the main process before and after it'
expect product 'a restart with a new main process'
# A broker that did not run before the restart (main process 0) is said to be started, not restarted.
echo 0 > "$K9_TEST_PID"
out=$(said) || fail 'a start of a broker that did not run failed'
grep -Eq 'was started with its credential \(main process [1-9][0-9]*\)' <<< "$out" \
    || fail 'a start of a broker that did not run was called a restart'
expect product 'a start of a broker that did not run'
# A broker that does not keep running fails the run; the mode stays recorded.
printf 'ActiveState=failed\nSubState=failed\nMainPID=0\nNRestarts=0\n' > "$K9_TEST_BROKER"
refused 1
expect product 'a broker that does not keep running'
: > "$K9_TEST_BROKER"
rm -- /etc/redimo-nexus/credentials/k9-broker-token.cred
# A manager that does not hold the credential of the mode after the reload fails the run.
echo wrong > "$K9_TEST_BUSCTL"
refused 1 --product
: > "$K9_TEST_BUSCTL"
run --product;    expect product 'the run after a manager without the credential'
run;              expect product 'a setup run after the failed read'
refused 2 --bogus
expect product 'an unknown flag'
refused 1 --ecosystem
mv -f -T -- "$marker" "$marker.real"
ln -s -- "$marker.real" "$marker"
refused 1
refused 1 --product
rm -f -- "$marker"
mv -f -T -- "$marker.real" "$marker"
expect product 'a linked mode file'
installed 'the mode runs'

# A damaged or incomplete mode file stops every run except --remove before any change (Codex R7 24e4ac10, finding 3):
# no unit, drop-in, mode file or account file changes and nothing reaches systemctl, systemd-analyze or mariadb.
state() {
    { find "$units" /etc/redimo-nexus -path '*redimo-nexus*' \( -type f -o -type l \) -print0 | LC_ALL=C sort -z \
          | xargs -0 -r sha256sum --; sha256sum -- /etc/passwd /etc/group /etc/shadow /etc/gshadow || true; } | sha256sum
}
# A stricter local target must not be normalized to 0644, even when its bytes match.
for target in "$units/redimo-nexus-k9-worker@.service" "$dropin"; do
    cp -p -- "$target" "$work/metadata-original"
    for content in same different; do
        [[ $content = same ]] || printf '# local comment\n' >> "$target"
        chmod 0600 "$target"
        before=$(state)
        metadata=$(stat -c '%u:%g:%a:%i' -- "$target")
        : > "$K9_TEST_CALLS"
        refused 1 --product
        [[ $(state) = "$before" && $(stat -c '%u:%g:%a:%i' -- "$target") = "$metadata" && ! -s $K9_TEST_CALLS ]] \
            || fail "a stricter $content target changed during refusal"
    done
    cp -p -- "$work/metadata-original" "$target"
    chown 65534:65534 "$target"
    before=$(state)
    metadata=$(stat -c '%u:%g:%a:%i' -- "$target")
    : > "$K9_TEST_CALLS"
    refused 1 --product
    [[ $(state) = "$before" && $(stat -c '%u:%g:%a:%i' -- "$target") = "$metadata" && ! -s $K9_TEST_CALLS ]] \
        || fail 'a foreign owner was changed during refusal'
    cp -p -- "$work/metadata-original" "$target"
done
# R371 of Codex, finding a: a file put back gets the owner, group and mode it had, and bytes and metadata are compared
# also where the bytes did not change (systemd-analyze verify refuses after the owner, group and mode of a live unit
# with the same bytes changed while the units were replaced).
live=$units/redimo-nexus-k9-console.socket
meta=$(stat -c '%u:%g:%a' -- "$live")
before=$(state)
echo "$live" > "$K9_TEST_VERIFY_CHMOD"
echo 1 > "$K9_TEST_VERIFY_RC"
refused 1
echo 0 > "$K9_TEST_VERIFY_RC"
: > "$K9_TEST_VERIFY_CHMOD"
[[ $meta = 0:0:644 && $(state) = "$before" && $(stat -c '%u:%g:%a' -- "$live") = "$meta" ]] \
    || fail 'a unit with the same bytes and another owner and mode was not put back with its owner, group and mode'
leftovers 'a unit put back with its mode'
[[ -z $(records) ]] || fail 'a refused run left the record of its run'
# R371 of Codex, finding c: a failure after systemd-analyze verify (a manager that does not hold the credential of the
# mode after the reload) puts back every file the run replaced, units, drop-in and adapters with their owner, group and
# mode; an adapter the run added goes, systemd reloads the previous units and the mode file stays. With --units a
# failed reload puts the previous units back the same way.
kept=/etc/redimo-nexus/k9-adapters/k9_qa_kept
printf '#!/usr/bin/python3 -IB\n# K9 QA: an adapter of the installed release\n' > "$src/k9-adapter-k9_qa_kept.py"
sums
run;              expect product 'a release with an adapter that stays'
cp -p -- "$src/redimo-nexus-k9.service" "$work/service.c"
echo '# a later release' >> "$src/redimo-nexus-k9.service"
echo '# a later release' >> "$src/k9-adapter-k9_qa_kept.py"
printf '#!/usr/bin/python3 -IB\n# K9 QA: an adapter of the later release\n' > "$src/k9-adapter-k9_qa_new.py"
sums
cp -p -- "$marker" "$work/marker.c"
before=$(state)
echo wrong > "$K9_TEST_BUSCTL"
: > "$K9_TEST_CALLS"
out=$(said) && fail 'a run whose manager does not hold the credential after the reload passed'
: > "$K9_TEST_BUSCTL"
[[ $(state) = "$before" && ! -e /etc/redimo-nexus/k9-adapters/k9_qa_new ]] \
    || fail 'a failure after the verification did not put back the units and the adapters'
[[ $(stat -c '%u:%g:%a' -- "$kept") = 0:0:755 && $(stat -c '%u:%g:%a' -- "$units/redimo-nexus-k9.service") = 0:0:644 ]] \
    || fail 'a file put back after the verification lost its owner, group or mode'
cmp -s "$work/marker.c" "$marker" || fail 'a failure after the verification changed the mode file'
[[ $(grep -c '^systemctl daemon-reload' "$K9_TEST_CALLS") = 2 ]] || fail 'systemd was not reloaded with the previous units'
grep -qF 'systemd does not hold the product credential of the broker; the previous units are back, systemd reloaded them' <<< "$out" \
    || fail 'the return after the verification was not named'
leftovers 'a failure after the verification'
echo once > "$K9_TEST_RELOAD_FAIL"
: > "$K9_TEST_CALLS"
out=$(said --units) && fail 'a failed reload with --units passed'
[[ $(state) = "$before" ]] || fail 'a failed reload with --units left the units of the later release'
[[ $(grep -c '^systemctl daemon-reload' "$K9_TEST_CALLS") = 2 ]] || fail 'the previous units were not reloaded after a failed reload'
grep -qF 'systemctl daemon-reload failed; the previous units are back, systemd reloaded them' <<< "$out" \
    || fail 'the return after a failed reload was not named'
leftovers 'a failed reload with --units'
cp -p -- "$work/service.c" "$src/redimo-nexus-k9.service"
rm -f -- "$src/k9-adapter-k9_qa_kept.py" "$src/k9-adapter-k9_qa_new.py" "$kept"
sums
run;              expect product 'the release after the returns'
installed 'the release after the returns'
[[ -z $(records) ]] || fail 'a run left the record of its run'
# R371 of Codex, finding b: a file with a K9 prefix that no run of the installer recorded stays through a run, --units
# and --remove (one has the exact form of a run that was never recorded), and the run says how many there are; the
# files of a recorded run go (a crash leaves them, see below).
foreign=("$units/.k9-unit.local-copy" "$units/.k9-unit.0123456789abcdef.AbC123" "${dropin%/*}/.k9-dropin.keep"
         /etc/redimo-nexus/k9-adapters/.k9-adapter.manual.py /etc/redimo-nexus/.k9-mode.0123456789abcdef.Zz9Zz9)
for file in "${foreign[@]}"; do printf 'K9 QA: a local file\n' > "$file"; done
out=$(said) || fail 'a run beside local files with a K9 prefix failed'
grep -qF "K9: ${#foreign[@]} files with a K9 prefix that no recorded run made stay in place." <<< "$out" \
    || fail 'the local files with a K9 prefix were not named'
run --units
run --remove
for file in "${foreign[@]}"; do [[ -f $file ]] || fail "$file, which no run recorded, was deleted"; done
[[ -d ${dropin%/*} ]] || fail '--remove took away a drop-in directory with a local file'
rm -f -- "${foreign[@]}"
run --product;    expect product 'an installation after the local files'
installed 'an installation after the local files'
# R371 of Codex: a directory of K9 is used as it is. A stricter one keeps its mode; one that others can write stops the
# run before any change.
chmod 0700 /etc/redimo-nexus/k9-adapters
run;              expect product 'a stricter adapter directory'
[[ $(stat -c %a /etc/redimo-nexus/k9-adapters) = 700 ]] || fail 'a stricter adapter directory was changed'
chmod 0755 /etc/redimo-nexus/k9-adapters
for dir in "${dropin%/*}" /etc/redimo-nexus/k9-adapters /etc/redimo-nexus "$runs_dir"; do
    dmode=$(stat -c %a -- "$dir")
    chmod g+w -- "$dir"
    before=$(state)
    : > "$K9_TEST_CALLS"
    refused 1
    [[ $(state) = "$before" && ! -s $K9_TEST_CALLS ]] || fail "$dir, writable by its group, changed the installation"
    chmod "$dmode" -- "$dir"
done
cp -p -- "$marker" "$work/marker.keep"
printf 'ecosystem\n' > "$marker"
cp -- "$src/redimo-nexus-k9-credential-ecosystem.conf" "$dropin"
before=$(state)
: > "$K9_TEST_CALLS"
for flags in '' --units --product --ecosystem; do refused 1 $flags; done
[[ $(state) = "$before" && ! -s $K9_TEST_CALLS ]] || fail 'legacy marker changed the installation'
cp -- "$work/marker.keep" "$marker"
cp -- "$src/redimo-nexus-k9-credential-product.conf" "$dropin"
# Each entry is a printf format: the bytes of one damaged mode file (empty, cut, extra line, case, blanks, no
# newline, two newlines, a leading newline, CRLF, a NUL byte).
for damaged in '' 'ecosys\n' 'product\nextra\n' 'ECOSYSTEM\n' 'ecosystem \n' 'ecosystem' 'ecosystem\n\n' \
               '\necosystem\n' 'ecosystem\r\n' 'product\0\n'; do
    # shellcheck disable=SC2059
    printf "$damaged" > "$marker"
    before=$(state)
    : > "$K9_TEST_CALLS"
    for flags in '' --ecosystem --product --units; do refused 1 $flags; done
    [[ $(state) = "$before" ]] || fail "a damaged mode file '$damaged' changed the installation"
    [[ ! -s $K9_TEST_CALLS ]] || fail "a damaged mode file '$damaged' reached a service tool"
done
rm -f -- "$marker"
mkdir -- "$marker"
refused 1
rmdir -- "$marker"
# A drop-in without a mode file is no new installation: no default, no change.
before=$(state)
refused 1
[[ $(state) = "$before" ]] || fail 'a drop-in without a mode file changed the installation'
cp -p -- "$work/marker.keep" "$marker"
run;              expect product 'the repaired mode file'
installed 'the damaged mode file runs'

# A drop-in without a mode file, every call (Codex R7 07c0c52, F3): no flag, --units and the other mode stop before
# any change and reach no service tool; a changed drop-in stops even the explicit run of its mode; only the explicit
# run of the mode whose release drop-in is installed byte for byte records the mode again.
rm -- "$marker"
cp -- "$src/redimo-nexus-k9-credential-ecosystem.conf" "$dropin"
before=$(state)
: > "$K9_TEST_CALLS"
for flags in '' --units --product --ecosystem; do refused 1 $flags; done
[[ $(state) = "$before" && ! -s $K9_TEST_CALLS ]] || fail 'unmarked historical drop-in changed'
cp -- "$src/redimo-nexus-k9-credential-product.conf" "$dropin"
for flags in '' --units --ecosystem; do refused 1 $flags; done
run --product; expect product 'explicit adoption of exact local drop-in'
# A refused verification leaves the mode file as it was (Codex R7 07c0c52, F4): byte for byte, or still absent; the
# drop-in is back and the next run without a flag picks the same mode.
cp -p -- "$marker" "$work/marker.before"
cp -p -- "$dropin" "$work/dropin.before"
echo 1 > "$K9_TEST_VERIFY_RC"
refused 1 --product
echo 0 > "$K9_TEST_VERIFY_RC"
cmp -s "$work/marker.before" "$marker" || fail 'a refused verification changed the mode file'
cmp -s "$work/dropin.before" "$dropin" || fail 'a refused verification left the new drop-in'
run;              expect product 'a setup run after a refused verification'
rm -f -- "$marker" "$dropin"
echo 1 > "$K9_TEST_VERIFY_RC"
refused 1 --product
echo 0 > "$K9_TEST_VERIFY_RC"
[[ ! -e $marker && ! -e $dropin ]] || fail 'a refused first verification left a mode file or a drop-in'
run --product;     expect product 'fresh local retry'
installed 'the refused verifications'

# Accounts: home /nonexistent, shell /usr/sbin/nologin, the own group and no other; nexus-k9-workers comes only from
# SupplementaryGroups= of the units. A static membership an earlier release added goes, a repeated run changes no
# account file, and an account with a login shell or another group stops the run before any change.
mapfile -t names < <(getent passwd | cut -d: -f1 | grep -E '^(nexus-k9|nxv-[a-z0-9_-]+)$' | LC_ALL=C sort)
((${#names[@]} >= 2)) && [[ ${names[0]} = nexus-k9 ]] || fail 'the K9 accounts are missing'
accounts() {
    local name home shell
    for name in "${names[@]}"; do
        IFS=: read -r _ _ _ _ _ home shell <<< "$(getent passwd "$name")"
        [[ $home = /nonexistent && $shell = /usr/sbin/nologin ]] || fail "$1: $name has the home $home and the shell $shell"
        [[ $(id -Gn -- "$name") = "$name" ]] || fail "$1: $name is in the groups $(id -Gn -- "$name")"
    done
    [[ ! -e /nonexistent ]] || fail "$1: /nonexistent exists"
    grep -q 'SupplementaryGroups=nexus-k9-workers' "$units/redimo-nexus-k9.service" \
        && grep -q 'SupplementaryGroups=nexus-k9-workers' "$units/redimo-nexus-k9-worker@.service" \
        || fail "$1: the units do not add nexus-k9-workers"
}
accounts 'the installed accounts'
for name in "${names[@]}"; do usermod -aG nexus-k9-workers "$name"; done
run;              expect product 'a run over static memberships'
accounts 'a run over static memberships'
files=$(sha256sum -- /etc/passwd /etc/group /etc/shadow /etc/gshadow || true)
run;              expect product 'a repeated run'
[[ $(sha256sum -- /etc/passwd /etc/group /etc/shadow /etc/gshadow || true) = "$files" ]] \
    || fail 'a repeated run changed an account file'
usermod -s /bin/bash "${names[1]}"
before=$(state)
refused 1
[[ $(state) = "$before" ]] || fail 'an account with a login shell changed the installation'
usermod -s /usr/sbin/nologin "${names[1]}"
groupadd --system k9-test-extra
usermod -aG k9-test-extra "${names[0]}"
before=$(state)
refused 1
[[ $(state) = "$before" ]] || fail 'an account in another group changed the installation'
gpasswd -d "${names[0]}" k9-test-extra > /dev/null
groupdel k9-test-extra
run;              expect product 'the repaired accounts'
accounts 'the repaired accounts'

# Nothing unverified is installed, nothing is written through a link or beside the fixed names.
cp -p -- "$src/redimo-nexus-k9-worker.service" "$work/worker.keep"
echo '# not released' >> "$src/redimo-nexus-k9-worker.service"
refused 1
cmp -s "$work/worker.keep" "$units/redimo-nexus-k9-worker@.service" || fail 'a unit that differs from SHA256SUMS was installed'
cp -p -- "$work/worker.keep" "$src/redimo-nexus-k9-worker.service"
cp -p -- "$src/SHA256SUMS" "$work/sums.keep"
grep -v '  redimo-nexus-k9-readers.socket$' "$work/sums.keep" > "$src/SHA256SUMS"
refused 1
cp -p -- "$work/sums.keep" "$src/SHA256SUMS"
: > "$units/redimo-nexus-k9-worker.socket"
refused 1
rm -f -- "$units/redimo-nexus-k9-worker.socket"
mv -f -T -- "$units/redimo-nexus-k9-worker@.socket" "$work/socket.keep"
ln -s -- "$work/socket.keep" "$units/redimo-nexus-k9-worker@.socket"
refused 1
rm -f -- "$units/redimo-nexus-k9-worker@.socket"
mv -f -T -- "$work/socket.keep" "$units/redimo-nexus-k9-worker@.socket"
installed 'the refused runs'

# R7 of 845edb7, finding N3: a unit or the drop-in that changes between its check and its copy never reaches its live
# name (the live file keeps its inode), nothing is reloaded and no temporary copy stays behind.
for changed in redimo-nexus-k9-readers.socket redimo-nexus-k9-credential-product.conf; do
    live=$units/redimo-nexus-k9-readers.socket
    [[ $changed = redimo-nexus-k9-readers.socket ]] || live=$dropin
    inode=$(stat -c %i -- "$live")
    before=$(state)
    echo "$changed" > "$K9_TEST_TAMPER"
    : > "$K9_TEST_CALLS"
    refused 1
    : > "$K9_TEST_TAMPER"
    [[ $(stat -c %i -- "$live") = "$inode" && $(state) = "$before" ]] || fail "$changed changed after its check reached its live name"
    ! grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail "daemon-reload after $changed changed after its check"
    leftovers "$changed changed after its check"
done
# A rename that fails puts the previous units back without a reload; when a copy back fails as well, the previous
# copies are kept and named.
cp -p -- "$src/redimo-nexus-k9.service" "$work/service.keep"
echo '# a later release' >> "$src/redimo-nexus-k9.service"
sums
before=$(state)
echo "$units/redimo-nexus-k9-lease-files.service" > "$K9_TEST_MV_FAIL"
: > "$K9_TEST_CALLS"
refused 1
[[ $(state) = "$before" ]] || fail 'a failed rename did not put the previous units back'
! grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail 'daemon-reload after a failed rename'
leftovers 'a failed rename'
echo fail > "$K9_TEST_RESTORE_FAIL"
out=$(said) && fail 'a failed rename with a failed copy back passed'
: > "$K9_TEST_MV_FAIL"
: > "$K9_TEST_RESTORE_FAIL"
kept=$(sed -n 's/.*the previous copies are kept in \(\/run\/redimo-nexus-k9-install\.[A-Za-z0-9]*\)\..*/\1/p' <<< "$out")
[[ -n $kept && -d $kept ]] && cmp -s "$kept/redimo-nexus-k9.service" "$work/service.keep" \
    || fail 'the previous copies were not kept after a failed copy back'
grep -q 'not every previous unit is back' <<< "$out" || fail 'a failed copy back was reported as a complete one'
rm -rf -- "$kept"
leftovers 'a failed copy back'
cp -p -- "$work/service.keep" "$src/redimo-nexus-k9.service"
sums
run;              expect product 'the release after a failed rename'
installed 'the release after a failed rename'

# R365 of Codex on finding N3: a copy that is not a root:root file with the mode it was installed with never reaches
# its live name (a unit, the drop-in, an adapter); nothing is reloaded and no temporary copy stays behind.
printf '#!/usr/bin/python3 -IB\n# K9 QA: stands for an adapter of the release\n' > "$src/k9-adapter-k9_qa_probe.py"
sums
run;              expect product 'a release with an adapter'
probe=/etc/redimo-nexus/k9-adapters/k9_qa_probe
cmp -s "$src/k9-adapter-k9_qa_probe.py" "$probe" && [[ $(stat -c '%u:%g:%a' -- "$probe") = 0:0:755 ]] \
    || fail 'the adapter is not installed as a root:root file with the mode 0755'
for changed in redimo-nexus-k9-readers.socket redimo-nexus-k9-credential-product.conf k9-adapter-k9_qa_probe.py; do
    case $changed in
        redimo-nexus-k9-readers.socket) live=$units/$changed ;;
        k9-adapter-*) live=$probe ;;
        *) live=$dropin ;;
    esac
    for flag in "$K9_TEST_MODE" "$K9_TEST_OWNER"; do
        inode=$(stat -c %i -- "$live")
        before=$(state)
        echo "$changed" > "$flag"
        : > "$K9_TEST_CALLS"
        out=$(said) && fail "a copy of $changed with another owner or mode passed"
        : > "$flag"
        grep -qF "K9: the copy of $changed is not a root:root file with the mode" <<< "$out" \
            || fail "a copy of $changed with another owner or mode was not named"
        [[ $(stat -c %i -- "$live") = "$inode" && $(state) = "$before" ]] \
            || fail "a copy of $changed with another owner or mode reached its live name"
        ! grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail "daemon-reload after a copy of $changed with another owner or mode"
        leftovers "a copy of $changed with another owner or mode"
    done
done
rm -f -- "$src/k9-adapter-k9_qa_probe.py" "$probe"
sums

# R365 of Codex on finding N3: the renames are one per file. A signal that stops the run between two of them puts the
# previous units back without a reload. After a crash of the host between two of them (SIGKILL, no EXIT trap; a new
# start empties /run) each live unit is a complete file of one release; a new run of the intended release, forward or
# back, makes the set whole and removes the temporary copies, and --remove takes back a first installation.
mkdir -- "$work/earlier" "$work/later"
released=("${plain[@]}" redimo-nexus-k9-worker.service redimo-nexus-k9-worker.socket)
for name in "${released[@]}"; do cp -p -- "$src/$name" "$work/earlier/$name"; done
echo '# a later release' >> "$src/redimo-nexus-k9.service"
echo '# a later release' >> "$src/redimo-nexus-k9-worker.service"
for name in "${released[@]}"; do cp -p -- "$src/$name" "$work/later/$name"; done
sums
complete() {
    local name live
    for name in "${released[@]}"; do
        live=$units/$(sed 's/^redimo-nexus-k9-worker\./redimo-nexus-k9-worker@./' <<< "$name")
        cmp -s "$work/earlier/$name" "$live" || cmp -s "$work/later/$name" "$live" \
            || fail "$1: $live is not a complete file of one release"
    done
}
runs=$(kept_runs)
before=$(state)
echo "$units/redimo-nexus-k9.service" > "$K9_TEST_MV_TERM"
: > "$K9_TEST_CALLS"
out=$(said) && fail 'a run stopped by a signal passed'
: > "$K9_TEST_MV_TERM"
[[ $(state) = "$before" ]] || fail 'a run stopped by a signal did not put the previous units back'
grep -qF 'the run was stopped while the units were replaced; the previous units are back' <<< "$out" \
    || fail 'a run stopped by a signal was not named'
! grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail 'daemon-reload after a run stopped by a signal'
leftovers 'a run stopped by a signal'
[[ $(kept_runs) = "$runs" ]] || fail 'a run stopped by a signal kept its previous copies'
for direction in forward back; do
    if [[ $direction = back ]]; then
        cp -p -- "$work/earlier/redimo-nexus-k9.service" "$work/earlier/redimo-nexus-k9-worker.service" "$src/"
        sums
    fi
    # The crash comes before the fifth rename: the first unit is renamed, the worker template is not.
    echo "$units/redimo-nexus-k9-lease-files.service" > "$K9_TEST_MV_CRASH"
    refused 137
    : > "$K9_TEST_MV_CRASH"
    complete "a crash on the way $direction"
    cmp -s "$src/redimo-nexus-k9.service" "$units/redimo-nexus-k9.service" \
        && ! cmp -s "$src/redimo-nexus-k9-worker.service" "$units/redimo-nexus-k9-worker@.service" \
        || fail "a crash on the way $direction did not leave a set of two releases"
    [[ -n $(find "$units" -maxdepth 2 -name '.k9-*' -print -quit) ]] \
        || fail "a crash on the way $direction left no temporary copy"
    record=$(records)
    [[ $record =~ ^[0-9a-f]{16}$ && -n $(find "$units" -maxdepth 1 -name ".k9-unit.$record.*" -print -quit) ]] \
        || fail "a crash on the way $direction left no record of the run beside its temporary copies"
    rm -rf -- /run/redimo-nexus-k9-install.*
    : > "$K9_TEST_CALLS"
    run;          expect product "a new run after a crash on the way $direction"
    installed "a new run after a crash on the way $direction"
    leftovers "a new run after a crash on the way $direction"
    [[ -z $(records) ]] || fail "a new run after a crash on the way $direction left a record of a run"
    [[ -z $(kept_runs) ]] || fail "a new run after a crash on the way $direction kept its previous copies"
done
# A first installation that crashes: the units renamed until then are in place, the others and the drop-in are
# absent as before the run, no mode is recorded; --remove after a new start returns to no K9.
run --remove
rm -f -- "$marker"
echo "$units/redimo-nexus-k9-lease-files.service" > "$K9_TEST_MV_CRASH"
refused 137 --product
: > "$K9_TEST_MV_CRASH"
for name in redimo-nexus-k9.service redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket \
            redimo-nexus-k9-lease-files.socket; do
    cmp -s "$src/$name" "$units/$name" || fail "a crashed first installation left $name incomplete"
done
for name in redimo-nexus-k9-lease-files.service redimo-nexus-k9-worker@.socket redimo-nexus-k9-worker@.service; do
    [[ ! -e $units/$name ]] || fail "a crashed first installation put $name in place after the crash"
done
[[ ! -e $dropin && ! -e $marker ]] || fail 'a crashed first installation left a drop-in or a mode'
[[ -n $(find "$units" -maxdepth 2 -name '.k9-*' -print -quit) ]] || fail 'a crashed first installation left no temporary copy'
rm -rf -- /run/redimo-nexus-k9-install.*
run --remove
for name in "${plain[@]}" redimo-nexus-k9-worker@.service redimo-nexus-k9-worker@.socket; do
    [[ ! -e $units/$name ]] || fail "--remove after a crashed first installation left $name"
done
[[ ! -e ${dropin%/*} ]] || fail '--remove after a crashed first installation left the drop-in directory'
leftovers '--remove after a crashed first installation'
[[ -z $(records) ]] || fail '--remove after a crashed first installation left the record of the run'
run --product;    expect product 'a first installation after a crash'
installed 'a first installation after a crash'

# A unit systemd-analyze verify refuses: the previous units come back and nothing is reloaded.
echo '# a later release' >> "$src/redimo-nexus-k9-worker.service"
sums
echo 1 > "$K9_TEST_VERIFY_RC"
: > "$K9_TEST_CALLS"
refused 1
cmp -s "$work/worker.keep" "$units/redimo-nexus-k9-worker@.service" || fail 'a refused unit stayed installed'
! grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail 'daemon-reload after a refused verify'
echo 0 > "$K9_TEST_VERIFY_RC"
run;              expect product 'the later release'
installed 'the later release'

# The return: --remove takes the units and the drop-in away, keeps the accounts and the mode.
: > "$K9_TEST_CALLS"
run --remove
for name in "${plain[@]}" redimo-nexus-k9-worker@.service redimo-nexus-k9-worker@.socket; do
    [[ ! -e $units/$name ]] || fail "--remove left $name"
done
[[ ! -e $dropin && ! -e ${dropin%/*} ]] || fail '--remove left the credential drop-in'
[[ $(< "$marker") = product ]] && getent passwd nexus-k9 > /dev/null || fail '--remove changed the mode or the accounts'
grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail '--remove did not reload'
run;              expect product 'an installation after the return'
installed 'an installation after the return'

# --units, the upgrade step before nexus_upgrade.py apply (the role nexus_k9 exists only after unit 0066): the units
# as released, verified, then reloaded; no mode file, no drop-in, no adapters, no MariaDB call, nothing enabled.
run --remove
rm -rf -- "$marker" "${marker%/*}/k9-adapters"
: > "$K9_TEST_CALLS"
run --units
installed '--units'
[[ ! -e $marker ]] || fail '--units wrote the mode file'
[[ ! -e $dropin && ! -e ${dropin%/*} ]] || fail '--units installed the credential drop-in'
[[ ! -e ${marker%/*}/k9-adapters ]] || fail '--units installed the adapters'
! grep -q '^mariadb' "$K9_TEST_CALLS" || fail '--units called mariadb'
! grep -qE '^systemctl (enable|start|restart|reload-or-restart)' "$K9_TEST_CALLS" || fail '--units enabled or started a unit'
grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail '--units did not reload'
[[ $(grep -n -m1 '^systemd-analyze verify' "$K9_TEST_CALLS" | cut -d: -f1) -lt $(grep -n -m1 '^systemctl daemon-reload' "$K9_TEST_CALLS" | cut -d: -f1) ]] \
    || fail '--units reloaded before systemd-analyze verify'
cp -p -- "$units/redimo-nexus-k9-worker@.service" "$work/units.keep"
cp -p -- "$src/redimo-nexus-k9-worker.service" "$work/release.keep"
echo '# a release verify refuses' >> "$src/redimo-nexus-k9-worker.service"
sums
echo 1 > "$K9_TEST_VERIFY_RC"
: > "$K9_TEST_CALLS"
refused 1 --units
cmp -s "$work/units.keep" "$units/redimo-nexus-k9-worker@.service" || fail '--units left a refused unit installed'
! grep -q '^systemctl daemon-reload' "$K9_TEST_CALLS" || fail '--units reloaded after a refused verify'
echo 0 > "$K9_TEST_VERIFY_RC"
cp -p -- "$work/release.keep" "$src/redimo-nexus-k9-worker.service"
sums
installed 'a refused --units'
# After apply: a run without --units completes the installation (mode, drop-in, adapters, MariaDB login, enable).
: > "$K9_TEST_CALLS"
run --product;    expect product 'the run after apply'
installed 'the run after apply'
[[ -d ${marker%/*}/k9-adapters ]] || fail 'the run after apply did not create the adapter directory'
grep -q '^mariadb ' "$K9_TEST_CALLS" || fail 'the run after apply did not create the MariaDB login'
grep -q '^systemctl enable redimo-nexus-k9-lease-files.socket redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket' \
    "$K9_TEST_CALLS" || fail 'the run after apply enabled nothing'
# enable --now does not report a failed socket (systemd 255): each socket is started and checked (finding N1).
grep -q '^systemctl start redimo-nexus-k9-lease-files.socket redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket' \
    "$K9_TEST_CALLS" || fail 'the run after apply started no socket'
for socket_unit in redimo-nexus-k9-lease-files.socket redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket; do
    grep -qx "systemctl is-active --quiet $socket_unit" "$K9_TEST_CALLS" || fail "the run after apply did not check $socket_unit"
done
! grep -q '^systemctl enable --now' "$K9_TEST_CALLS" || fail 'the run after apply still relies on enable --now'
# The next upgrade: --units keeps the mode and the drop-in of a complete installation.
: > "$K9_TEST_CALLS"
run --units;      expect product '--units on a complete installation'
! grep -qE '^(mariadb|systemctl (enable|start|restart))' "$K9_TEST_CALLS" || fail '--units on a complete installation enabled, started or called mariadb'
# The Kimi binding (step of Kimi 5cc260eb): the Kimi worker reads the installation UUID of Kimi from
# /etc/redimo-nexus/k9-kimi-device-id, a copy of /opt/redimo-nexus-kimi/device_id as root:nxv-kimi 0440, and never
# joins nexus-owners. A release without the Kimi adapter (Release 5) binds nothing. With the adapter, Kimi that is not
# installed gets no binding and the run says so; a source or a binding that is not as install-kimi.sh and the
# installer leave them stops the run before any change; the binding is published once the installation stands, where
# it is absent, and never replaced; --remove keeps it and --units makes none.
kimi=/opt/redimo-nexus-kimi
binding=/etc/redimo-nexus/k9-kimi-device-id
uuid=0123abcd-4567-89ef-0123-456789abcdef
other=fedcba98-7654-3210-fedc-ba9876543210
getent group nxv-kimi > /dev/null || fail 'the release has no Kimi worker account'
getent group nexus-owners > /dev/null || groupadd --system nexus-owners
install -d -o root -g root -m 0755 "$kimi"
printf '#!/bin/sh\nexit 0\n' > "$kimi/kimi"
chmod 0755 "$kimi/kimi"
printf '%s' "$uuid" > "$kimi/device_id"
chown root:nexus-owners "$kimi/device_id"
chmod 0640 "$kimi/device_id"
bound() {
    [[ -f $binding && ! -L $binding && $(stat -c '%u:%G:%a:%s:%h' -- "$binding") = 0:nxv-kimi:440:36:1 ]] \
        && cmp -s "$kimi/device_id" "$binding" || fail "$1: the binding is not one root:nxv-kimi 0440 copy of the installation UUID"
    [[ $(stat -c '%u:%G:%a:%s' -- "$kimi/device_id") = 0:nexus-owners:640:36 ]] || fail "$1: the source of the binding changed"
    [[ $(id -Gn nxv-kimi) = nxv-kimi ]] || fail "$1: the Kimi worker is in another group than nxv-kimi"
    leftovers "$1"
    [[ -z $(records) ]] || fail "$1: a run left the record of its run"
}
unbound() { [[ ! -e $binding && ! -L $binding ]] || fail "$1: the Kimi worker was bound"; leftovers "$1"; }
# A refusal before any change: exit 1, the named reason, no service tool reached.
before_change() {
    local out
    : > "$K9_TEST_CALLS"
    out=$(said) && fail "$1: the run went on"
    grep -qxF "$2" <<< "$out" || fail "$1: the reason was not named"
    [[ ! -s $K9_TEST_CALLS ]] || fail "$1: the refused run reached a service tool"
}
not_bound_source="K9: Kimi worker not bound: $kimi/device_id must be a regular root:nexus-owners file with mode 0640 holding exactly one installation UUID (36 bytes, as install-kimi.sh writes it). Fix it, then run install-k9.sh again; nothing was changed."
not_bound_kimi="K9: Kimi worker not bound: $kimi must be a directory of root with mode 0755 and $kimi/kimi a regular file, neither a link. Reinstall Kimi with install-kimi.sh, then run install-k9.sh again; nothing was changed."
not_equal="K9: $binding must equal $kimi/device_id and be a regular root:nxv-kimi file with mode 0440; it stays as it is and nothing was changed. Remove it only if it is not the binding of this installation, then run install-k9.sh again."

# Release 5: no Kimi adapter, so nothing is bound and nothing is said about Kimi, also beside an installed Kimi.
out=$(said) || fail 'a release without the Kimi adapter failed beside an installed Kimi'
unbound 'a release without the Kimi adapter'
! grep -q Kimi <<< "$out" || fail 'a release without the Kimi adapter spoke about Kimi'
# A release with the Kimi adapter, without Kimi: no binding, and the run says when one comes.
printf '#!/usr/bin/python3 -I\nprint("{}")\n' > "$src/k9-adapter-kimi_vault_api.py"
sums
mv -- "$kimi" "$work/kimi.keep"
out=$(said) || fail 'a run without Kimi failed'
unbound 'a run without Kimi'
grep -qxF "K9: Kimi is not installed ($kimi/kimi), so the Kimi worker gets no binding; run install-k9.sh again after install-kimi.sh." <<< "$out" \
    || fail 'a run without Kimi did not say that it binds nothing'
[[ -f /etc/redimo-nexus/k9-adapters/kimi_vault_api ]] || fail 'the Kimi adapter was not installed'
mv -- "$work/kimi.keep" "$kimi"
# A run that fails before the installation stands (the manager does not hold the credential) binds nothing.
echo wrong > "$K9_TEST_BUSCTL"
refused 1
: > "$K9_TEST_BUSCTL"
unbound 'a run that failed before the installation stood'
# The first binding, then a repeated run that keeps it as it is.
out=$(said) || fail 'the first Kimi binding failed'
bound 'the first Kimi binding'
grep -qxF "K9: the Kimi worker is bound to the installation UUID of Kimi ($binding)." <<< "$out" \
    || fail 'the run did not say that it bound the Kimi worker'
inode=$(stat -c %i -- "$binding")
run
bound 'a repeated run'
[[ $(stat -c %i -- "$binding") = "$inode" ]] || fail 'a repeated run replaced the binding'
cp -p -- "$binding" "$work/binding.keep"
# A binding that is not the binding of this installation stays as it is and stops the run before any change.
printf '%s' "$other" > "$binding"
before_change 'a binding that differs' "$not_equal"
[[ $(< "$binding") = "$other" ]] || fail 'a binding that differs was changed'
cp -p -- "$work/binding.keep" "$binding"
chmod 0444 "$binding"
before_change 'a binding with mode 0444' "$not_equal"
[[ $(stat -c %a -- "$binding") = 444 ]] || fail 'a binding with mode 0444 was changed'
chmod 0440 "$binding"
rm -f -- "$binding"
ln -s -- "$kimi/device_id" "$binding"
before_change 'a binding that is a link' "$not_equal"
[[ -L $binding ]] || fail 'a binding that is a link was changed'
rm -f -- "$binding"
cp -p -- "$work/binding.keep" "$binding"
# A source that is not as install-kimi.sh writes it, and a Kimi directory or binary that is not, stop the run too.
chmod 0644 "$kimi/device_id"
before_change 'a source with mode 0644' "$not_bound_source"
chmod 0640 "$kimi/device_id"
printf '%s\n' "$uuid" > "$kimi/device_id"
before_change 'a source with a newline' "$not_bound_source"
printf '%s' "${uuid%?}G" > "$kimi/device_id"
before_change 'a source that is no UUID' "$not_bound_source"
printf '%s' "$uuid" > "$kimi/device_id"
chown root:root "$kimi/device_id"
before_change 'a source of the group root' "$not_bound_source"
chown root:nexus-owners "$kimi/device_id"
mv -- "$kimi/kimi" "$kimi/kimi.real"
ln -s kimi.real "$kimi/kimi"
before_change 'a Kimi binary that is a link' "$not_bound_kimi"
rm -f -- "$kimi/kimi"
mv -- "$kimi/kimi.real" "$kimi/kimi"
chmod 0775 "$kimi"
before_change 'a Kimi directory that the group can write' "$not_bound_kimi"
chmod 0755 "$kimi"
run
bound 'the binding after the refusals'
# A source that changes after its check is not bound; the mode stays recorded and the copy goes.
rm -f -- "$binding"
echo "$kimi/device_id" > "$K9_TEST_TAMPER"
out=$(said) && fail 'a run went on with a source that changed after its check'
: > "$K9_TEST_TAMPER"
grep -qxF "K9: $kimi/device_id changed after its check; the Kimi worker was not bound. The product mode is recorded, run install-k9.sh again once the cause is fixed." <<< "$out" \
    || fail 'a source that changed after its check was not named'
unbound 'a source that changed after its check'
expect product 'a source that changed after its check'
[[ -z $(records) ]] || fail 'a source that changed after its check left the record of its run'
# A binding that appears while the run publishes its own: one equal to the source is kept, another stays as it is and
# stops the run.
cp -p -- "$work/binding.keep" "$work/race-equal"
echo "$work/race-equal" > "$K9_TEST_RACE"
out=$(said) || fail 'a run beside a binding that appeared equal failed'
: > "$K9_TEST_RACE"
bound 'a binding that appeared equal'
rm -f -- "$binding"
cp -p -- "$work/binding.keep" "$work/race-other"
printf '%s' "$other" > "$work/race-other"
echo "$work/race-other" > "$K9_TEST_RACE"
out=$(said) && fail 'a run went on beside a binding that appeared and differs'
: > "$K9_TEST_RACE"
grep -qxF "K9: $binding appeared during the installation and does not equal $kimi/device_id; it stays as it is. The product mode is recorded; compare the two files, then run install-k9.sh again." <<< "$out" \
    || fail 'a binding that appeared and differs was not named'
cmp -s "$work/race-other" "$binding" || fail 'a binding that appeared was changed'
leftovers 'a binding that appeared and differs'
[[ -z $(records) ]] || fail 'a binding that appeared left the record of its run'
rm -f -- "$binding"
# The copy a crash left goes with the record of its run; one that no run recorded stays and is named.
crashed=fedcba9876543210
: > "$runs_dir/$crashed"
printf 'K9 QA\n' > "/etc/redimo-nexus/.k9-device.$crashed.AbC123"
printf 'K9 QA\n' > /etc/redimo-nexus/.k9-device.0123456789abcdef.Zz9Zz9
out=$(said) || fail 'a run after a crash during the Kimi binding failed'
[[ ! -e /etc/redimo-nexus/.k9-device.$crashed.AbC123 ]] || fail 'the copy of a recorded run stayed'
[[ -f /etc/redimo-nexus/.k9-device.0123456789abcdef.Zz9Zz9 ]] || fail 'a copy that no run recorded was deleted'
grep -qF 'K9: 1 files with a K9 prefix that no recorded run made stay in place.' <<< "$out" \
    || fail 'the copy that no run recorded was not named'
rm -f -- /etc/redimo-nexus/.k9-device.0123456789abcdef.Zz9Zz9
bound 'the binding after a crash'
# --remove keeps the binding, --units makes none, the next complete run binds again.
run --remove
bound '--remove'
rm -f -- "$binding"
run --units
unbound '--units'
run
bound 'a complete run after --units'
echo 'PASS K9 local install, external mode refused, damaged state preserved, unit verification, checked copies (content, owner, mode), local metadata kept and put back, the return after the verification, no file of another removed, signal and crash recovery, restart outcome, users, explicit removal, reruns, and the Kimi binding (none without the adapter, checked before any change, published once the installation stands, never replaced, kept by --remove).'
