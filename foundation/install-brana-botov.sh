#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# Bot gateway (brana-botov) and its bridge (most): versioned, sealed install from the release, no terminal steps
# afterwards. Model: install-vector.sh. Row 2000855.
#
#   install-brana-botov.sh [--wheelhouse DIR]
#
# - Each content revision lives in /opt/redimo-nexus-brana-boti/r-<12 hex>, sealed (seal.sha256), never rewritten.
# - The active revision is one atomic link "aktivna" (ln -s to a temporary name, then mv -T). The fixed paths the units
#   use (brana_boti.py, most.py, texty.py, ulozisko_brany.py, nexus-bot, venv) are links to aktivna/<name>, set once.
#   The units therefore never change between revisions; rollback = switch aktivna back. Old revisions stay.
# - A fixed path that is a plain file or directory (manual install) stops the installer without any change.
# - brana.env is created from the template only when missing and never rewritten. No secret is written anywhere:
#   the bridge creates its own token in /run (0600) at start.
# - The bridge (redimo-nexus-most) is enabled and started. The gateway (redimo-nexus-brana-boti) is enabled only when
#   NEXUS_BRANA_URL is set (it exits without a public address); otherwise it stays disabled and the owner step is printed.
set -euo pipefail
umask 022
src=$(cd -- "$(dirname -- "$0")" && pwd -P)
wheelhouse=
while (($#)); do
    case $1 in
        --wheelhouse) wheelhouse=$(realpath -e -- "${2:?}"); shift 2 ;;
        *) echo "install-brana-botov: unknown argument" >&2; exit 2 ;;
    esac
done
base=/opt/redimo-nexus-brana-boti
conf=/etc/redimo-nexus-brana-boti
env_file=$conf/brana.env
user=redimo-nexus-brana
files=(brana_boti.py most.py texty.py ulozisko_brany.py nexus-bot)
links=("${files[@]}" venv)
units=(redimo-nexus-most.service redimo-nexus-brana-boti.service)
ctl=/usr/local/sbin/nexus-bot

source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(uname -m) = x86_64 && $EUID = 0 ]]
[[ $(readlink -e /opt/redimo-nexus/current) = "$src" ]]
(cd "$src" && sha256sum --strict -c SHA256SUMS >/dev/null)
for f in "${files[@]}" brana-runtime.lock brana.env.priklad "${units[@]}"; do
    grep -qE "^[0-9a-f]{64}  $f\$" "$src/SHA256SUMS"
done
exec 8>/run/lock/redimo-nexus-brana-install.lock
flock -x 8

manual() {
    printf 'install-brana-botov: %s is not managed by this installer (%s). Nothing was changed.\n' "$1" "$2" >&2
    printf 'Owner step: stop redimo-nexus-brana-boti and redimo-nexus-most, move %s aside (for example to %s.manual-%s),\n' "$base" "$base" "$(date -u +%Y%m%dT%H%M%SZ)" >&2
    printf 'keep /etc/redimo-nexus-brana-boti/brana.env and the state in /var/lib, then run the installer again.\n' >&2
    exit 3
}

# --- 1. guard: every fixed path is absent or exactly ours; nothing is changed before all checks pass ---
for unit in "${units[@]}"; do
    path=/etc/systemd/system/$unit
    [[ ! -L $path && ( ! -e $path || -f $path ) ]] || manual "$path" "not a regular file"
    [[ ! -e $path ]] || cmp -s "$src/$unit" "$path" || manual "$path" "differs from the release unit"
done
if [[ -e $base || -L $base ]]; then
    [[ -d $base && ! -L $base && $(stat -c '%u:%a' "$base") = 0:755 ]] || manual "$base" "not a root-owned 0755 directory"
    for name in "${links[@]}"; do
        path=$base/$name
        if [[ -L $path ]]; then
            [[ $(readlink -- "$path") = "aktivna/$name" ]] || manual "$path" "link with a foreign target"
        elif [[ -e $path ]]; then
            manual "$path" "plain file or directory"
        fi
    done
    if [[ -L $base/aktivna ]]; then
        [[ $(readlink -- "$base/aktivna") =~ ^r-[0-9a-f]{12}$ ]] || manual "$base/aktivna" "link with a foreign target"
    elif [[ -e $base/aktivna ]]; then
        manual "$base/aktivna" "plain file or directory"
    fi
