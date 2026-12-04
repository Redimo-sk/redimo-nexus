# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The shared fixture with the administrator's switch OFF: messages to AI managers are refused.

    python3 -B tools/test_ai_switch_off.py /usr

The readiness fixture (tools/test_agent_readiness.run, ai_messages=False) sets the switch to "off" as the
administrator would. The console's manager-message handler and its addressed message are then refused with
ai_messages_disabled before any database access; the fixture's own state is unchanged. With the default (on), the
same fixture serves the message suites as V3 is installed.
"""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))


def client(sock, thread):
    from maria_owner import OwnerStore, ai_manager_messages_enabled
    from owner_setup import SetupConflict
    import manager_message
    assert ai_manager_messages_enabled() is False, "the switch is off"
    store = OwnerStore(sock)
    onboarding = SimpleNamespace(store=store, dispatch=SimpleNamespace(require=lambda *a: None), ready=lambda *a: True)
    for action in ("preview", "send", "preview_pickup", "approve_pickup"):
        try:
            manager_message.handle(onboarding, dict(action=action, thread=thread, message=1))
        except SetupConflict as err:
            assert str(err) == "ai_messages_disabled", (action, str(err))
        else:
            raise AssertionError("manager message %s passed with the switch off" % action)
    try:
        store.post_addressed({"action": "message", "thread": thread, "request_id": "00000000-0000-4000-8000-000000000002",
                              "body": "Synthetic switch-off message", "recipients": ["codex"]})
    except SetupConflict as err:
        assert str(err) == "ai_messages_disabled", str(err)
    else:
        raise AssertionError("an addressed message passed with the switch off")
    print("PASS shared fixture with the switch off: manager message and addressed message refused (ai_messages_disabled)")


def checked(local, sock, env, thread, cid):
    before = local("root", "SELECT COUNT(*) FROM owner_message").stdout
    subprocess.run(["runuser", "-u", "nobody", "--", sys.executable, "-B", __file__, "--client", str(sock), str(thread)],
                   env=env, check=True)
    assert local("root", "SELECT COUNT(*) FROM owner_message").stdout == before, "no message stored"


if __name__ == "__main__":
    if sys.argv[1] == "--client":
        client(sys.argv[2], int(sys.argv[3]))
    else:
        import test_agent_readiness
        test_agent_readiness.run(Path(sys.argv[1]), personal_thread_check=checked, ai_messages=False)
