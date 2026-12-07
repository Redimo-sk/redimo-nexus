# SPDX-License-Identifier: AGPL-3.0-only
"""Personal provisioning of the console's sole server TLS key; it never leaves OpenBao in a response."""
import hashlib
import ipaddress
import json
import os
import pwd
import re
import stat

import local_vault as vault
import lan_tls as lan


def console_account():
    user=pwd.getpwnam('nexus-console')
    if not (0<user.pw_uid<1000 and user.pw_shell=='/usr/sbin/nologin' and user.pw_dir=='/nonexistent'
            and pwd.getpwuid(user.pw_uid).pw_name=='nexus-console'):
        raise ValueError('unexpected TLS service account')
    return user


def key_reference():
    state=vault.call('GET','sys/seal-status')
    if state.get('sealed') is not False:
        raise ValueError('vault must be unsealed')
    return vault.server_tls_reference(state['cluster_id'])


def san_type(name):
    from cryptography import x509
    try:
        return x509.IPAddress(ipaddress.IPv4Address(name))
    except ipaddress.AddressValueError:
        return x509.DNSName(lan.hostname(name))


def request_certificate(names,token):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    if not isinstance(names,list) or len(names) not in (1,2) or not all(isinstance(n,str) and n for n in names):
        raise ValueError('select the configured service IP or two distinct service names')
    sans=[san_type(n) for n in names]
    if len(names)==1:
        config=json.loads(protected(lan.CONFIG,16384))
        address,_=lan.address_scope(config['address'],config['clients'])
        if names[0]!=str(address) or 'hostname' in config or 'terminal_host' in config:
            raise ValueError('select the exact IP of the IP-based console')
    elif sans[0]==sans[1]:
        raise ValueError('select distinct service names')
    ref=key_reference()
    try:
        secret=vault.read(ref,token)
    except vault.VaultError as err:
        if err.status!=404:
            raise
        key=ec.generate_private_key(ec.SECP256R1())
        secret=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode('ascii')
        vault.store(ref,secret,token,expected_version=0)
    key=serialization.load_pem_private_key(secret.encode('ascii'),None)
    if not isinstance(key,ec.EllipticCurvePrivateKey) or not isinstance(key.curve,ec.SECP256R1):
        raise ValueError('unexpected TLS key type')
    req=x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).add_extension(
        x509.SubjectAlternativeName(sans),critical=True).add_extension(
        x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),critical=False).sign(key,hashes.SHA256())
    return {'ref':ref,'csr':req.public_bytes(serialization.Encoding.PEM).decode('ascii')}


def protected(path,limit):
    with os.fdopen(os.open(path,os.O_NOFOLLOW|os.O_RDONLY|os.O_NONBLOCK),'rb') as src:
        meta=os.fstat(src.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid or meta.st_mode&0o022 or not 1<=meta.st_size<=limit:
            raise ValueError('unsafe public configuration')
        data=src.read(limit+1)
        if len(data)!=meta.st_size:
            raise ValueError('unstable public configuration')
        return data


def approved_reader(token,pin):
    from datetime import datetime,timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    account=console_account()
    directory=lan.CONFIG.parent
    meta=directory.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid or meta.st_mode&0o022:
        raise ValueError('unsafe configuration directory')
    config=json.loads(protected(lan.CONFIG,16384))
    ref=key_reference()
    if config.get('mode')!='vault' or config.get('key_ref')!=ref:
        raise ValueError('TLS reference not selected by the administrator')
    filename=config['chain']
    if not re.fullmatch(r'lan-[0-9a-f]{64}\.pem',filename):
        raise ValueError('invalid certificate filename')
    path=directory/filename
    chain=protected(path,131072)
    if filename!='lan-'+hashlib.sha256(chain).hexdigest()+'.pem' or b'PRIVATE KEY' in chain:
        raise ValueError('public chain changed')
    leaf=x509.load_pem_x509_certificate(chain)
    now=datetime.now(timezone.utc)
    if not isinstance(pin,str) or not re.fullmatch('[a-f0-9]{64}',pin) or lan.fingerprint(chain)!=pin:
        raise ValueError('owner-selected certificate fingerprint differs')
    if not leaf.not_valid_before.replace(tzinfo=timezone.utc)<=now<leaf.not_valid_after.replace(tzinfo=timezone.utc):
        raise ValueError('certificate expired or not yet valid')
    alt=lan.terminal_identity(config,path)
    sans=leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    names=(lan.public_identity(config),) if lan.terminal_on_own_port(config) else (lan.public_identity(config),alt)
    if not alt or any(san_type(name) not in sans for name in names):
        raise ValueError('both configured service names must be certified')
    eku=leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    if x509.oid.ExtendedKeyUsageOID.SERVER_AUTH not in eku:
        raise ValueError('certificate must permit server authentication')
    try:
        if leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            raise ValueError('server leaf cannot be a CA')
    except x509.ExtensionNotFound:
        pass
    key=serialization.load_pem_private_key(vault.read(ref,token).encode('ascii'),None)
    def public(k):
        return k.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    if public(key.public_key())!=public(leaf.public_key()):
        raise ValueError('server certificate and stored key differ')
    return ref,account.pw_uid
