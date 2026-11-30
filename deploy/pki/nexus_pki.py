#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""REDIMO Nexus internal PKI: one CA for the TLS listeners of the Nexus services (annex B.1: every hop is HTTPS).

Private keys are made in memory, go straight into the vault through the vault's own writer and are never printed
or written to a disk. The CA key comes back only through the environment (the installation's vault runner). Certificates are public and
are written to files. A key is stored as one line, "base64:" + base64 of the PEM (PKCS#8), because the vault
renderer for systemd units refuses values with line breaks.

  nexus_pki.py init-ca      --cert OUT.crt --vault-key KEY [--cn NAME] [--days 3650]
  nexus_pki.py issue-server --ca-cert CA.crt --cert OUT.crt --vault-key KEY --cn NAME [--ip IP ...] [--dns NAME ...]
                            [--days 365] [--ca-env NEXUS_CA_KEY]            (run under the vault runner, NEXUS_CA_KEY=<key>)
  nexus_pki.py check-key    --cert CERT --env VAR                           (run under the vault runner, VAR=<key>)
  nexus_pki.py show         CERT [CERT ...]

--vault-put CMD: the vault writer of the installation, or the environment variable NEXUS_VAULT_PUT (value on stdin,
arguments <key> <description>, answers "ok id=N kluc=KEY dlzka=N sha8=HEX"; an older value under the same key is kept
as superseded). Its error output is never shown, because it may repeat the statement.
Exit codes: 0 ok, 2 usage, 3 refused (would replace a CA), 4 vault write not confirmed, 5 key and certificate differ.
"""
import argparse
import base64
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

DEFAULT_PUT = os.environ.get("NEXUS_VAULT_PUT", "")
KEY_NAME = re.compile(r"^[a-z][a-z0-9_]{2,99}$")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
UTC = dt.timezone.utc


class Refused(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def out(**kw):
    sys.stdout.write(json.dumps(kw, ensure_ascii=False, sort_keys=True) + "\n")


def encode_key(key):
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return ("base64:" + base64.b64encode(pem).decode("ascii")).encode("ascii")


def decode_key(raw):
    raw = (raw or "").strip()
    if not raw:
        raise Refused(5, "the key variable is missing or empty")
    try:
        pem = base64.b64decode(raw[7:], validate=True) if raw.startswith("base64:") else raw.encode("ascii")
        return serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError, UnicodeEncodeError):
        raise Refused(5, "the key variable does not hold a PEM key") from None


def key_from_env(name):
    if not ENV_NAME.match(name):
        raise Refused(2, "not a plain variable name: %s" % name)
    raw = os.environ.pop(name, "")
    return decode_key(raw)


def pub_der(key_or_cert):
    pub = key_or_cert.public_key()
    return pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def fingerprint(cert):
    return cert.fingerprint(hashes.SHA256()).hex()


def not_before(cert):
    v = getattr(cert, "not_valid_before_utc", None)  # cryptography >= 42
    return v if v is not None else cert.not_valid_before.replace(tzinfo=UTC)


def not_after(cert):
    v = getattr(cert, "not_valid_after_utc", None)
    return v if v is not None else cert.not_valid_after.replace(tzinfo=UTC)


def describe(cert):
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = [str(v) for v in san.get_values_for_type(x509.IPAddress)] + san.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        names = []
    try:
        ca = cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    except x509.ExtensionNotFound:
        ca = False
    return {"subject": cert.subject.rfc4514_string(), "issuer": cert.issuer.rfc4514_string(), "ca": ca, "names": names,
            "not_before": not_before(cert).isoformat(), "not_after": not_after(cert).isoformat(),
            "serial": format(cert.serial_number, "x"), "sha256": fingerprint(cert)}


def write_public(path, cert):
    data = cert.public_bytes(serialization.Encoding.PEM)
    tmp = path + ".tmp-%d" % os.getpid()
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def vault_put(put_cmd, key_name, value, description):
    """Hands the value to the vault writer on stdin and checks its answer against our own hash of the value."""
    if not KEY_NAME.match(key_name):
        raise Refused(2, "not a plain vault key name: %s" % key_name)
    want = hashlib.sha256(value).hexdigest()[:8]
    try:
        r = subprocess.run(put_cmd + [key_name, description], input=value, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(4, "vault writer could not run (%s)" % type(e).__name__) from None
    answer = r.stdout.decode("utf-8", "replace").strip().splitlines()
    last = answer[-1] if answer else ""
    m = re.fullmatch(r"ok id=(\d+) kluc=(\S+) dlzka=(\d+) sha8=([0-9a-f]{8})", last)
    if r.returncode != 0 or not m:
        raise Refused(4, "vault writer did not confirm (exit %d)" % r.returncode)
    if m.group(2) != key_name or int(m.group(3)) != len(value) or m.group(4) != want:
        raise Refused(4, "vault writer answer does not match the value handed over")
    return {"vault_key": key_name, "vault_id": int(m.group(1)), "length": len(value), "sha8": want}


def name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def cmd_init_ca(a, put_cmd):
    if os.path.exists(a.cert):
        raise Refused(3, "%s exists; a new CA would make every issued certificate useless" % a.cert)
    key = ec.generate_private_key(ec.SECP384R1())
    start = dt.datetime.now(UTC) - dt.timedelta(minutes=5)
    ski = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    cert = (x509.CertificateBuilder().subject_name(name(a.cn)).issuer_name(name(a.cn)).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(start + dt.timedelta(days=a.days))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(ski, critical=False)
            .sign(key, hashes.SHA384()))
    value = encode_key(key)
    key = None
    stored = vault_put(put_cmd, a.vault_key, value, "REDIMO Nexus internal CA, private key EC P-384 (base64:PEM); certificate sha256 %s" % fingerprint(cert)[:16])
    value = None
    write_public(a.cert, cert)
    out(action="init-ca", cert=a.cert, **describe(cert), **stored)


def cmd_issue_server(a, put_cmd):
    with open(a.ca_cert, "rb") as f:
        ca_cert = x509.load_pem_x509_certificate(f.read())
    ca_key = key_from_env(a.ca_env)
    if pub_der(ca_key) != pub_der(ca_cert):
        raise Refused(5, "the CA key from %s does not belong to %s" % (a.ca_env, a.ca_cert))
    names = []
    for ip in a.ip or []:
        names.append(x509.IPAddress(ipaddress.ip_address(ip)))
    for d in a.dns or []:
        if not re.fullmatch(r"[a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?)*", d):
            raise Refused(2, "not a DNS name: %s" % d)
        names.append(x509.DNSName(d))
    if not names:
        raise Refused(2, "a server certificate needs at least one --ip or --dns")
    key = ec.generate_private_key(ec.SECP256R1())
    start = dt.datetime.now(UTC) - dt.timedelta(minutes=5)
    end = min(start + dt.timedelta(days=a.days), not_after(ca_cert))
    cert = (x509.CertificateBuilder().subject_name(name(a.cn)).issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(start).not_valid_after(end)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()), critical=False)
            .sign(ca_key, hashes.SHA384()))
    ca_key = None
    value = encode_key(key)
    key = None
    # the certificate goes in place only after the vault holds its key, so a restart never finds a new certificate with an old key
    stored = vault_put(put_cmd, a.vault_key, value, "REDIMO Nexus TLS %s, private key EC P-256 (base64:PEM); certificate sha256 %s, valid until %s"
                       % (a.cn, fingerprint(cert)[:16], end.date().isoformat()))
    value = None
    write_public(a.cert, cert)
    out(action="issue-server", cert=a.cert, **describe(cert), **stored)


def cmd_check_key(a):
    with open(a.cert, "rb") as f:
        cert = x509.load_pem_x509_certificate(f.read())
    key = key_from_env(a.env)
    same = pub_der(key) == pub_der(cert)
    key = None
    if not same:
        raise Refused(5, "the key in %s does not belong to %s" % (a.env, a.cert))
    out(action="check-key", cert=a.cert, match=True, sha256=fingerprint(cert), not_after=not_after(cert).isoformat())


def cmd_show(a):
    for p in a.certs:
        with open(p, "rb") as f:
            out(cert=p, **describe(x509.load_pem_x509_certificate(f.read())))


def main(argv=None):
    ap = argparse.ArgumentParser(description="REDIMO Nexus internal PKI (keys only in the vault)")
    ap.add_argument("--vault-put", default=DEFAULT_PUT, help="vault writer command (value on stdin)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init-ca")
    p.add_argument("--cert", required=True)
    p.add_argument("--vault-key", required=True)
    p.add_argument("--cn", default="REDIMO Nexus internal CA")
    p.add_argument("--days", type=int, default=3650)
    p = sub.add_parser("issue-server")
    p.add_argument("--ca-cert", required=True)
    p.add_argument("--ca-env", default="NEXUS_CA_KEY")
    p.add_argument("--cert", required=True)
    p.add_argument("--vault-key", required=True)
    p.add_argument("--cn", required=True)
    p.add_argument("--ip", action="append")
    p.add_argument("--dns", action="append")
    p.add_argument("--days", type=int, default=365)
    p = sub.add_parser("check-key")
    p.add_argument("--cert", required=True)
    p.add_argument("--env", required=True)
    p = sub.add_parser("show")
    p.add_argument("certs", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd in ("init-ca", "issue-server") and not a.vault_put:
        print("no vault writer: pass --vault-put or set NEXUS_VAULT_PUT", file=sys.stderr)
        return 2
    put_cmd = a.vault_put.split()
    try:
        if getattr(a, "days", 1) < 1 or getattr(a, "days", 1) > 3650:
            raise Refused(2, "--days must be 1 to 3650")
        if a.cmd == "init-ca":
            cmd_init_ca(a, put_cmd)
        elif a.cmd == "issue-server":
            cmd_issue_server(a, put_cmd)
        elif a.cmd == "check-key":
            cmd_check_key(a)
        else:
            cmd_show(a)
    except Refused as e:
        sys.stderr.write(json.dumps({"error": str(e), "code": e.code}) + "\n")
        return e.code
    except (OSError, ValueError) as e:
        sys.stderr.write(json.dumps({"error": "%s: %s" % (type(e).__name__, getattr(e, "strerror", None) or "invalid input"), "code": 2}) + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
