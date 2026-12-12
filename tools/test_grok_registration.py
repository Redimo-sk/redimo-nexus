# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the selected Grok CLI profiles against the loopback-only billing issuer."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

from test_grok_device import main
from test_grok_limits_v1 import Cursor, record
from test_xai_studio_limits import SelectedCursor
import grok_account
import grok_billing
from grok_limits import read_service, studio_services
from provider_limits_schema import valid_service


def configure_fixture(account, principal, label, credential, kind="User"):
    # This brand new home is owned by the synthetic issuer test, in private tmpfs.
    home = Path(account.home.name) / ".grok"
    home.mkdir(mode=0o700, exist_ok=True)
    now = datetime.now(timezone.utc)
    fixture = {"key": credential, "auth_mode": "oidc", "oidc_issuer": "https://auth.x.ai", "create_time": now.isoformat(),
               "expires_at": (now + timedelta(hours=1)).isoformat(),
               "user_id": principal, "principal_id": principal, "principal_type": kind,
               "email": label}
    path = home / "auth.json"
    path.write_text(json.dumps({"https://accounts.x.ai/sign-in": fixture}))
    path.chmod(0o600)


def run(issuer):
    issuer.tasks = []
    instance, other_instance = str(uuid4()), str(uuid4())
    subjects = [str(uuid4()), str(uuid4())]
    labels = ["first@example.invalid", "second@example.invalid"]
    accounts = [grok_account.Account(str(uuid4())) for _ in subjects]

    def project(i, *, kind="User", label=None, subject=None):
        account = accounts[i]
        generation = account.generation
        credential = "synthetic-only-" + str(i)
        configure_fixture(account, subjects[i] if subject is None else subject,
                          labels[i] if label is None else label, credential, kind)
        issuer.identity = credential
        with patch.object(grok_account, "_account", account), patch.object(grok_account, "_state", "ready"):
            sample = grok_account.read_subscription_sample(generation)
            assert sample is not None
            window, ms, _ = sample
            assert window and window["kind"] == "credits"
            stamp = datetime(1970, 1, 1) + timedelta(milliseconds=ms)

            def service(cid=generation, **updates):
                row = record(cid, window["used_pct"])
                row.update(bound_at=stamp-timedelta(seconds=1), window_at=stamp, now_utc=stamp,
                           measured_at=stamp, instance_uuid=instance,
                           resets_at=datetime.fromtimestamp(window["resets_at"],timezone.utc).replace(tzinfo=None))
                row.update(updates)
                assert "registration_account" not in read_service(
                    Cursor({(1, cid): [row]}), 1, cid, version=2).get("context", {})
                legacy, = studio_services(SelectedCursor([row]))
                assert "registration_account" not in legacy.get("context", {})
                owner, = studio_services(SelectedCursor([row]), include_registration=True)
                return owner

            current = service()
            assert current["windows"][0]["status"] == "measured"
            assert valid_service(dict(current, generation=1))
            for disallowed in (service(accounts[1-i].generation),
                               service(now_utc=stamp+timedelta(seconds=120)),
                               service(measured_at=stamp-timedelta(milliseconds=1)),
                               service(authenticated=0),
                               service(access_method="xai_api",access_mode="api",evidence="official_api")):
                assert "registration_account" not in disallowed.get("context", {})
            ctx = current.get("context", {})
            identity = ctx.get("registration_account")
            assert "resets" not in ctx
            assert not any(f["id"].startswith("nexus.billing.") for f in ctx.get("facts", []))
            if identity is not None:
                assert identity["label"] == (labels[i] if label is None else label)
                assert set(identity) == {"id", "label"} and subjects[i] not in json.dumps(current)
                assert identity["id"] != service(instance_uuid=other_instance)["context"]["registration_account"]["id"]
            return identity

    try:
        first, second = project(0), project(1)
        assert first and second and first["id"] != second["id"]
        assert project(1) == second and project(0) == first
        accounts[0].close()
        accounts[0] = grok_account.Account(str(uuid4()))
        assert project(0, label="renamed@example.invalid")["id"] == first["id"]
        assert project(1, label=labels[0])["id"] == second["id"]
        assert project(0, kind="Team") is None
        assert project(1, subject="") is None
        assert project(0, label="") is None
        native_request = grok_billing._request
        def unavailable(process, buffer, number, method, params, deadline):
            if method == "_x.ai/auth/info":
                raise TimeoutError
            return native_request(process, buffer, number, method, params, deadline)
        with patch.object(grok_billing, "_request", side_effect=unavailable):
            assert project(0) is None
        assert issuer.billing_requests == 10 and not issuer.tasks
        print("PASS Grok Build 1.0.98: 2 synthetic accounts, both orders, 10 native samples, "
              "generation and instance isolation, preserved quota, zero model calls")
    finally:
        for account in accounts:
            account.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]), quota_only=run)
