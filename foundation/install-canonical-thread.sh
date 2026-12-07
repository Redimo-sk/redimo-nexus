#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Creates, once, the project "REDIMO Nexus", its standalone system thread and the permanent
# binding between them (unit 0061), and makes that thread the owner's coordination thread.
# A repeated run changes nothing, so a later rename by the owner stays. A coordination thread
# that already exists and is not this one stops the step before the first write: nothing is
# deleted and nothing is bound again.
set -eu
umask 077
[ "$#" = 2 ] || [ "$#" = 3 ] || { echo "Usage: install-canonical-thread.sh SOCKET STATE_DIR [LEAD_PROVIDER]" >&2; exit 2; }
socket=$1; state=$2; lead=${3:-claude}
[ -S "$socket" ] || { echo "Missing local database socket" >&2; exit 2; }
[ -d "$state" ] && [ ! -L "$state" ] || { echo "Missing state directory" >&2; exit 2; }
printf '%s' "$lead" | grep -Eqx '[a-z][a-z0-9_-]{0,39}' || { echo "Invalid lead provider" >&2; exit 2; }
db() { mariadb --no-defaults --default-character-set=utf8mb4 --protocol=socket --socket="$socket" --batch --skip-column-names nexus "$@"; }
owner=$(db -e "SELECT id FROM person WHERE person_key='foundation-owner' AND is_active=1")
[ -n "$owner" ] || { echo "The installation has no active owner." >&2; exit 1; }
bound=$(db -e "SELECT thread_id FROM owner_canonical_project_thread WHERE owner_id=$owner")
coordination=$(db -e "SELECT thread_id FROM owner_coordination_thread WHERE owner_id=$owner")
if [ -n "$bound" ]; then
    # Bound already. Only a run interrupted before its last statement still lacks the coordination row.
    if [ -z "$coordination" ]; then
        db -e "INSERT INTO owner_coordination_thread(owner_id,thread_id) VALUES($owner,$bound)"
    elif [ "$coordination" != "$bound" ]; then
        echo "Koordinačné vlákno vlastníka nie je systémové vlákno projektu. Inštalátor nič nemení." >&2; exit 1
    fi
    exit 0
fi
[ -z "$coordination" ] || { echo "Vlastník už má koordinačné vlákno. Inštalátor ho nemení ani nemaže a systémové vlákno projektu nezakladá." >&2; exit 1; }
# Both requests are saved before their first use, so an interrupted run continues with the same rows.
request() {
    if [ ! -s "$state/$1" ]; then cat /proc/sys/kernel/random/uuid >"$state/$1"; fi
    value=$(cat "$state/$1")
    printf '%s' "$value" | grep -Eqx '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}' || { echo "Invalid saved request: $state/$1" >&2; return 1; }
    printf '%s' "$value"
}
project_request=$(request first-project)
thread_request=$(request system-thread)
project=$(db -e "SELECT id FROM project WHERE project_key='owner-$project_request' AND owner_person_id=$owner")
if [ -z "$project" ]; then
    db -e "CALL owner_create_project('$project_request','REDIMO Nexus')"
    project=$(db -e "SELECT id FROM project WHERE project_key='owner-$project_request' AND owner_person_id=$owner")
fi
db -e "INSERT INTO owner_thread(thread_key,owner_id,title,detail)
 SELECT 'sys-$thread_request',$owner,'Koordinácia','Systémové vlákno projektu REDIMO Nexus.' FROM DUAL
 WHERE NOT EXISTS (SELECT 1 FROM owner_thread WHERE thread_key='sys-$thread_request')"
thread=$(db -e "SELECT id FROM owner_thread WHERE thread_key='sys-$thread_request' AND owner_id=$owner AND project_id IS NULL")
[ -n "$project" ] && [ -n "$thread" ] || { echo "The project or its system thread could not be created." >&2; exit 1; }
db -e "CALL owner_canonical_project_thread_bind($thread,$project,'$lead')"
db -e "INSERT INTO owner_coordination_thread(owner_id,thread_id) VALUES($owner,$thread)"
