#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
# Installation step (class 3) of the dictation unit (P8 R6c, 12. 12. 2026) for an existing installation such as
# VM 119. setup-ubuntu.sh does the same on a new installation. Run as root BEFORE nexus_upgrade.py apply
# --system-installed --fenced: the socket listens before the new console starts to use /run/redimo-nexus-speech.sock.
# The running console of the previous release never connects to it, so installing first changes nothing until the
# switch. After a rollback the previous console starts its own worker again; the socket stays, unused.
# Usage: sh instalacia-speech-p8.sh <unpacked new release> <sha256 of its SHA256SUMS = --approve-manifest>
#        [--without-dictation]  only on a node where the recognizer was never installed (not VM 119)
# Tests: NEXUS_SYSTEM_ROOT=<dir> installs below that directory and skips systemd and the checks of the running node.
set -eu
rel=${1:?unpacked release directory}
manifest=${2:?sha256 of the approved SHA256SUMS}
root=${NEXUS_SYSTEM_ROOT:-}
without=${3:-}
[ -z "$without" ] || [ "$without" = --without-dictation ] || { echo "STOP: unknown option $without"; exit 1; }
stop() { echo "STOP: $*"; exit 1; }
cd "$rel"
# Bound to the approved release: its manifest first, then every installed file against that manifest.
printf "%s" "$manifest" | grep -qxE "[0-9a-f]{64}" || stop "the second argument is not a SHA-256"
[ "$(sha256sum SHA256SUMS | cut -d" " -f1)" = "$manifest" ] || stop "SHA256SUMS is not the approved manifest"
for f in redimo-nexus-speech.socket redimo-nexus-speech.slice redimo-nexus-speech-worker.service nexus-speech-worker \
         speech_worker.py; do
    grep -qxF "$(sha256sum "$f" | cut -d" " -f1)  $f" SHA256SUMS || stop "$f does not match SHA256SUMS"
done
dictation=1
if [ -z "$root" ]; then
    # The worker runs as a dynamic user: the recognizer must be readable by others (r-x on every directory).
    model=/opt/redimo-nexus-speech
    [ -e "$model" ] || [ -L "$model" ] || model=/opt/redimo-nexus/providers/speech-sk
    if [ ! -e "$model" ] && [ ! -L "$model" ]; then
        # A missing recognizer stops unless the operator said this node has none.
        [ "$without" = --without-dictation ] || stop "no recognizer at /opt/redimo-nexus-speech or $model"
        dictation=0
    else
        [ -d "$model" ] || stop "$model is not a directory (dangling link?)"
        namei -l "$model/venv/bin/python" "$model/model/model.bin" || stop "cannot resolve the recognizer paths"
        # R7 P8 rounds 1-2: as nobody without any group (the dynamic user is "others" too): the venv's Python runs,
        # imports the recognizer and reads every model file.
        setpriv --reuid=nobody --regid=nogroup --clear-groups -- env -i "$model/venv/bin/python" -I -c \
            "import faster_whisper,os,sys; [open(os.path.join(sys.argv[1],f),'rb').read(1) for f in os.listdir(sys.argv[1])]" \
            "$model/model" || stop "recognizer not usable for an account without groups"
        # Directories r-x, files readable, executable files executable for everyone, through links.
        closed=$(find -L "$model" \( \( -type d ! -perm -0005 \) -o \( ! -type d ! -perm -0004 \) -o \
            \( -type f -perm -0100 ! -perm -0001 \) \) -print 2>&1 | head -5)
        [ -z "$closed" ] || stop "not readable for the dynamic user: $closed"
        # Every directory above the recognizer and above every link target searchable by everyone.
        for p in "$model" $(find "$model" -type l -exec readlink -f -- {} \;); do
            d=$p
            while [ "$d" != / ]; do
                d=$(dirname -- "$d")
                [ $(( 0$(stat -Lc %a -- "$d") & 1 )) = 1 ] || stop "$d is not searchable for other users"
            done
        done
    fi
fi
# R7 P8 round 2: the three units are verified as a staged copy under their installed names; only then are they
# written to the system directory, so a refused unit never lands where a reload or reboot would load it.
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
install -m 0644 redimo-nexus-speech.slice "$stage/redimo-nexus-speech.slice"
install -m 0644 redimo-nexus-speech-worker.service "$stage/redimo-nexus-speech@.service"
install -m 0644 redimo-nexus-speech.socket "$stage/redimo-nexus-speech.socket"
if [ -z "$root" ]; then
    problems=$(cd "$stage" && systemd-analyze verify redimo-nexus-speech.socket redimo-nexus-speech.slice \
        redimo-nexus-speech@.service 2>&1) || stop "systemd-analyze verify: $problems"
    [ -z "$problems" ] || stop "systemd-analyze verify: $problems"
fi
unit=$root/etc/systemd/system
install -d -m 0755 "$unit"
for f in redimo-nexus-speech.slice redimo-nexus-speech@.service redimo-nexus-speech.socket; do
    install -m 0644 "$stage/$f" "$unit/$f"
done
if [ -n "$root" ]; then echo "installed below $root"; exit 0; fi
systemctl daemon-reload
# As setup-ubuntu.sh on a new installation, the socket is enabled also without the recognizer: a later
# install-dictation.sh (also from the chat) then needs no further root step. Without a model nothing connects to it.
systemctl enable --now redimo-nexus-speech.socket
systemctl is-active redimo-nexus-speech.socket
[ "$(stat -c "%F %U %a" /run/redimo-nexus-speech.sock)" = "socket nexus-console 600" ] ||
    stop "/run/redimo-nexus-speech.sock is not nexus-console 600"
[ "$dictation" = 1 ] || echo "dictation is not installed here: units installed, socket ready for a later install-dictation.sh"
echo "speech unit installed; next: nexus_upgrade.py apply --system-installed --fenced"
# The worker of the exact unit runs the launcher of /opt/redimo-nexus/current, which is the previous release until
# apply: its check through the unit is tools/vm119/overenie-speech-p8-po-apply.sh right after apply.
[ "$dictation" = 0 ] || echo "after apply: sh overenie-speech-p8-po-apply.sh"
