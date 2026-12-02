# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read a pinned publisher announcement and record its verified version locally."""
import argparse
import base64
import binascii
import datetime as dt
import hashlib
import http.client
import json
from pathlib import Path
import re
import signal
import ssl
import sys
from urllib.parse import urlsplit

CONFIG = Path("/etc/redimo-nexus")
RELEASE = Path(__file__).resolve().with_name("VERSION")
SOCKET = "/run/mysqld/mysqld.sock"
LIMIT = 16384


class Rejected(ValueError):
    pass


def read_limited(stream, limit=LIMIT):
    result = stream.read(limit + 1)
    if len(result) > limit:
        raise Rejected()
    return result


def read_file(path, limit):
    with path.open("rb") as stream:
        return read_limited(stream, limit)


def version(value):
    component = r"(?:0|[1-9][0-9]{0,5})"
    if not isinstance(value, str) or not re.fullmatch(rf"{component}\.{component}\.{component}", value):
        raise Rejected()
    return tuple(map(int, value.split(".")))


def object_fields(data, keys):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise Rejected()
        return result

    obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    if not isinstance(obj, dict) or set(obj) != set(keys) or not all(isinstance(v, str) for v in obj.values()):
        raise Rejected()
    return obj


def feed_endpoint(url):
    if not url.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in url) or any(c in url for c in "?#\\"):
        raise Rejected()
    endpoint = urlsplit(url)
    if endpoint.scheme != "https" or not endpoint.hostname or "@" in endpoint.netloc:
        raise Rejected()
    if endpoint.port == 0:
        raise Rejected()
    return endpoint


def fetch(url, context=None):
    endpoint = feed_endpoint(url)
    conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=6, context=context)
    try:
        conn.request("GET", endpoint.path or "/", headers={"Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError()
        return read_limited(response)
    finally:
        conn.close()


def timestamp(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        raise Rejected()
    return dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def verify(envelope, public_key, now):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    outer = object_fields(envelope, ("payload", "signature"))
    payload = base64.b64decode(outer["payload"], validate=True)
    signature = base64.b64decode(outer["signature"], validate=True)
    key = load_pem_public_key(public_key)
    if not isinstance(key, Ed25519PublicKey) or len(signature) != 64:
        raise Rejected()
    try:
        key.verify(signature, payload)
    except InvalidSignature:
        raise Rejected() from None
    release = object_fields(payload, ("product", "channel", "version", "manifest_sha256", "issued_at", "expires_at"))
    if release["product"] != "redimo-nexus" or release["channel"] != "stable":
        raise Rejected()
    version(release["version"])
    if not re.fullmatch(r"[0-9a-f]{64}", release["manifest_sha256"]):
        raise Rejected()
    issued, expires = timestamp(release["issued_at"]), timestamp(release["expires_at"])
    if issued >= expires or expires - issued > dt.timedelta(days=30) or issued > now + dt.timedelta(minutes=5) or expires <= now:
        raise Rejected()
    return release


def record(procedure, values):
    import pymysql
    statements = {
        "verified": "CALL notification_release_verified(%s,%s,%s)",
        "status": "CALL notification_release_check_status(%s)",
    }
    conn = pymysql.connect(unix_socket=SOCKET, user="nexus-update", database="nexus",
                           connect_timeout=4, read_timeout=5, write_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute(statements[procedure], values)
            while cur.nextset():
                pass
        conn.commit()
    except pymysql.MySQLError as exc:
        if exc.args and exc.args[0] == 1644:
            raise Rejected() from None
        raise
    finally:
        conn.close()


def check(installed, config=CONFIG, get=fetch, write=record, manifest=RELEASE.with_name("SHA256SUMS")):
    try:
        source = object_fields(read_file(config / "updates.json", 4096), ("feed_url",))
        key = read_file(config / "publisher-ed25519.pem", 4096)
        envelope = get(source["feed_url"])
        release = verify(envelope, key, dt.datetime.now(dt.timezone.utc))
        available = release["version"]
        if installed == available:
            try:
                digest = hashlib.sha256(read_file(manifest, 4 * 1024 * 1024)).hexdigest()
            except FileNotFoundError:
                raise Rejected() from None
            if digest != release["manifest_sha256"]:
                raise Rejected()
        write("verified", (installed, available, release["manifest_sha256"]))
        return 0, f"installed={installed} verified={available} newer={version(available) > version(installed)}"
    except FileNotFoundError:
        status = "unconfigured"
    except (ValueError, RecursionError, binascii.Error):
        status = "invalid"
    except (OSError, http.client.HTTPException):
        status = "unavailable"
    write("status", (status,))
    return (0 if status == "unconfigured" else 1), status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--version", action="store_true")
    group.add_argument("--check", action="store_true")
    args = parser.parse_args()
    installed = read_file(RELEASE, 64).decode("ascii").strip()
    version(installed)
    if args.version:
        print(installed)
        return 0
    if hasattr(signal, "SIGALRM"):
        def deadline(_signum, _frame):
            raise TimeoutError()
        signal.signal(signal.SIGALRM, deadline)
        signal.alarm(22)
    try:
        code, result = check(installed)
        print(result)
        return code
    except Exception:
        print("Update checker could not record an outcome.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
