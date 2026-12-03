#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -eu
[ "$(id -u)" = 0 ] && [ "$#" = 1 ] && [ -S "$1" ] || exit 2
state=/var/lib/redimo-nexus-setup
file=$state/owner
[ ! -L "$state" ] && [ "$(stat -c '%u:%a' "$state")" = 0:700 ] || exit 1
[ -f "$file" ] && [ ! -L "$file" ] && [ "$(stat -c %u "$file")" = 0 ] || exit 1
owner=$(cat "$file")
case "$owner" in ''|*[!a-zA-Z0-9._-]*|-*) exit 1;; esac
uid=$(id -u "$owner")
[ "$uid" -gt 0 ] || exit 1
key="unix:$uid:$owner"
out=$(mariadb --no-defaults --protocol=socket --socket="$1" --user=root --batch --skip-column-names nexus <<SQL
INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
SELECT 1,(SELECT instance_uuid FROM instance_identity WHERE singleton=1),p.id,'$key' FROM person p JOIN owner_thread t ON t.owner_id=p.id
WHERE t.thread_key='first' AND p.person_key='foundation-owner' AND p.kind='owner' AND p.is_active=1
ON DUPLICATE KEY UPDATE singleton=singleton;
SELECT COUNT(*) FROM risk_console_binding WHERE BINARY principal=BINARY '$key';
SQL
)
[ "$out" = 1 ] || { echo 'Risk consent owner binding does not match the installation.' >&2; exit 1; }
