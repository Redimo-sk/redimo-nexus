# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Installation choices and separately measured local connections."""
import json
import subprocess
import uuid

from l0_catalog import API_APPS, SUBSCRIPTION_APPS, catalogue
import kimi_native
import meta_sessions
import codex_adapter


class SetupSchemaUnavailable(Exception):
    pass


class SetupConflict(Exception):
    pass


def provider_states(slots, dispatch=None):
    states = {}
    for slot in slots:
        name = slot["provider_key"]
        state = "unavailable"
        if slot["app_installed"]:
            state = "disconnected"
            try:
                if name == "codex":
                    login = codex_adapter.login_state()
                    if login == "ready" and dispatch is not None and not dispatch.confirmed_connection(
                            name, "subscription", "chatgpt_device"):
                        login = "unknown"
                    if login == "ready":
                        state = "ready"
                    elif login in ("pending", "failed", "unknown"):
                        state = "unknown"
                elif name == "kimi":
                    methods = [m["id"] for m in slot["access"]["methods"] if m["nexus_mode"] in slot["modes"]]
                    if any(kimi_native.ready(method) for method in methods):
                        state = "ready"
                    elif "kimi_device" in methods and kimi_native.status("kimi_device")["login_state"] == "pending":
                        state = "unknown"
                elif name in API_APPS and "api" in slot["modes"] and API_APPS[name].ready():
                    state = "ready"
                elif name == "meta":
                    account = meta_sessions.sessions.wizard(meta_sessions.DIRECT)
                    device = meta_sessions.sessions.wizard(meta_sessions.DEVICE)
                    if account and account.ready():
                        state = "ready"
                    elif device:
                        login = device.status()["login_state"]
                        state = "ready" if login == "ready" else ("unknown" if login in ("pending","unverified") else "disconnected")
                elif name in SUBSCRIPTION_APPS:
                    login = SUBSCRIPTION_APPS[name].status()["login_state"]
                    state = "ready" if login == "ready" else ("unknown" if login in ("pending","unverified","unknown") else "disconnected")
            except (OSError, RuntimeError, subprocess.SubprocessError):
                state = "unknown"
        states[name] = state
    return states


class OwnerSetup:
    def __init__(self, store, dispatch=None):
        self.store = store
        self.dispatch = dispatch

    def snapshot(self):
        with self.store.cursor() as cur:
            cur.execute("SELECT revision,managers_target,manager_providers,nodes_target,path,verified_nodes,draft_target,draft_providers FROM owner_console_setup")
            settings = cur.fetchone()
            slots = catalogue(cur)
        settings['revision'] = int(settings['revision'])
        roster = settings['manager_providers']
        settings['manager_providers'] = json.loads(roster) if roster is not None else None
        target = settings.pop('draft_target')
        members = settings.pop('draft_providers')
        settings['manager_draft'] = {'target': int(target), 'providers': json.loads(members) if members else []} if target else None
        states = provider_states(slots,self.dispatch)
        settings.update(provider_states=states,ready_providers=[key for key,state in states.items() if state=='ready'])
        return settings

    def change(self, data):
        if not isinstance(data,dict) or set(data)-{'request_id','expected_revision','step','value','manager_providers','provider'}:
            raise ValueError('invalid_setup_request')
        rid = str(uuid.UUID(data['request_id']))
        expected, step, value = data['expected_revision'], data['step'], data['value']
        if type(expected) is not int or not 0 <= expected < 2**53-1:
            raise ValueError('invalid_setup_revision')
        if step in ('nodes','managers','manager_count','manager_slot'):
            if type(value) is not int or not 1 <= value <= 3:
                raise ValueError('invalid_setup_target')
        elif step!='path' or value not in ('new','migration'):
            raise ValueError('invalid_setup_path')
        roster = data.get('manager_providers')
        if 'manager_providers' in data:
            if (step!='managers' or not isinstance(roster,list) or len(roster)!=value
                    or any(not isinstance(key,str) or not 1<=len(key)<=40 for key in roster)
                    or len(set(roster))!=value):
                raise ValueError('invalid_manager_providers')
        if step == 'manager_slot':
            provider = data.get('provider')
            if not isinstance(provider,str) or not 1 <= len(provider) <= 40:
                raise ValueError('invalid_manager_providers')
            roster = [provider]
        elif 'provider' in data:
            raise ValueError('invalid_setup_request')
        with self.store.cursor() as cur:
            cur.execute("CALL owner_change_setup_roster(%s,%s,%s,%s,%s)",
                        (rid,expected,step,str(value),json.dumps(roster) if roster else None))
            saved = cur.fetchone()['saved_revision']
            if step in ('manager_slot','managers') and roster:
                import agent_readiness
                agent_readiness.bind_selected_managers(cur)
        result = self.snapshot()
        result['saved_revision'] = saved
        return result
