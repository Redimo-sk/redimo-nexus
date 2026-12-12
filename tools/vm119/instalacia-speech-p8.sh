#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
# Installation step (class 3) of the dictation unit (P8 R6c, 12. 12. 2026) for an existing installation such as
# VM 119. setup-ubuntu.sh does the same on a new installation. Run as root BEFORE nexus_upgrade.py apply
# --system-installed --fenced: the socket listens before the new console starts to use /run/redimo-nexus-speech.sock.
# The running console of the previous release never connects to it, so installing first changes nothing until the
# switch. After a rollback the previous console starts its own worker again; the socket stays, unused.
# Usage: sh instalacia-speech-p8.sh <unpacked new release with SHA256SUMS>
# Tests: NEXUS_SYSTEM_ROOT=<dir> installs below that directory and skips systemctl and the checks of the running node.
set -eu
rel=${1:?unpacked release directory}
root=${NEXUS_SYSTEM_ROOT:-}
cd "$rel"
# Only the files of the approved release, byte for byte (nexus_upgrade.py compares them again before the switch).
for f in redimo-nexus-speech.socket redimo-nexus-speech.slice redimo-nexus-speech-worker.service nexus-speech-worker \
         speech_worker.py; do
    grep -qx "$(sha256sum "$f" | cut -d" " -f1)  $f" SHA256SUMS || { echo "STOP: $f does not match SHA256SUMS"; exit 1; }
done
unit=$root/etc/systemd/system
install -d -m 0755 "$unit"
install -m 0644 redimo-nexus-speech.slice "$unit/redimo-nexus-speech.slice"
install -m 0644 redimo-nexus-speech-worker.service "$unit/redimo-nexus-speech@.service"
install -m 0644 redimo-nexus-speech.socket "$unit/redimo-nexus-speech.socket"
if [ -n "$root" ]; then echo "installed below $root"; exit 0; fi
# The worker runs as a dynamic user: the recognizer must be readable by others (r-x on every directory).
model=/opt/redimo-nexus-speech
[ -e "$model" ] || [ -L "$model" ] || model=/opt/redimo-nexus/providers/speech-sk
if [ -e "$model" ]; then
    namei -l "$model/venv/bin/python" "$model/model/model.bin"
    runuser -u nobody -- test -r "$model/model/model.bin" || { echo "STOP: model not readable for other users"; exit 1; }
    runuser -u nobody -- env -i "$model/venv/bin/python" -I -c "import faster_whisper" ||
        { echo "STOP: recognizer runtime not usable for other users"; exit 1; }
fi
systemctl daemon-reload
systemctl enable --now redimo-nexus-speech.socket
systemctl is-active redimo-nexus-speech.socket
[ "$(stat -c "%F %U %a" /run/redimo-nexus-speech.sock)" = "socket nexus-console 600" ] ||
    { echo "STOP: /run/redimo-nexus-speech.sock is not nexus-console 600"; exit 1; }
systemd-analyze verify /etc/systemd/system/redimo-nexus-speech.socket /etc/systemd/system/redimo-nexus-speech.slice \
    /etc/systemd/system/redimo-nexus-speech@.service
echo "speech unit installed; next: nexus_upgrade.py apply --system-installed --fenced"