fi
if [[ -L $ctl ]]; then
    [[ $(readlink -- "$ctl") = "$base/nexus-bot" ]] || manual "$ctl" "link with a foreign target"
elif [[ -e $ctl ]]; then
    manual "$ctl" "plain file"
fi
if [[ -e $env_file || -L $env_file ]]; then
    [[ -f $env_file && ! -L $env_file ]] || manual "$env_file" "not a regular file"
fi

# --- 2. effective storage mode; for the Nexus core the database account from 0076 must already exist ---
mode=nexus
if [[ -f $env_file ]]; then
    mode=$(sed -n 's/^NEXUS_MOST_ULOZISKO=\([a-z]*\)[[:space:]]*$/\1/p' "$env_file" | tail -n 1)
    mode=${mode:-sqlite}
fi
if [[ $mode = nexus ]]; then
    ok=$(mysql --protocol=socket -NBe "SELECT COUNT(*) FROM mysql.global_priv WHERE CONVERT(User USING utf8mb4)='redimo-nexus-brana' AND CONVERT(Host USING utf8mb4)='localhost' AND JSON_VALUE(Priv,'\$.plugin')='unix_socket' AND JSON_EXTRACT(Priv,'\$.auth_or') IS NULL") \
        || { echo "install-brana-botov: the database is not reachable over its socket" >&2; exit 4; }
    [[ $ok = 1 ]] || { echo "install-brana-botov: database account redimo-nexus-brana@localhost (unix_socket, migration 0076) is missing" >&2; exit 4; }
fi

# --- 3. service account (no login, no home) ---
if ! getent passwd "$user" >/dev/null; then
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$user"
fi
getent group "$user" >/dev/null

