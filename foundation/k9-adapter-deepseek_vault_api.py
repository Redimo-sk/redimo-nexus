#!/usr/bin/python3 -I
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The explicit K9 DeepSeek API method. One leased key and one TLS request per invocation."""
import http.client
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import sys
import uuid

MODEL = 'deepseek-flash'
WORK = Path('/run/redimo-nexus-k9/work-deepseek')
MAX_REPLY = 262144


class Refused(Exception):
    pass


def require(condition, error='provider_failed'):
    if not condition:
        raise Refused(error)


def request(action, model):
    path = Path(os.environ.get('NEXUS_K9_REQUEST_FILE', ''))
    require(path.parent == WORK and path.name.startswith('request-') and os.geteuid() != 0)
    directory = os.open(WORK, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(directory)
        require(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700)
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                    and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 7300000)
            data = json.load(stream)
    finally:
        os.close(directory)
    require(isinstance(data, dict) and set(data) == {'model', 'prompt', 'connection_id'} and data['model'] == model)
    require(model in ('', MODEL), 'model_unavailable')
    prompt, connection = data['prompt'], data['connection_id']
    if action in ('balance', 'alive'):
        require(model == '' and prompt == '' and isinstance(connection, str)
                and str(uuid.UUID(connection)) == connection)
        return ''
    require(isinstance(prompt, str) and 1 <= len(prompt) <= 600000)
    if action == 'probe':
        require(connection == '' and prompt == 'Reply with the single word OK.')
    else:
        require(isinstance(connection, str) and str(uuid.UUID(connection)) == connection)
    return prompt


MONEY = re.compile(r'-?(?:0|[1-9][0-9]{0,40})(?:[.][0-9]{1,20})?', re.ASCII)


def read_balance(key):
    context = ssl.create_default_context(cafile='/etc/ssl/certs/ca-certificates.crt')
    connection = http.client.HTTPSConnection('api.deepseek.com', timeout=12, context=context)
    try:
        connection.request('GET', '/user/balance', headers={'Authorization': 'Bearer ' + key,
                           'Accept': 'application/json', 'Accept-Encoding': 'identity'})
        reply = connection.getresponse()
        if reply.status in (401, 403):
            raise Refused('provider_rejected_key')
        require(reply.status == 200)
        require(reply.headers.get_content_type() == 'application/json', 'provider_invalid_output')
        raw = reply.read(MAX_REPLY + 1)
    finally:
        connection.close()
    require(len(raw) <= MAX_REPLY and key.encode() not in raw, 'provider_invalid_output')
    try:
        data = json.loads(raw)
        available, entries = data['is_available'], data['balance_infos']
        require(type(available) is bool and type(entries) is list and len(entries) <= 2,
                'provider_invalid_output')
        seen, result = set(), []
        for entry in entries:
            currency = entry['currency']
            require(currency in ('USD', 'CNY') and currency not in seen, 'provider_invalid_output')
            seen.add(currency)
            row = {'currency': currency}
            for field in ('total_balance', 'granted_balance', 'topped_up_balance'):
                if field in entry:
                    amount = entry[field]
                    require(isinstance(amount, str) and MONEY.fullmatch(amount), 'provider_invalid_output')
                    row[field] = amount
            result.append(row)
        return json.dumps({'is_available': available, 'balance_infos': result}, separators=(',', ':'))
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Refused('provider_invalid_output') from None


def check_alive(key):
    """K9 alive (decision A of 2001367): GET the documented model list. Proves the key and the service,
    spends no tokens and returns nothing of the list."""
    context = ssl.create_default_context(cafile='/etc/ssl/certs/ca-certificates.crt')
    connection = http.client.HTTPSConnection('api.deepseek.com', timeout=12, context=context)
    try:
        connection.request('GET', '/models', headers={'Authorization': 'Bearer ' + key,
                           'Accept': 'application/json', 'Accept-Encoding': 'identity'})
        reply = connection.getresponse()
        if reply.status in (401, 403):
            raise Refused('provider_rejected_key')
        require(reply.status == 200)
        require(reply.headers.get_content_type() == 'application/json', 'provider_invalid_output')
        raw = reply.read(MAX_REPLY + 1)
    finally:
        connection.close()
    require(len(raw) <= MAX_REPLY, 'provider_invalid_output')
    try:
        data = json.loads(raw)
        listed = isinstance(data, dict) and type(data['data']) is list
    except (ValueError, KeyError, TypeError, RecursionError):
        listed = False
    require(listed, 'provider_invalid_output')
    return 'OK'


def run():
    require(len(sys.argv) == 3 and sys.argv[1] in ('probe', 'work', 'balance', 'alive'))
    action, model = sys.argv[1:]
    prompt = request(action, model)
    key = os.environ.pop('DEEPSEEK_API_KEY', '')
    require(re.fullmatch(r'sk-[A-Za-z0-9_-]{12,500}', key), 'provider_rejected_key')
    if action == 'balance':
        return read_balance(key)
    if action == 'alive':
        return check_alive(key)
    require(key not in prompt)
    body = json.dumps({'model': MODEL, 'max_tokens': 64 if action == 'probe' else 2048,
                       'thinking': {'type': 'disabled'}, 'stream': False,
                       'messages': [{'role': 'user', 'content': prompt}]}).encode()
    ctx = ssl.create_default_context(cafile='/etc/ssl/certs/ca-certificates.crt')
    conn = http.client.HTTPSConnection('api.deepseek.com', timeout=45 if action == 'probe' else 240, context=ctx)
    try:
        conn.request('POST', '/anthropic/v1/messages', body, {'Content-Type': 'application/json',
                     'x-api-key': key, 'anthropic-version': '2023-06-01', 'Accept-Encoding': 'identity'})
        reply = conn.getresponse()
        if reply.status in (401, 403):
            raise Refused('provider_rejected_key')
        if reply.status == 404:
            raise Refused('model_unavailable')
        require(reply.status == 200, 'provider_failed')
        require(reply.headers.get_content_type() == 'application/json', 'provider_invalid_output')
        raw = reply.read(MAX_REPLY + 1)
    finally:
        conn.close()
    require(len(raw) <= MAX_REPLY, 'provider_invalid_output')
    try:
        msg = json.loads(raw)
        ok = (msg['type'] == 'message' and msg['role'] == 'assistant' and msg['model'] == MODEL
              and msg['stop_reason'] == 'end_turn' and isinstance(msg['content'], list)
              and len(msg['content']) == 1 and msg['content'][0]['type'] == 'text')
        answer = msg['content'][0]['text'] if ok else None
        require(isinstance(answer, str) and 1 <= len(answer.strip()) <= 24000 and len(answer) <= 24000
                and key not in answer and (action != 'probe' or answer.strip().upper() == 'OK'),
                'provider_invalid_output')
    except (ValueError, KeyError, TypeError, IndexError, UnicodeError, RecursionError):
        raise Refused('provider_invalid_output') from None
    return answer


if __name__ == '__main__':
    try:
        out = {'text': run()}
    except Refused as exc:
        out = {'error': exc.args[0]}
    except (TimeoutError, socket.timeout):
        out = {'error': 'provider_timeout'}
    except (ConnectionError, socket.gaierror, ssl.SSLError, http.client.HTTPException):
        out = {'error': 'provider_unreachable'}
    except Exception:
        out = {'error': 'provider_failed'}
    print(json.dumps(out))
    sys.exit(int('error' in out))
