#!/usr/bin/python3 -IB
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The K9 worker invokes this fixed entry point after redeeming an account-bound lease."""
import json
import os
from pathlib import Path
import stat
import sys

sys.path.insert(0, '/opt/redimo-nexus/current')
from kimi_acp import ProviderFailure, worker_turn
from k9_protocol import ADAPTER_ERRORS, UUID

BASE = Path('/run/redimo-nexus-k9/work-kimi')
DEVICE = Path('/etc/redimo-nexus/k9-kimi-device-id')


def main():
    key = os.environ.pop('NEXUS_KIMI_KEY', None)
    if len(sys.argv) != 3 or sys.argv[1] not in ('work', 'probe'):
        raise ValueError()
    job = Path(os.environ['NEXUS_K9_REQUEST_FILE'])
    if job.parent.parent != BASE or not job.parent.name.startswith('kimi-job-') or job.resolve(strict=True) != job:
        raise ValueError()
    with os.fdopen(os.open(job, os.O_RDONLY | os.O_NOFOLLOW), encoding='utf-8') as stream:
        m = os.fstat(stream.fileno())
        if not (stat.S_ISREG(m.st_mode) and m.st_uid == os.geteuid()
                and stat.S_IMODE(m.st_mode) == 0o600 and m.st_size <= 600000):
            raise ValueError()
        data = json.load(stream)
    if set(data) != {'model', 'prompt', 'connection_id'} or data['model'] != sys.argv[2]:
        raise ValueError()
    if sys.argv[1] == 'probe':
        if data['connection_id'] != '' or data['prompt'] != 'Reply with the single word OK.':
            raise ValueError()
    elif not UUID.fullmatch(data['connection_id']):
        raise ValueError()
    answer = worker_turn(data['model'], data['prompt'], key, runtime_root=job.parent, device=DEVICE)
    if sys.argv[1] == 'probe' and answer.strip() != 'OK':
        raise ProviderFailure('provider_invalid_output')
    return answer


if __name__ == '__main__':
    try:
        text = main()
    except Exception as exc:
        code = str(exc) if isinstance(exc, ProviderFailure) and str(exc) in ADAPTER_ERRORS else 'provider_failed'
        print(json.dumps({'error': code}))
        sys.exit(1)
    print(json.dumps({'text': text}, ensure_ascii=True))
