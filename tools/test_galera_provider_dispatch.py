# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run by test_galera_quorum on its freshly seeded cluster, under the console role."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from agent_dispatch import ClusterDispatchUnavailable
import claude_native
from manager_bootstrap import read
from maria_owner import OwnerStore
from onboarding import Onboarding


def exercise(sockets):
    workers = [Onboarding(OwnerStore(sock)) for sock in sockets]
    template = {"provider": "claude", "mode": "api", "access_method": "anthropic_api"}
    with workers[0].store.cursor() as cur:
        cur.execute("CALL owner_change_setup_roster(UUID(),0,'managers','1',JSON_ARRAY('claude'))")
        cur.execute("CALL owner_change_setup(UUID(),1,'nodes','3')")
        cur.execute("CALL owner_change_setup(UUID(),2,'path','migration')")
        handbook = read(cur)
        cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
        thread = cur.fetchone()["id"]

    def assignment(rid, **extra):
        return dict(template, action="assign", request_id=rid, brief_digest=handbook["digest"],
                    send_brief=True, **extra)

    def rejected(worker, request):
        try:
            worker.invoke(request)
        except ClusterDispatchUnavailable as error:
            assert str(error) == "cluster_dispatch_unavailable"
        else:
            raise AssertionError("unverified cluster admitted external dispatch")

    def snapshot(worker):
        with worker.store.cursor() as cur:
            cur.execute("SET SESSION wsrep_sync_wait=1")
            cur.execute("SELECT request_id,status,reply FROM owner_migration_attempt ORDER BY attempt_no")
            return [(row["request_id"], row["status"], row["reply"]) for row in cur.fetchall()]

    with (patch.object(claude_native, "available", return_value=True),
          patch.object(claude_native, "ready", return_value=True),
          patch.object(claude_native, "plan", return_value="Synthetic reply") as plan):
        for worker in workers:
            assert worker.invoke(dict(template, action="status"))["ready"]
        for same_id in (True, False):
            ids = [str(uuid4()), str(uuid4())]
            barrier = threading.Barrier(2)
            def race(i):
                barrier.wait(timeout=5)
                rejected(workers[i], assignment(ids[0] if same_id else ids[i]))
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(race, (0, 1)))
        assert all(not snapshot(worker) for worker in workers)
        # Durable rows represent work predating the topology change. A missing
        # reply cannot tell us whether the vendor has already performed the task.
        past, pending, connection = (str(uuid4()) for _ in range(3))
        with workers[0].store.cursor() as cur:
            for index, (rid, state, reply) in enumerate(
                [(past, "answered", "Earlier reply"), (pending, "sending", None)], 1
            ):
                cur.execute("""INSERT INTO owner_migration_attempt
                    (request_id,thread_id,provider_id,attempt_no,run_id,status,reply,access_mode,
                     runtime_app,access_method,handbook_revision,connection_id)
                    SELECT %s,%s,id,%s,%s,%s,%s,'api','Claude Code','anthropic_api',%s,%s
                    FROM provider WHERE provider_key='claude'""",
                    (rid, thread, index, workers[0].run_id, state, reply, handbook["revision"], connection))
        for worker in workers:
            assert len(snapshot(worker)) == 2
            for rid in (past, pending):
                assert worker.invoke(assignment(rid)) == {"request_id": rid}
        # Worker wakes up after the topology changed. Even after an uncertain
        # result and a new process, no automatic or owner retry may send here.
        workers[0].deliver("claude", "api", "anthropic_api", pending, handbook["brief"], thread, connection)
        for worker in workers:
            assert snapshot(worker) == [(past, "answered", "Earlier reply"), (pending, "uncertain", None)]
            restarted = Onboarding(worker.store)
            assert restarted.invoke(assignment(pending)) == {"request_id": pending}
            rejected(restarted, assignment(str(uuid4()), retry_of=pending))
        plan.assert_not_called()
    print("PASS Galera first-task: 4 concurrent admissions rejected, 0 submissions; "
          "answered and uncertain receipts survive replay and restart on all 3 peers", flush=True)


if __name__ == "__main__":
    exercise(sys.argv[1:])
