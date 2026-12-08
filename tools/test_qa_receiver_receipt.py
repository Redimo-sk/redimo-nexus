# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Receipt identifiers of qa_receiver.py are created by the recipient process, stored atomically and reused."""
import contextlib
import io
import json
import multiprocessing
import os
import stat
import sys
import tempfile
import types
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
if "pymysql" not in sys.modules:
    try:
        import pymysql  # noqa: F401
    except ImportError:
        fake = types.ModuleType("pymysql")
        fake.MySQLError = type("MySQLError", (Exception,), {})
        sys.modules["pymysql"] = fake
import qa_receiver  # noqa: E402


def v4(value):
    parsed = uuid.UUID(value)
    return parsed.version == 4 and str(parsed) == value


def store(base):
    return os.path.join(base, *qa_receiver.RECEIPT_PATH)


def concurrent(args):
    base, req, rec = args
    qa_receiver.receipt_dir = lambda: store(base)
    return qa_receiver.stable_receipt(req, rec)[0]


def run_main(argv, operations):
    qa_receiver.operations = operations
    out, err = io.StringIO(), io.StringIO()
    old = sys.argv
    sys.argv = ["qa_receiver.py"] + argv
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = qa_receiver.main()
            except SystemExit as exc:
                rc = exc.code
    finally:
        sys.argv = old
    return rc, out.getvalue(), err.getvalue()


def main():
    checks = 0
    with tempfile.TemporaryDirectory() as base:
        os.chmod(base, 0o755)
        qa_receiver.receipt_dir = lambda: store(base)
        req, rec = str(uuid.uuid4()), str(uuid.uuid4())
        first, created = qa_receiver.stable_receipt(req, rec)
        assert created and v4(first); checks += 1
        path = os.path.join(store(base), f"{req}.{rec}")
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600; checks += 1
        assert stat.S_IMODE(os.stat(store(base)).st_mode) == 0o700; checks += 1
        again, created = qa_receiver.stable_receipt(req, rec)
        assert again == first and not created; checks += 1
        other, created = qa_receiver.stable_receipt(str(uuid.uuid4()), rec)
        assert created and other != first; checks += 1
        assert len(os.listdir(store(base))) == 2; checks += 1
        assert not [n for n in os.listdir(store(base)) if n.startswith(".")]; checks += 1

        req2 = str(uuid.uuid4())
        with multiprocessing.get_context("fork").Pool(8) as pool:
            values = pool.map(concurrent, [(base, req2, rec)] * 16)
        assert len(set(values)) == 1 and v4(values[0]); checks += 1

        bad = os.path.join(store(base), f"{str(uuid.uuid4())}.{rec}")
        with open(bad, "w") as fh:
            fh.write("not-a-uuid\n")
        os.chmod(bad, 0o600)
        try:
            qa_receiver.stable_receipt(os.path.basename(bad).split(".")[0], rec)
            raise AssertionError("invalid content accepted")
        except qa_receiver.ReceiptStoreError as exc:
            assert str(exc) == "receipt_store_invalid"; checks += 1

        target = os.path.join(base, "elsewhere")
        Path(target).write_text(str(uuid.uuid4()) + "\n")
        req3 = str(uuid.uuid4())
        os.symlink(target, os.path.join(store(base), f"{req3}.{rec}"))
        try:
            qa_receiver.stable_receipt(req3, rec)
            raise AssertionError("symlink followed")
        except OSError:
            checks += 1

        state = os.path.join(base, ".local", "state")
        os.chmod(state, 0o777)
        try:
            qa_receiver.stable_receipt(str(uuid.uuid4()), rec)
            raise AssertionError("writable shared level accepted")
        except qa_receiver.ReceiptStoreError as exc:
            assert str(exc) == "receipt_store_unsafe"; checks += 1
        os.chmod(state, 0o755)
        os.chmod(store(base), 0o750)
        try:
            qa_receiver.stable_receipt(str(uuid.uuid4()), rec)
            raise AssertionError("readable store accepted")
        except qa_receiver.ReceiptStoreError:
            checks += 1
        os.chmod(store(base), 0o700)

        rc, out, err = run_main(["received", req, rec, str(uuid.uuid4())], lambda *a: None)
        assert rc == 2 and not out; checks += 1          # the caller cannot supply a receipt
        rc, out, err = run_main(["received", req, rec.replace("-4", "-1", 1)], lambda *a: None)
        assert rc == 2 and not out; checks += 1

        seen = []
        def ok(sock, action, receipt):
            seen.append((action, receipt))
            return dict(request_id=receipt[0], recipient_id=receipt[1], receipt_id=receipt[2])
        rc, out, err = run_main(["received", req, rec], ok)
        row = json.loads(out)
        assert rc == 0 and seen == [("received", (req, rec, first))]; checks += 1
        assert row == dict(request_id=req, recipient_id=rec, receipt_id=first, receipt_source="qa_receiver",
                           receipt_created=False); checks += 1
        req4 = str(uuid.uuid4())
        rc, out, err = run_main(["received", req4, rec], ok)
        new = json.loads(out)
        assert rc == 0 and new["receipt_created"] is True and v4(new["receipt_id"]) and new["receipt_id"] != first; checks += 1
        rc2, out2, _ = run_main(["received", req4, rec], ok)
        assert rc2 == 0 and json.loads(out2)["receipt_id"] == new["receipt_id"]; checks += 1

        def mismatch(sock, action, receipt):
            return dict(request_id=receipt[0], recipient_id=receipt[1], receipt_id=str(uuid.uuid4()))
        rc, out, err = run_main(["received", req, rec], mismatch)
        assert rc == 1 and not out and "refused" in err; checks += 1

        def refused(sock, action, receipt):
            raise sys.modules["pymysql"].MySQLError(1644, "qa_receipt_conflict")
        rc, out, err = run_main(["received", req, rec], refused)
        assert rc == 1 and not out and "qa_receipt_conflict" not in err; checks += 1
        rc, out, err = run_main(["pickup"], lambda s, a, r: None if r is None else 1 / 0)
        assert rc == 0 and out.strip() == "null"; checks += 1
    print(f"PASS test_qa_receiver_receipt {checks} checks")


if __name__ == "__main__":
    main()