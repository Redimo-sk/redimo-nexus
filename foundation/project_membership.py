# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
from uuid import UUID

from maria_owner import require_active_owner
from owner_setup import SetupConflict


def handle(onboarding, payload):
    if not isinstance(payload, dict):
        raise ValueError("invalid_project_membership")
    project = payload.get("project")
    action = payload.get("action")
    editing = action in ("add", "remove")
    fields = {"project", "action"} | ({"connection_id", "revision"} if editing else set())
    if (action not in ("list", "add", "remove") or set(payload) != fields
            or type(project) is not int or not 1 <= project < 2**63):
        raise ValueError("invalid_project_membership")
    store = onboarding.store

    def choices(cur):
        require_active_owner(cur)
        cur.execute("SELECT id FROM owner_console_organization WHERE kind='project' AND id=%s", (str(project),))
        if not cur.fetchone():
            raise SetupConflict("project_unavailable")
        cur.execute("""SELECT connection_id,provider_key,access_mode,access_method,agent_name,verified,revision,assigned,external_member
                       FROM owner_project_manager_choices WHERE project_id=%s ORDER BY agent_name,provider_key""",(project,))
        return list(cur.fetchall())

    def current(row):
        key, mode, method = row["provider_key"], row["access_mode"], row["access_method"]
        session = onboarding.dispatch.sessions.get(key)
        return bool(row["verified"] and session and session.confirmed_action
                    and (session.generation,session.mode,session.method)==(row["connection_id"],mode,method)
                    and onboarding.ready(key, mode, method))

    def visible(rows):
        return {"managers":[r for r in rows if r["assigned"] or current(r)]}

    with store.cursor() as cur:
        rows = choices(cur)
    if not editing:
        return visible(rows)
    cid = str(UUID(payload["connection_id"]))
    revision = payload["revision"]
    if type(revision) is not int or not 0 <= revision < 2**63:
        raise ValueError("invalid_project_membership")
    selected = next((r for r in rows if r["connection_id"] == cid), None)
    if not selected:
        raise SetupConflict("project_membership_changed")
    provider = selected["provider_key"]
    with store.provider_lock(provider):
        if action == "add":
            if not current(selected):
                raise SetupConflict("agent_connection_changed")
        with store.cursor() as cur:
            require_active_owner(cur)
            cur.execute("CALL owner_edit_project_manager(%s,%s,%s,%s)",(project,cid,revision,action=="add"))
    with store.cursor() as cur:
        rows = choices(cur)
    return visible(rows)
