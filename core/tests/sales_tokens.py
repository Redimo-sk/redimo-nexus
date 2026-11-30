#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Test key set for the nexus-core test: a throwaway identity provider on the loopback interface.

Writes into the given folder: jwks/certs (public keys as served by Keycloak at .../protocol/openid-connect/certs),
tokens.json (access tokens for every case the core must accept or refuse), tls/cert.pem + tls/key.pem (self-signed
certificate for 127.0.0.1). All keys are generated now, live only in the test folder and are never used anywhere else.
Usage: tokens.py <folder>
"""
import base64
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import os
import sys
import time

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

ISSUER = "https://id.example.test/realms/redimo"
AUDIENCE = "nexus-core"
ROLE = "nexus-ceo"


def b64(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def jwk(key, kid, alg, use="sig"):
    pub = key.public_key()
    d = json.loads((jwt.algorithms.RSAAlgorithm if isinstance(key, rsa.RSAPrivateKey) else jwt.algorithms.ECAlgorithm).to_jwk(pub))
    d.update(kid=kid, use=use, alg=alg)
    return d


def main(out):
    os.makedirs(os.path.join(out, "jwks"), exist_ok=True)
    os.makedirs(os.path.join(out, "tls"), exist_ok=True)
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    enc_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ec_key = ec.generate_private_key(ec.SECP256R1())
    with open(os.path.join(out, "jwks", "certs"), "w", encoding="utf-8") as f:
        json.dump({"keys": [jwk(rsa_key, "rsa-1", "RS256"), jwk(ec_key, "ec-1", "ES256"), jwk(enc_key, "enc-1", "RSA-OAEP", use="enc")]}, f)

    now = int(time.time())
    base = {"iss": ISSUER, "aud": AUDIENCE, "sub": "ceo-subject-0001", "azp": "nexus-console", "typ": "Bearer", "iat": now, "exp": now + 3600,
            "acr": "2", "realm_access": {"roles": [ROLE, "offline_access"]}}

    def sign(claims, key=rsa_key, kid="rsa-1", alg="RS256"):
        return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})

    t = {
        "ceo": sign(base),
        "ceo_es256": sign(base, ec_key, "ec-1", "ES256"),
        "ceo_client_role": sign(dict(base, realm_access={"roles": []}, resource_access={AUDIENCE: {"roles": [ROLE]}})),
        "ceo_aud_list": sign(dict(base, aud=["account", AUDIENCE])),
        "norole": sign(dict(base, sub="user-0002", realm_access={"roles": ["offline_access"]})),
        "expired": sign(dict(base, iat=now - 7200, exp=now - 3600)),
        "wrong_aud": sign(dict(base, aud="account")),
        "wrong_iss": sign(dict(base, iss="https://evil.example.test/realms/redimo")),
        "bad_azp": sign(dict(base, azp="other-client")),
        "id_token": sign(dict(base, typ="ID")),
        "no_exp": sign({k: v for k, v in base.items() if k != "exp"}),
        "no_sub": sign({k: v for k, v in base.items() if k != "sub"}),
        "future_nbf": sign(dict(base, nbf=now + 3600)),
        "unknown_kid": sign(base, kid="rsa-9"),
        "other_key": sign(base, other_key, "rsa-1"),
        "enc_kid": sign(base, enc_key, "enc-1"),
        "es_key_rs_alg": sign(base, rsa_key, "ec-1", "RS256"),
    }
    header_none = b64(json.dumps({"alg": "none", "typ": "JWT", "kid": "rsa-1"}).encode())
    t["alg_none"] = header_none + "." + b64(json.dumps(base).encode()) + "."
    t["alg_none_sig"] = header_none + "." + b64(json.dumps(base).encode()) + ".eA"
    # HS256 signed with the public key as the HMAC secret (algorithm confusion)
    pub_pem = rsa_key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    signing_input = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "rsa-1"}).encode()) + "." + b64(json.dumps(base).encode())
    t["hs256_confusion"] = signing_input + "." + b64(hmac.new(pub_pem, signing_input.encode(), hashlib.sha256).digest())
    t["garbage"] = "abc.def.ghi"
    with open(os.path.join(out, "tokens.json"), "w", encoding="utf-8") as f:
        json.dump(t, f)

    tls_key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "nexus-core test")])
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(tls_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(start).not_valid_after(start + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(tls_key, hashes.SHA256()))
    with open(os.path.join(out, "tls", "cert.pem"), "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    kp = os.path.join(out, "tls", "key.pem")
    with open(os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(tls_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    print("tokens=%d keys=3 issuer=%s" % (len(t), ISSUER))


if __name__ == "__main__":
    main(sys.argv[1])
