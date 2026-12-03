#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Test wrapper only (tools/test-manager-bootstrap.sh task-core): the released task core service
with a fake wake adapter for the channel 'fake'.

Usage: task_core_fake_wake.py RELEASE_DIR RECORD_FILE [service arguments ...]

The released code has no test hook: this wrapper imports the service from RELEASE_DIR,
registers the fake adapter in the one adapter registry and runs the service's main().
Every wake is appended to RECORD_FILE as one JSON line with the wake's own fields. When
RECORD_FILE + '.slow' exists, each wake first waits that many seconds (SIGTERM tests).
No application or provider is called.
"""
import json
import os
import sys
import time


def run(release, record, argv):
    sys.path.insert(0, release)
    import task_core_service
    import task_wake_adapters
    from task_dispatcher import Receipt, WakeAdapter

    class FakeWake(WakeAdapter):
        def wake(self, wake):
            with open(record, "a", encoding="ascii") as out:
                out.write(json.dumps(vars(wake), sort_keys=True) + "\n")
            try:
                with open(record + ".slow", encoding="ascii") as slow:
                    time.sleep(float(slow.read().strip() or 0))
            except FileNotFoundError:
                pass
            return Receipt("delivered", receipt_ref="fake:" + wake.idempotency_key)

    task_wake_adapters.ADAPTERS["fake"] = FakeWake()
    return task_core_service.main(argv)


if __name__ == "__main__":
    if len(sys.argv) < 3 or os.getuid() == 0:
        sys.exit("Run as the task core account: task_core_fake_wake.py RELEASE_DIR RECORD_FILE [args ...]")
    sys.exit(run(sys.argv[1], sys.argv[2], sys.argv[3:]))
