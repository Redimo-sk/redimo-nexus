#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
# Check of the dictation unit (P8 R6c, R7 round 1) right after nexus_upgrade.py apply on a node with the recognizer,
# such as VM 119. Run as root; changes nothing. The new console loads the model at its start through the exact system
# unit (cold start and one recognition of silence before ready) and keeps that single connection open.
# Proves: one worker instance runs under a dynamic user without groups, capabilities or new privileges, under seccomp;
# no recognizer is left as a child of the console; no out-of-memory event in the slice; the instance stays up.
# The two recognitions through the chat (POST /transcribe with the owner session) follow as the next step.
set -eu
stop() { echo "STOP: $*"; exit 1; }
end=$(( $(date +%s) + 180 ))
while :; do
    units=$(systemctl list-units --plain --no-legend --state=running 'redimo-nexus-speech@*.service' | awk '{print $1}')
    [ -n "$units" ] && break
    [ "$(date +%s)" -lt "$end" ] || stop "no running worker instance 180 s after apply"
    sleep 2
done
[ "$(printf "%s\n" "$units" | wc -l)" = 1 ] || stop "more than one worker instance: $units"
pid=$(systemctl show -p MainPID --value "$units")
status=/proc/$pid/status
uid=$(awk '/^Uid:/{print $2}' "$status")
[ "$uid" -ge 61184 ] && [ "$uid" -le 65519 ] || stop "worker uid $uid is not a dynamic user"
[ -z "$(awk '/^Groups:/{$1="";print}' "$status" | tr -d ' ')" ] || stop "worker has supplementary groups"
[ "$(awk '/^CapBnd:/{print $2}' "$status")" = 0000000000000000 ] || stop "worker capability bounding set not empty"
[ "$(awk '/^NoNewPrivs:/{print $2}' "$status")" = 1 ] || stop "worker without NoNewPrivs"
[ "$(awk '/^Seccomp:/{print $2}' "$status")" = 2 ] || stop "worker without seccomp filter"
console=/sys/fs/cgroup/system.slice/redimo-nexus.service/cgroup.procs
for p in $(cat "$console"); do
    ! grep -q speech_worker "/proc/$p/cmdline" 2>/dev/null || stop "a recognizer still runs as a child of the console (pid $p)"
done
events=/sys/fs/cgroup/redimo-nexus-speech.slice/memory.events
grep -qx "oom 0" "$events" && grep -qx "oom_kill 0" "$events" || stop "out-of-memory event in the slice: $(cat "$events")"
first=$pid
sleep 60
[ "$(systemctl show -p MainPID --value "$units")" = "$first" ] || stop "the worker did not stay up (the console did not get ready)"
echo "OK unit=$units uid=$uid groups=none capbnd=0 nnp=1 seccomp=2 console_children=none"
echo "slice: $(tr '\n' ' ' < "$events") peak_mib=$(( $(cat /sys/fs/cgroup/redimo-nexus-speech.slice/memory.peak 2>/dev/null || echo 0) / 1048576 ))"
