# SPDX-License-Identifier: AGPL-3.0-only
"""Prepare service-private PAM/config at each start, from the current host policy."""
import configparser
import hashlib
import os
from pathlib import Path
import pwd
import re
import stat
import tempfile

OWNER = Path("/var/lib/redimo-nexus-setup/owner")
OUT = Path("/run/redimo-nexus-cockpit")


def trusted(path, directory=False):
    for entry in [*reversed(path.parents), path]:
        info = entry.lstat()
        wanted_dir = entry != path or directory
        if (info.st_uid or info.st_mode & 0o022 or
                not (stat.S_ISDIR(info.st_mode) if wanted_dir else stat.S_ISREG(info.st_mode))):
            raise SystemExit("Untrusted local Cockpit configuration path")


def write(name, data):
    with tempfile.NamedTemporaryFile(dir=OUT, delete=False) as tmp:
        tmp.write(data)
        os.fchmod(tmp.fileno(), 0o644)
    os.replace(tmp.name, OUT/name)


def prepare():
    trusted(OUT, True)
    trusted(OWNER)
    owner = OWNER.read_text().strip()
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", owner) or pwd.getpwnam(owner).pw_uid < 1000:
        raise SystemExit("An installed personal Ubuntu owner is required")
    pam = Path("/etc/pam.d/cockpit")
    trusted(pam)
    original = pam.read_bytes()
    if not original.startswith(b"#%PAM-1.0") or len(original) > 65536:
        raise SystemExit("Unsupported Cockpit PAM stack")
    # Keep the entire original PAM stack (password, account expiry, MFA, SSO and session).
    # Fail before prompting or opening a session for any other local or mapped identity.
    guard = f"requisite pam_succeed_if.so quiet user = {owner}\n".encode()
    # This reviewed Ubuntu profile uses a common-auth substack. Enforce the same
    # personal Unix password and account checks as the Nexus owner login, in that
    # very PAM transaction. Other distributions keep their original authentication.
    if hashlib.sha256(original).hexdigest() == "e757f705f8a1911e5417541d07a60537c8082d29172d055c3fcd918523acdf29":
        original += b"\nauth required pam_unix.so use_first_pass\naccount required pam_unix.so\n"
    write("pam", b"#%PAM-1.0\nauth " + guard + b"account " + guard + original)
    config = configparser.ConfigParser(interpolation=None, strict=True)
    config.optionxform = str
    existing = Path("/etc/cockpit/cockpit.conf")
    if os.path.lexists(existing):
        trusted(existing)
        config.read_string(existing.read_text())
    # Custom authentication transports may bypass the distro's PAM service. Refuse them
    # without changing the host's config; only these reviewed private settings are supported.
    required = {"WebService": {"Origins": "http://localhost", "LoginTo": "false",
                                "AllowUnencrypted": "true"}, "Session": {"IdleTimeout": "0"}}
    if config.defaults() or any(section not in required or
            set(config[section]) - set(required[section]) for section in config.sections()):
        raise SystemExit("Existing Cockpit configuration needs administrator review")
    for section, settings in required.items():
        if not config.has_section(section):
            config.add_section(section)
        for key, value in settings.items():
            previous = config.get(section, key, fallback=None)
            if previous not in (None, value):
                raise SystemExit(f"Existing Cockpit policy conflicts with private terminal setting {key}")
            config[section][key] = value
    from io import StringIO
    rendered = StringIO()
    config.write(rendered, space_around_delimiters=False)
    write("config", rendered.getvalue().encode())


if __name__ == "__main__":
    prepare()