# --- 4. sealed revision r-<12 hex> addressed by the content of the gateway files and the lock ---
rev=$(cd "$src" && sha256sum -- "${files[@]}" brana-runtime.lock | sha256sum | cut -c1-12)
dest=$base/r-$rev
if [[ ! -e $base ]]; then install -d -o root -g root -m 0755 "$base"; fi
[[ ! -L $dest ]]
if [[ ! -e $dest ]]; then
    stage=$(mktemp -d "$base/.install.XXXXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    /usr/bin/python3 -Im venv "$stage/venv"
    if [[ -n $wheelhouse ]]; then
        source_args=(--no-index --find-links "$wheelhouse")
    else
        source_args=(--index-url https://pypi.org/simple)
    fi
    "$stage/venv/bin/python" -Im pip --isolated install --no-cache-dir --disable-pip-version-check --no-compile \
        "${source_args[@]}" --require-hashes --only-binary=:all: -r "$src/brana-runtime.lock" >/dev/null
    "$stage/venv/bin/python" -Im pip --isolated check >/dev/null
    for f in "${files[@]}"; do install -m 0644 "$src/$f" "$stage/$f"; done
    chmod 0755 "$stage/nexus-bot"
    (cd "$stage" && "$stage/venv/bin/python" -IB -c 'import sys; sys.path.insert(0, "."); import texty, ulozisko_brany, mcp, httpx, starlette, uvicorn, pymysql')
    (cd "$stage" && find . -type f ! -name seal.sha256 -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > seal.sha256)
    chmod 0755 "$stage"
    mv -T -- "$stage" "$dest"
    trap - EXIT
fi
[[ -d $dest && $(stat -c '%u:%a' "$dest") = 0:755 && -f $dest/seal.sha256 ]]
(cd "$dest" && sha256sum --strict -c seal.sha256 >/dev/null)

# --- 5. fixed links (once) and the atomic switch of aktivna ---
before=$(readlink -- "$base/aktivna" 2>/dev/null || true)
for name in "${links[@]}"; do
    [[ -L $base/$name ]] || ln -s "aktivna/$name" "$base/$name"
done
if [[ $before != "r-$rev" ]]; then
    tmp=$base/.aktivna.$$
    ln -sfn "r-$rev" "$tmp"
    mv -T -- "$tmp" "$base/aktivna"
fi
[[ -L $ctl ]] || ln -s "$base/nexus-bot" "$ctl"

# --- 6. settings: template only when missing, never rewritten, no secret ---
if [[ ! -e $env_file ]]; then
    install -d -o root -g "$user" -m 0750 "$conf"
    tmpenv=$(mktemp "$conf/.brana.env.XXXXXXXX")
    {
        echo "# Created by install-brana-botov.sh from brana.env.priklad. No secret. Edit, then: systemctl restart redimo-nexus-brana-boti"
        grep -vE '^(NEXUS_BRANA_URL|NEXUS_MOST_ULOZISKO|NEXUS_BRANA_VLASTNIK_UID|#NEXUS_BRANA_VLASTNIK_UID|# NEXUS_MOST_ULOZISKO|# NEXUS_MOST_MARIADB_SOCKET|NEXUS_MOST_MARIADB_SOCKET)=' "$src/brana.env.priklad"
        echo "# Public https address of the gateway (owner step). The gateway stays off until it is set."
        echo "#NEXUS_BRANA_URL=https://..."
        echo "NEXUS_BRANA_VLASTNIK_UID=0"
        echo "NEXUS_MOST_ULOZISKO=nexus"
        echo "NEXUS_MOST_MARIADB_SOCKET=/run/mysqld/mysqld.sock"
    } > "$tmpenv"
    chown root:"$user" "$tmpenv"
    chmod 0640 "$tmpenv"
    mv -T -- "$tmpenv" "$env_file"
fi

# --- 7. the console may call the control socket (group of the gateway; takes effect at the next console start) ---
if getent passwd nexus-console >/dev/null && ! id -nG nexus-console | tr ' ' '\n' | grep -qx "$user"; then
    usermod -aG "$user" nexus-console
fi

# --- 8. units (only when missing; a differing unit was refused above), start ---
for unit in "${units[@]}"; do
    if [[ ! -e /etc/systemd/system/$unit ]]; then install -m 0644 "$src/$unit" "/etc/systemd/system/$unit"; fi
done
systemctl daemon-reload
systemctl enable --now redimo-nexus-most.service
if [[ -n $before && $before != "r-$rev" ]]; then
    systemctl try-restart redimo-nexus-most.service redimo-nexus-brana-boti.service
fi
systemctl is-active --quiet redimo-nexus-most.service
port=$(sed -n 's/^NEXUS_MOST_PORT=\([0-9]*\)[[:space:]]*$/\1/p' "$env_file" | tail -n 1)
/usr/bin/python3 -IB - "${port:-8770}" <<'PY'
import sys, time, urllib.request
for _ in range(30):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%s/zdravie" % sys.argv[1], timeout=2) as r:
            if r.status == 200:
                sys.exit(0)
    except Exception:
        pass
    time.sleep(1)
sys.exit("install-brana-botov: the bridge did not answer /zdravie")
PY
url=$(sed -n 's/^NEXUS_BRANA_URL=\(https\?:\/\/[^[:space:]]*\)[[:space:]]*$/\1/p' "$env_file" | tail -n 1)
if [[ -n $url && $url != https://brana.example.org ]]; then
    systemctl enable --now redimo-nexus-brana-boti.service
    systemctl is-active --quiet redimo-nexus-brana-boti.service
    echo "install-brana-botov: r-$rev active; bridge and gateway running"
else
    echo "install-brana-botov: r-$rev active; bridge running; gateway off until the owner sets a public address (NEXUS_BRANA_URL)"
fi
