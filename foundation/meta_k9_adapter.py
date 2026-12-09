# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""W2/W3/W5 Meta adapter. The peer-checked K9 worker chooses the account and opens stdin."""
import json
import os
from pathlib import Path
import re
import stat
import sys

import meta_api_native as muse
from provider_application import UUID

WORK = Path('/run/redimo-nexus-k9/work-meta')


def run(action, model, path, input_stream):
    if action not in ('probe', 'work') or model not in muse.STANDARD_TEXT_MODELS:
        raise ValueError('model_unavailable')
    st = WORK.lstat()
    if (path.parent != WORK or not path.name.startswith('request-') or WORK.resolve() != WORK
            or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700):
        raise ValueError('provider_failed')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        st = os.fstat(f.fileno())
        if (st.st_uid != os.geteuid() or not stat.S_ISREG(st.st_mode) or stat.S_IMODE(st.st_mode) != 0o600
                or st.st_nlink != 1 or not 1 <= st.st_size <= 200000):
            raise ValueError('provider_failed')
        data = json.loads(f.read(200001))
    if (not isinstance(data, dict) or set(data) != {'model','prompt','connection_id'} or data['model'] != model
            or not isinstance(data['connection_id'], str) or not isinstance(data['prompt'], str)
            or not 1 <= len(data['prompt'].strip()) <= 12000
            or (action == 'work' and not UUID.fullmatch(data['connection_id']))
            or (action == 'probe' and (data['connection_id'] != '' or data['prompt'] != 'Reply with the single word OK.'))):
        raise ValueError('provider_failed')
    line = input_stream.readline(514)
    if not re.fullmatch(rb'[A-Za-z0-9|._=+/:-]{16,512}\n', line) or input_stream.read(1):
        raise ValueError('provider_rejected_key')
    text = muse._run(line[:-1].decode('ascii'), model, data['prompt'], 0, slot=muse.TurnSlot(), worker_runtime=WORK)
    if action == 'probe' and text.upper().strip(' .') != 'OK':
        raise ValueError('provider_invalid_output')
    return text


def main(argv):
    try:
        if len(argv) != 2 or os.getuid() == 0 or os.getuid() != os.geteuid():
            raise ValueError('provider_failed')
        result = run(*argv, Path(os.environ['NEXUS_K9_REQUEST_FILE']), sys.stdin.buffer)
        print(json.dumps({'text': result}, ensure_ascii=True))
        return 0
    except Exception as exc:
        # Never pass argv, input, a key, a path or a native diagnostic through the worker.
        code = str(exc) if type(exc) is ValueError and str(exc) in (
            'model_unavailable', 'provider_rejected_key', 'provider_invalid_output') else 'provider_failed'
        print(json.dumps({'error': code}))
        return 1
