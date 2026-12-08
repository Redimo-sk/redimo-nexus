#!/usr/bin/python3 -IB
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 adapter for one QwenCloud Standard API account in Singapore. No persistent state."""
import http.client
import json
import os
from pathlib import Path
import re
import stat
import sys

HOST = 'ap-southeast-1.maas.qwencloudapi.com'
ROUTE = '/compatible-mode/v1/chat/completions'
WORK = Path('/run/redimo-nexus-k9/work-qwen')
PROBE = 'Reply with the single word OK.'
LIMIT = 262144


class Refused(Exception):
    pass


def request(action, model):
    path = Path(os.environ.get('NEXUS_K9_REQUEST_FILE', ''))
    if path.parent != WORK or not path.name.startswith('request-'):
        raise Refused('provider_failed')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 7_201_000):
            raise Refused('provider_failed')
        data = json.loads(f.read(7_201_001))
    if (not isinstance(data, dict) or set(data) != {'model', 'prompt', 'connection_id'}
            or data['model'] != model or not isinstance(data['prompt'], str)
            or not 1 <= len(data['prompt']) <= 600000):
        raise Refused('provider_failed')
    if action == 'probe':
        if data['prompt'] != PROBE or data['connection_id'] != '':
            raise Refused('provider_failed')
    elif not isinstance(data['connection_id'], str) or not re.fullmatch(
            r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', data['connection_id']):
        raise Refused('provider_failed')
    return data['prompt']


def completion(action, key, model, prompt):
    # HTTPSConnection uses system CA validation and does not consult proxy settings or follow redirects.
    conn = http.client.HTTPSConnection(HOST, timeout=40 if action == 'probe' else 240)
    try:
        body = json.dumps({'model': model, 'messages': [{'role': 'user', 'content': prompt}], 'stream': False})
        conn.request('POST', ROUTE, body=body, headers={'Authorization': 'Bearer ' + key,
                                                       'Content-Type': 'application/json', 'Accept': 'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            if response.status in (401, 403):
                raise Refused('provider_rejected_key')
            if response.status == 404:
                raise Refused('model_unavailable')
            if response.status in (408, 504):
                raise Refused('provider_timeout')
            if response.status == 429 or response.status >= 500:
                raise Refused('provider_unreachable')
            raise Refused('provider_failed')
        raw = response.read(LIMIT + 1)
    finally:
        conn.close()
    if len(raw) > LIMIT:
        raise Refused('provider_invalid_output')
    try:
        result = json.loads(raw)
        choices = result['choices']
        if (not isinstance(choices, list) or len(choices) != 1 or choices[0]['finish_reason'] != 'stop'
                or result['model'] != model):
            raise Refused('provider_invalid_output')
        msg = choices[0]['message']
        reply = msg['content']
        if (msg['role'] != 'assistant' or msg.get('tool_calls') or msg.get('function_call')
                or not isinstance(reply, str) or not reply.strip() or key in reply
                or (action == 'probe' and reply.strip() != 'OK')):
            raise Refused('provider_invalid_output')
        line = json.dumps({'text': reply}, ensure_ascii=False)
        if len(line.encode('utf-8')) + 1 > LIMIT:
            raise Refused('provider_invalid_output')
        return line
    except (ValueError, KeyError, TypeError, IndexError, RecursionError):
        raise Refused('provider_invalid_output') from None


def main(args):
    try:
        if len(args) != 2 or args[0] not in ('probe', 'work'):
            raise Refused('provider_failed')
        action, model = args
        if not re.fullmatch(r'qwen[a-z0-9._-]{1,100}', model):
            raise Refused('model_unavailable')
        key = os.environ.pop('OPENAI_API_KEY', '')
        # Only the format of the key is checked; its kind is QwenCloud's to accept (K9 judges no account and no
        # kind of authorization).
        if not re.fullmatch(r'sk-[A-Za-z0-9_-]{12,500}', key):
            raise Refused('provider_rejected_key')
        try:
            prompt = request(action, model)
        except (OSError, ValueError, RecursionError):
            raise Refused('provider_failed') from None
        if key in prompt:
            raise Refused('provider_failed')
        print(completion(action, key, model, prompt))
        return 0
    except Refused as exc:
        error = str(exc)
    except TimeoutError:
        error = 'provider_timeout'
    except (ConnectionError, http.client.HTTPException):
        error = 'provider_unreachable'
    except OSError:
        error = 'provider_unreachable'
    except (ValueError, TypeError, RecursionError):
        error = 'provider_failed'
    print(json.dumps({'error': error}))
    return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
