# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
# Sourced only inside the private manager-bootstrap test namespace.
[[ $2 = dictation && $D = /tmp/* && $(stat -Lc %i /proc/self/ns/mnt) != $(stat -Lc %i /proc/1/ns/mnt) ]]
: "${SPEECH_FIXTURE:?provide the offline wheel/model fixture with synthetic-sk.wav}"
[[ $(sha256sum "$SPEECH_FIXTURE/synthetic-sk.wav" | cut -d' ' -f1) = 4a2de6a9e1539d33388a9ccda36db1cbbe68330e1a87649501d9c47ed562a478 ]]
(
cleanup_dictation() {
    if mountpoint -q /opt/redimo-nexus/providers; then umount /opt/redimo-nexus/providers; fi
    if mountpoint -q /opt; then umount /opt; fi
}
trap cleanup_dictation EXIT
install -d -m 755 "$D/opt"
mount --bind "$D/opt" /opt
mount -t tmpfs -o mode=0755 tmpfs /var/cache
mount -t tmpfs -o mode=0755 tmpfs /run
install -d -m 755 /var/cache/redimo-nexus/dictation/{wheels,model} /run/redimo-nexus-prepare
# Fixtures from another owner are read as content, never executed by the test.
cp --reflink=auto "$SPEECH_FIXTURE"/wheels/*.whl /var/cache/redimo-nexus/dictation/wheels/
cp --reflink=auto "$SPEECH_FIXTURE"/opt/redimo-nexus-speech/model/* /var/cache/redimo-nexus/dictation/model/
cp "$SPEECH_FIXTURE/synthetic-sk.wav" "$D/example.wav"
chmod 644 "$D/example.wav"
! getent passwd nexus-console >/dev/null
echo 'nexus-console:x:65534:65534:fixture:/nonexistent:/usr/sbin/nologin' >> "$D/passwd"
test "$(id -u nexus-console)" = "$(id -u nobody)"
hash=$(sha256sum foundation/SHA256SUMS | cut -d' ' -f1)
release=/opt/redimo-nexus/releases/$hash
install -d -m 755 "$release" /opt/redimo-nexus/providers
while read -r _ name; do install -m 644 "foundation/$name" "$release/$name"; done < foundation/SHA256SUMS
install -m 644 foundation/SHA256SUMS "$release/SHA256SUMS"
ln -s "$release" /opt/redimo-nexus/current
mount --bind /opt/redimo-nexus/providers /opt/redimo-nexus/providers
mount -o remount,bind,ro /opt
PYTHONPATH="$B/lib/python3/dist-packages" python3 -B tools/test_dictation_prepare.py "$D/db.sock" "$D/example.wav"
)
