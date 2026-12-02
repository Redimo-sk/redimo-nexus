#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
version=0.173.0
archive_hash=9f2e6e3cc1979d74c262aab702db9c1140d3c7480594e7bc02955544ccd24619
binary_hash=fd23df981d9e8453e0ce40dd40017ea0d171bc46d78e47dde3ce793ee31d9d63
name=codex-x86_64-unknown-linux-musl
dest=/opt/redimo-nexus/providers/codex-$version
defer=0
if [[ $# = 1 && $1 = --defer-temporary-download ]]; then defer=1; shift; fi
[[ $# = 0 && $EUID = 0 && $(uname -m) == x86_64 ]]
umask 022
for dir in /opt /opt/redimo-nexus /opt/redimo-nexus/providers; do
    [[ ! -L $dir ]]
    if [[ ! -e $dir ]]; then mkdir -p -m 0755 -- "$dir"; fi
    [[ -d $dir && $(stat -c '%u' -- "$dir") = 0 ]]
    (( (8#$(stat -c '%a' -- "$dir") & 022) == 0 ))
done
check_installed() {
    [[ ! -L $dest && -f $dest && $(stat -c '%u' -- "$dest") = 0 ]] || return 1
    local perm
    perm=$(stat -c '%a' -- "$dest") || return 1
    (( (8#$perm & 07777) == 0755 || (8#$perm & 07777) == 0555 )) || return 1
    printf '%s  %s\n' "$binary_hash" "$dest" | sha256sum --strict -c -
}
if [[ -e $dest || -L $dest ]]; then check_installed; exit; fi
tmp=$(mktemp -d /opt/redimo-nexus/providers/.codex.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
# Python keeps the signature in GitHub's HTTPS release redirect out of argv and logs.
if /usr/bin/python3 -IB - "$version" "$name" <<'PY'
import errno
import signal
import socket
import ssl
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

version, name = sys.argv[1:]
url = f"https://github.com/openai/codex/releases/download/rust-v{version}/{name}.tar.gz"
size = 119950327

class ReleaseRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        if (dest.scheme != "https" or dest.hostname not in {"github.com", "release-assets.githubusercontent.com"}
                or dest.port not in (None, 443) or dest.username is not None or dest.password is not None):
            raise ValueError("unexpected release redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def deadline(*_):
    raise TimeoutError()

def network(operation):
    try:
        return operation()
    except urllib.error.HTTPError as error:
        # A rejected redirect may carry a 3xx HTTPError.
        status = error.code
        error.close()
        sys.exit(75 if status in (408, 429) or 500 <= status <= 599 else 1)
    except OSError as error:
        reason = error.reason if isinstance(error, urllib.error.URLError) else error
        if isinstance(reason, ssl.SSLError):
            sys.exit(1)
        if isinstance(reason, socket.gaierror):
            sys.exit(75 if reason.errno == socket.EAI_AGAIN else 1)
        if (isinstance(reason, (TimeoutError, ConnectionError))
                or getattr(reason, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN)):
            sys.exit(75)
        sys.exit(1)

try:
    opener = urllib.request.build_opener(ReleaseRedirect())
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(120)
    with network(lambda: opener.open(url, timeout=20)) as remote, open("package.tar.gz", "xb") as local:
        length = remote.headers.get("Content-Length")
        if remote.status != 200 or (length is not None and int(length) != size):
            sys.exit(1)
        count = 0
        while chunk := network(lambda: remote.read(min(1024 * 1024, size - count + 1))):
            count += len(chunk)
            if count > size:
                sys.exit(1)
            local.write(chunk)
        if count != size:
            sys.exit(1)
    signal.alarm(0)
except Exception:
    # Do not expose a signed redirect, network configuration or local error details.
    sys.exit(1)
PY
then
    :
else
    rc=$?
    if [[ $rc = 75 && $defer = 1 ]]; then
        echo 'Stiahnutie aplikácie Codex je dočasne nedostupné. Inštalácia jadra pokračuje. V sprievodcovi pripojením môžeš prípravu Codexu zopakovať.' >&2
        exit 0
    fi
    echo 'Stiahnutie overeného balíka Codex sa nepodarilo.' >&2
    exit "$rc"
fi
printf '%s  package.tar.gz\n' "$archive_hash" | sha256sum --strict -c -
tar -xzOf package.tar.gz "$name" >binary
printf '%s  binary\n' "$binary_hash" | sha256sum --strict -c -
chmod 0755 binary
[[ $(./binary --version) = "codex-cli $version" ]]
# Publish atomically without replacing a file another preparation may have installed.
if ! ln -T -- binary "$dest"; then check_installed; fi
