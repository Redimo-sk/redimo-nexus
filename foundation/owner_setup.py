# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Installation choices and separately measured local connections."""
import subprocess
import uuid

import api_adapter
import claude_adapter
import codex_adapter


class SetupSchemaUnavailable(Exception):
    pass


class SetupConflict(Exception):
    pass


def provider_states():
    states = {}
    checks = {
        'codex': (lambda: api_adapter.ready('openai'), lambda: codex_adapter.login_state()),
        'claude': (claude_adapter.ready,),
        'grok': (lambda: api_adapter.ready('grok'),),
        'qwen': (lambda: api_adapter.ready('qwen'),),
    }
    for name, routes in checks.items():
        state = 'disconnected'
        for check in routes:
            try:
                result = check()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                result = 'unknown'
            if result is True or result == 'ready':
                state = 'ready'
                break
            if result in ('pending','failed','unknown'):
                state = 'unknown'
        states[name] = state
    return states


class OwnerSetup:
    def __init__(self, store):
        self.store = store

    def snapshot(self):
        with self.store.cursor() as cur:
            cur.execute("SELECT revision,managers_target,nodes_target,path,verified_nodes FROM owner_console_setup")
            settings = cur.fetchone()
        settings['revision'] = int(settings['revision'])
        states = provider_states()
        settings.update(provider_states=states,ready_providers=[key for key,state in states.items() if state=='ready'])
        return settings

    def change(self, data):
        if not isinstance(data,dict) or set(data)!={'request_id','expected_revision','step','value'}:
            raise ValueError('invalid_setup_request')
        rid = str(uuid.UUID(data['request_id']))
        expected, step, value = data['expected_revision'], data['step'], data['value']
        if type(expected) is not int or not 0 <= expected < 2**53-1:
            raise ValueError('invalid_setup_revision')
        if step in ('nodes','managers'):
            if type(value) is not int or not 1 <= value <= 3:
                raise ValueError('invalid_setup_target')
        elif step!='path' or value not in ('new','migration'):
            raise ValueError('invalid_setup_path')
        with self.store.cursor() as cur:
            cur.execute("CALL owner_change_setup(%s,%s,%s,%s)",(rid,expected,step,str(value)))
            saved = cur.fetchone()['saved_revision']
        result = self.snapshot()
        result['saved_revision'] = saved
        return result
