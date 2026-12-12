#!/usr/bin/python3 -IB
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The K9 worker invokes this fixed entry point after redeeming an account-bound lease."""
import grp
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import sys

sys.path.insert(0, '/opt/redimo-nexus/current')
import kimi_native as native
from kimi_acp import ProviderFailure, _CONFIG, _MANAGED, _Wire
from k9_protocol import ADAPTER_ERRORS, UUID

BASE = Path('/run/redimo-nexus-k9/work-kimi')
DEVICE = Path('/etc/redimo-nexus/k9-kimi-device-id')
_MODEL = re.compile(r'(?:kimi-|moonshot-|k[23])[a-zA-Z0-9._-]{0,90}')


def main():
    key = os.environ.pop('NEXUS_KIMI_KEY', None)
    if len(sys.argv) != 3 or sys.argv[1] not in ('work', 'probe'):
        raise ValueError()
    job = Path(os.environ['NEXUS_K9_REQUEST_FILE'])
    if job.parent != BASE or not job.name.startswith('request-') or job.resolve(strict=True) != job:
        raise ValueError()
    with os.fdopen(os.open(job, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), encoding='utf-8') as stream:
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
    device = DEVICE.lstat()
    if (device.st_uid != 0 or device.st_gid != grp.getgrnam('nxv-kimi').gr_gid
            or not stat.S_ISREG(device.st_mode) or stat.S_IMODE(device.st_mode) != 0o440):
        raise ValueError()
    timeout = 50 if sys.argv[1] == 'probe' else 90
    with tempfile.TemporaryDirectory(prefix='kimi-job-', dir=BASE) as job_home:
        answer = worker_turn(data['model'], data['prompt'], key, runtime_root=job_home,
                             device=DEVICE, timeout=timeout)
    if sys.argv[1] == 'probe' and answer.strip() != 'OK':
        raise ProviderFailure('provider_invalid_output')
    return answer


def worker_turn(model, prompt, key, *, runtime_root, device, timeout):
    """Used by the K9 child, which has already redeemed this account's single-use vault lease."""
    if not isinstance(model, str) or not _MODEL.fullmatch(model):
        raise ProviderFailure("model_unavailable")
    if not isinstance(key, str) or not re.fullmatch(r"sk-[a-zA-Z0-9_-]{12,500}", key):
        raise ProviderFailure("provider_rejected_key")
    if (not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode("utf-8")) > 32768
            or "\x00" in prompt or prompt.lstrip().startswith("/")):
        raise ProviderFailure("provider_invalid_input")
    # A managed deployment can override model routes, hooks and tools. Leave its
    # policies in effect; it requires separate qualification before using this adapter.
    try:
        _MANAGED.lstat()
    except FileNotFoundError:
        pass
    else:
        raise ProviderFailure("provider_managed_policy_unverified")
    account = native.Account(runtime_root=runtime_root, device=device)  # private tmpfs HOME/work
    try:
        (account.home / "config.toml").write_text(
            _CONFIG + '\n[providers.nexus]\ntype="kimi"\nbase_url=' + json.dumps(native.API)
            + '\napi_key_env="NEXUS_KIMI_KEY"\n[models.nexus]\nprovider="nexus"\nmodel='
            + json.dumps(model) + '\nmax_context_size=32768\n', encoding="utf-8")
        env = native._environment(account.home)
        env["NEXUS_KIMI_KEY"] = key
        with subprocess.Popen([str(native.BINARY), "acp"], cwd=account.work, env=env, bufsize=0,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              umask=0o077) as proc:
            try:
                wire = _Wire(proc, timeout)
                init = wire.request(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
                if (init.get("protocolVersion") != 1
                        or init.get("agentInfo") != {"name": "Kimi Code CLI", "version": "2.8.1"}):
                    raise ProviderFailure("provider_version_mismatch")
                new = wire.request(2, "session/new", {"cwd": str(account.work), "mcpServers": []})
                sid = new["sessionId"]
                if not isinstance(sid, str) or not 1 <= len(sid) <= 128:
                    raise ProviderFailure("provider_invalid_output")
                models = [v for v in new.get("configOptions", []) if v.get("id") == "model"]
                if (len(models) != 1 or models[0].get("currentValue") != "nexus"
                        or not any(m.get("value") == "nexus" and m.get("name") == model
                                   for m in models[0].get("options", []))):
                    raise ProviderFailure("provider_model_changed")
                chunks = []
                done = wire.request(3, "session/prompt", {
                    "sessionId": sid, "prompt": [{"type": "text", "text": prompt}]}, sid, chunks)
                answer = "".join(chunks)
                if (done.get("stopReason") != "end_turn" or not answer.strip()
                        or len(answer) > 24000 or key in answer):
                    raise ProviderFailure("provider_invalid_output")
                return answer
            finally:
                proc.kill()
    finally:
        account.close()

if __name__ == '__main__':
    try:
        text = main()
    except Exception as exc:
        code = str(exc) if isinstance(exc, ProviderFailure) and str(exc) in ADAPTER_ERRORS else 'provider_failed'
        print(json.dumps({'error': code}))
        sys.exit(1)
    print(json.dumps({'text': text}, ensure_ascii=True))
