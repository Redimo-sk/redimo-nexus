#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
# Check of the dictation unit (P8 R6c, R7 rounds 1-2) right after nexus_upgrade.py apply on a node with the recognizer,
# such as VM 119. Run as root; changes nothing. The new console loads the model at its start through the exact system
# unit (cold start and one recognition of silence before ready) and keeps that single connection open.
# Proves: exactly one worker instance in any loaded state and exactly one process in the whole speech slice, that
# process is the instance's main process and lives in that slice; it runs under a dynamic user without groups,
# capabilities or new privileges, under seccomp; no recognizer is left as a child of the console; no out-of-memory
# event in the slice; the instance stays up. The two recognitions through the chat (POST /transcribe with the owner
# session) follow as the next step.
set -eu
stop() { echo "STOP: $*"; exit 1; }
# The cgroup paths come from systemd: a dash in a slice name nests it (redimo-nexus-speech.slice lives in
# redimo.slice/redimo-nexus.slice), so a fixed /sys/fs/cgroup/redimo-nexus-speech.slice does not exist.
slice=
procs() { find "$slice" -name cgroup.procs -exec cat {} + 2>/dev/null | sort -u; }
end=$(( $(date +%s) + 180 ))
while :; do
    running=$(systemctl list-units --plain --no-legend --state=running 'redimo-nexus-speech@*.service' | awk '{print $1}')
    [ -n "$running" ] && break
    [ "$(date +%s)" -lt "$end" ] || stop "no running worker instance 180 s after apply"
    sleep 2
done
slice_cg=$(systemctl show -p ControlGroup --value redimo-nexus-speech.slice)
[ -n "$slice_cg" ] && [ -d "/sys/fs/cgroup$slice_cg" ] || stop "the speech slice has no control group: $slice_cg"
slice=/sys/fs/cgroup$slice_cg
# Every loaded instance, whatever its state (activating, deactivating, failed ...), counts.
loaded=$(systemctl list-units --all --plain --no-legend 'redimo-nexus-speech@*.service' | awk '$3!="inactive"{print $1}')
[ "$(printf "%s\n" "$loaded" | wc -l)" = 1 ] && [ "$loaded" = "$running" ] || stop "worker instances: $loaded"
pid=$(systemctl show -p MainPID --value "$running")
[ "$(procs)" = "$pid" ] || stop "processes in the speech slice: $(procs | tr '\n' ' ') (main $pid)"
grep -q "^0::$slice_cg/" "/proc/$pid/cgroup" || stop "worker $pid is not in the speech slice"
status=/proc/$pid/status
uid=$(awk '/^Uid:/{print $2}' "$status")
[ "$uid" -ge 61184 ] && [ "$uid" -le 65519 ] || stop "worker uid $uid is not a dynamic user"
# systemd lists the primary group of a DynamicUser service as its only group (setgroups with that GID); any
# other group is a supplementary group.
gid=$(awk '/^Gid:/{print $2}' "$status")
groups=$(awk '/^Groups:/{$1="";print}' "$status" | tr -s ' ' '\n' | sed '/^$/d' | sort -u | tr '\n' ' ')
[ -z "$groups" ] || [ "$groups" = "$gid " ] || stop "worker has supplementary groups: $groups(gid $gid)"
[ "$(awk '/^CapBnd:/{print $2}' "$status")" = 0000000000000000 ] || stop "worker capability bounding set not empty"
[ "$(awk '/^NoNewPrivs:/{print $2}' "$status")" = 1 ] || stop "worker without NoNewPrivs"
[ "$(awk '/^Seccomp:/{print $2}' "$status")" = 2 ] || stop "worker without seccomp filter"
console_cg=$(systemctl show -p ControlGroup --value redimo-nexus.service)
[ -n "$console_cg" ] && [ -d "/sys/fs/cgroup$console_cg" ] || stop "the console has no control group: $console_cg"
console=/sys/fs/cgroup$console_cg
for p in $(find "$console" -name cgroup.procs -exec cat {} + 2>/dev/null); do
    ! grep -q speech_worker "/proc/$p/cmdline" 2>/dev/null || stop "a recognizer still runs as a child of the console (pid $p)"
done
events=$slice/memory.events
grep -qx "oom 0" "$events" && grep -qx "oom_kill 0" "$events" || stop "out-of-memory event in the slice: $(cat "$events")"
sleep 60
[ "$(systemctl show -p MainPID --value "$running")" = "$pid" ] && [ "$(procs)" = "$pid" ] ||
    stop "the worker did not stay up alone (the console did not get ready)"
echo "OK unit=$running uid=$uid groups=none capbnd=0 nnp=1 seccomp=2 slice_processes=1 console_children=none"
echo "slice: $(tr '\n' ' ' < "$events") peak_mib=$(( $(cat "$slice/memory.peak" 2>/dev/null || echo 0) / 1048576 ))"
