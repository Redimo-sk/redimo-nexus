#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 022
cd -- "$(dirname -- "$0")"
source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(uname -m) = x86_64 ]] || { echo "Potrebné je Ubuntu Server 24.04 LTS x86-64."; exit 1; }
sha256sum --strict -c SHA256SUMS >/dev/null
owner=${SUDO_USER:-}
if [[ ${1:-} = --check ]]; then
    echo "Ubuntu 24.04 x86-64 a integrita súborov: OK."
    command -v systemctl >/dev/null
    systemctl show --property=Version --value >/dev/null
    exit 0
fi
dictation=0
with_claude=0
with_meta=0
for option in "$@"; do
    case "$option" in
        --with-dictation) dictation=1 ;;
        --with-claude) with_claude=1 ;;
        --with-meta) with_meta=1 ;;
        *) echo "Možnosti: --check, --with-claude, --with-meta, --with-dictation."; exit 2 ;;
    esac
done
[[ $EUID = 0 && -n $owner && $(id -u "$owner") -gt 0 ]] || { echo "Prihlás sa ako vlastník servera a spusti sudo bash setup-ubuntu.sh."; exit 2; }
base=/opt/redimo-nexus
state=/var/lib/redimo-nexus-setup
unit=/etc/systemd/system/redimo-nexus.service
connector=/usr/local/bin/redimo-nexus-connect
exec 9>/run/lock/redimo-nexus-setup.lock
flock -x 9
revision=$(sha256sum SHA256SUMS); revision=${revision%% *}
if [[ ! -f $state/owner ]]; then
    for target in "$state" "$base" "$unit" "$connector" /etc/systemd/system/redimo-nexus-update.{timer,service}; do
        [[ ! -e $target && ! -L $target ]] || { echo "Existujúca inštalácia vyžaduje kontrolu."; exit 1; }
    done
    if getent passwd nexus-console >/dev/null || getent group nexus-owners >/dev/null || getent passwd nexus-update >/dev/null || getent group nexus-update >/dev/null; then
        echo "Názov účtu alebo skupiny už je obsadený."; exit 1
    fi
    install -d -m 0700 "$state"
    printf '%s\n' "$owner" >"$state/owner"
fi
[[ $(cat "$state/owner") = "$owner" ]] || { echo "Pokračuj pod pôvodným vlastníkom."; exit 1; }
if [[ -f $state/revision && $(cat "$state/revision") != "$revision" ]]; then
    echo "Iné vydanie je už nainštalované. Zmena vyžaduje samostatný návratový postup."; exit 1
fi
printf '%s\n' "$revision" >"$state/revision"
echo "1/4  Závislosti Ubuntu"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove --no-install-recommends mariadb-server mariadb-client python3-pymysql python3-cryptography openssh-server ca-certificates curl
systemctl enable --now mariadb.service
getent group nexus-owners >/dev/null || groupadd --system nexus-owners
getent passwd nexus-console >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid nexus-owners nexus-console
getent group nexus-update >/dev/null || groupadd --system nexus-update
getent passwd nexus-update >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid nexus-update nexus-update
usermod -aG nexus-owners "$owner"
echo "2/4  Inštalácia overených súborov"
target=$base/releases/$revision
install -d "$base/releases"
if [[ ! -d $target ]]; then
    stage=$(mktemp -d "$base/releases/.stage.XXXXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    chmod 0755 "$stage"
    while read -r hash file; do
        [[ $file =~ ^[A-Za-z0-9_-][A-Za-z0-9._-]*$ ]] || exit 1
        install -m 0644 "$file" "$stage/$file"
    done < SHA256SUMS
    install -m 0644 SHA256SUMS "$stage/SHA256SUMS"
    (cd "$stage" && sha256sum --strict -c SHA256SUMS >/dev/null)
    mv -T -- "$stage" "$target"
fi
cmp SHA256SUMS "$target/SHA256SUMS"
(cd "$target" && sha256sum --strict -c SHA256SUMS >/dev/null)
if [[ ! -L $base/current ]]; then ln -s "$target" "$base/current"; fi
[[ $(readlink -e "$base/current") = "$target" ]] || exit 1
bash "$target/install-codex.sh"
if [[ $with_claude = 1 ]]; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove --no-install-recommends gpg gpg-agent
    bash "$target/install-claude-native.sh"
fi
if [[ $with_meta = 1 ]]; then bash "$target/install-meta.sh"; fi
echo "3/4  Databáza vlastníka"
socket=/run/mysqld/mysqld.sock
if [[ ! -f $state/db-ready ]]; then
    sh "$target/init-owner-db.sh" "$socket" nexus-console
    touch "$state/db-ready"
fi
runuser -u nexus-console -- /usr/bin/python3 -B -c 'import sys;sys.path.insert(0,sys.argv[1]);from maria_owner import OwnerStore;OwnerStore(sys.argv[2]).state()' "$target" "$socket"
echo "4/4  Služba a súkromný vstup"
install -m 0755 "$target/redimo-nexus-connect" "$connector"
install -m 0644 "$target/redimo-nexus.service" "$unit"
for name in service timer; do
    install -m 0644 "$target/redimo-nexus-update.$name" "/etc/systemd/system/redimo-nexus-update.$name"
done
config=/etc/redimo-nexus
[[ ! -L $config ]] || exit 1
[[ -d $config ]] || install -d -o root -g root -m 0755 "$config"
[[ $(stat -c %u "$config") = 0 && $(( 8#$(stat -c %a "$config") & 022 )) = 0 ]] || exit 1
for file in updates.json publisher-ed25519.pem; do
    if [[ -e $config/$file || -L $config/$file ]]; then
        [[ ! -L $config/$file && -f $config/$file && $(stat -c %u "$config/$file") = 0 && $(( 8#$(stat -c %a "$config/$file") & 022 )) = 0 ]] || exit 1
    elif [[ -f $target/$file ]]; then
        install -o root -g root -m 0644 "$target/$file" "$config/$file"
    fi
done
systemctl daemon-reload
systemctl enable --now redimo-nexus.service redimo-nexus-update.timer
for unused in {1..20}; do [[ -S /run/redimo-nexus/owner.sock ]] && break; sleep .5; done
systemctl is-active --quiet redimo-nexus.service
[[ -S /run/redimo-nexus/owner.sock ]] || { echo "Služba nevytvorila súkromný vstup."; exit 1; }
if [[ $dictation = 1 ]]; then bash "$target/install-dictation.sh" --enable; fi
echo "Pripravené. Na NB/PC otvor Open-Nexus.vbs s SSH adresou vlastníka. Použi nové SSH spojenie."
