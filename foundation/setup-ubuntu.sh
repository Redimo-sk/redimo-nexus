#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 022
cd -- "$(dirname -- "$0")"
source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(uname -m) = x86_64 ]] || { echo "Potrebné je Ubuntu Server 24.04 LTS x86-64."; exit 1; }
sha256sum --strict -c SHA256SUMS >/dev/null
/usr/bin/python3 -IB ./ubuntu_cpu.py
# Display the same first-install notice as the offline guide, also during --check.
sed -n '/^> /{s/^> //;s/\*\*//g;p;}' START.md
owner=${SUDO_USER:-}
if [[ ${1:-} = --owner ]]; then
    [[ $EUID = 0 && $# -ge 2 && ${2:-} =~ ^[a-z_][a-z0-9_-]{0,30}$ ]] || { echo "Správca uvedie existujúci osobný účet: --owner MENO"; exit 2; }
    owner=$2
    shift 2
fi
if [[ ${1:-} = --check ]]; then
    echo "Ubuntu 24.04 x86-64 a integrita súborov: OK."
    command -v systemctl >/dev/null
    systemctl show --property=Version --value >/dev/null
    exit 0
fi
lan_mode=auto
lan_interface=
# Owner's request of 8. 12.: the Slovak recognizer is installed with Nexus and active from the first start.
# 1 = by default (a failed download leaves Nexus installed and the chat offers the preparation), 2 = asked for.
dictation=1
with_terminal=0
with_bridge_launcher=0
with_claude=1
require_claude=0
provider_command=prepare
with_meta=0
with_qwen=0
with_mistral=0
with_grok=0
with_kimi=0
with_deepseek=0
with_cerebras=0
with_groq=0
owner_access=0
with_gemini=0
with_chat=()
for option in "$@"; do
    case "$option" in
        --local-only) [[ $lan_mode = auto ]] || exit 2; lan_mode=off ;;
        --lan=*) [[ $lan_mode = auto && -n ${option#*=} ]] || exit 2; lan_mode=explicit; lan_interface=${option#*=} ;;
        --with-dictation) dictation=2 ;;
        --without-dictation) dictation=0 ;;
        --with-terminal) with_terminal=1 ;;
        --with-claude) with_claude=1; require_claude=1 ;;
        --without-claude) with_claude=0; require_claude=0 ;;
        --providers-check-only) provider_command=check ;;
        --with-meta) with_meta=1 ;;
        --with-qwen) with_qwen=1 ;;
        --with-mistral) with_mistral=1 ;;
        --with-grok) with_grok=1 ;;
        --with-kimi) with_kimi=1 ;;
        --with-deepseek) with_deepseek=1 ;;
        --with-cerebras) with_cerebras=1 ;;
        --with-groq) with_groq=1 ;;
        --with-owner-access) owner_access=1 ;;
        --with-bridge-launcher) with_bridge_launcher=1 ;;
        --with-gemini) with_gemini=1 ;;
        --with-groq-chat|--with-mistral-chat)
            chat=${option#--with-}
            with_chat+=("$chat") ;;
        *) echo "Možnosti: --check, --local-only, --with-bridge-launcher, --lan=ADRESA/PREFIX, --without-claude, --with-claude, --with-meta, --with-qwen, --with-mistral, --with-grok, --with-kimi, --with-deepseek, --with-cerebras, --with-groq, --with-gemini, --with-dictation, --without-dictation, --with-terminal, --with-owner-access, --providers-check-only."
           for chat in groq-chat mistral-chat; do
               [[ ! -f install-$chat.sh ]] || echo "--with-$chat"
           done
           exit 2 ;;
    esac
done
if [[ $with_terminal = 1 && $lan_mode = off ]]; then
    echo "Terminál v rozhovore potrebuje súkromné HTTPS pripojenie k Nexusu." >&2
    exit 2
fi
[[ $EUID = 0 && -n $owner && $owner =~ ^[a-z_][a-z0-9_-]{0,30}$ && $(id -u -- "$owner") -ge $(awk '$1=="UID_MIN"{print $2; exit}' /etc/login.defs) && $(id -un -- "$owner") = "$owner" ]] || { echo "Prihlás sa ako vlastník servera a spusti sudo bash setup-ubuntu.sh."; exit 2; }
base=/opt/redimo-nexus
state=/var/lib/redimo-nexus-setup
unit=/etc/systemd/system/redimo-nexus.service
connector=/usr/local/bin/redimo-nexus-connect
exec 9>/run/lock/redimo-nexus-setup.lock
flock -x 9
revision=$(sha256sum SHA256SUMS); revision=${revision%% *}
if [[ ! -f $state/owner ]]; then
    # A new installation must not partially configure this machine before discovering a GitHub unit collision.
    for target in /etc/systemd/system/redimo-nexus-github{.socket,@.service} /run/redimo-nexus-github.sock; do
        [[ ! -e $target && ! -L $target ]] || { echo "Existujúca jednotka GitHub vyžaduje kontrolu."; exit 1; }
    done
    if getent passwd nxv-github >/dev/null || getent group nxv-github >/dev/null; then
        echo "Názov účtu alebo skupiny pre GitHub je už obsadený."; exit 1
    fi
    for target in "$state" "$base" "$unit" "$connector" /usr/local/bin/nexus-pripojit /etc/profile.d/redimo-nexus-browser.sh /etc/systemd/system/redimo-nexus.service.d/20-lan.conf /etc/systemd/system/redimo-nexus-provider-check.{timer,service} /etc/systemd/system/redimo-nexus-update.{timer,service} /etc/systemd/system/redimo-nexus-prepare{.socket,@.service} /etc/systemd/system/redimo-nexus-speech{.socket,.slice,@.service} /etc/systemd/system/redimo-nexus-owner-password{.socket,@.service} /etc/pam.d/redimo-nexus-owner; do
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
chat_packages=()
if [[ $lan_mode != off ]]; then chat_packages+=(pamtester); fi
if [[ -f install-groq-chat.sh ]]; then chat_packages+=(binutils); fi
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove --no-install-recommends git mariadb-server mariadb-backup mariadb-client python3-pymysql python3-cryptography python3-venv libseccomp2 openssh-server ca-certificates openssl iproute2 curl gnupg sudo acl util-linux bubblewrap gnome-keyring dbus-daemon libglib2.0-bin "${chat_packages[@]}"
systemctl enable --now mariadb.service
getent group nexus-owners >/dev/null || groupadd --system nexus-owners
getent passwd nexus-console >/dev/null || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --gid nexus-owners nexus-console
getent group nexus-update >/dev/null || groupadd --system nexus-update
# R6a.2: redimo-nexus.service and the Grok launcher name this group in SupplementaryGroups=; without it they do not start.
getent group nexus-grok-login >/dev/null || groupadd --system nexus-grok-login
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
chat_dirs=()
if [[ -f "$target/install-groq-chat.sh" ]]; then chat_dirs+=(/opt/redimo-nexus-groq-chat); fi
for directory in "$base/providers" /opt/redimo-nexus-claude /opt/redimo-nexus-qwen /opt/redimo-nexus-kimi /opt/redimo-nexus-groq "${chat_dirs[@]}"; do
    [[ ! -L $directory ]] || exit 1
    [[ -d $directory ]] || install -d -o root -g root -m 0755 "$directory"
    [[ $(stat -c %u "$directory") = 0 && $(( 8#$(stat -c %a "$directory") & 022 )) = 0 ]] || exit 1
done
# Unattended owner administration (sudo without a password, Claude Code without step confirmation)
# is an explicit installation choice; QA and agent accounts never receive it by default.
if [[ $owner_access = 1 ]]; then bash "$target/install-owner-access.sh" "$owner"; fi
if [[ $with_terminal = 1 ]]; then bash "$target/install-cockpit-terminal.sh"; fi
bash "$target/install-vault.sh"
bash "$target/install-antigravity.sh" --configure-host
echo "3/4  Databáza vlastníka"
socket=/run/mysqld/mysqld.sock
if [[ ! -f $state/db-ready ]]; then
    sh "$target/init-owner-db.sh" "$socket" nexus-console
    touch "$state/db-ready"
fi
sh "$target/bind-risk-owner.sh" "$socket"
runuser -u nexus-console -- /usr/bin/python3 -B -c 'import sys;sys.path.insert(0,sys.argv[1]);from maria_owner import OwnerStore;OwnerStore(sys.argv[2]).state()' "$target" "$socket"
bash "$target/install-task-core.sh" "$socket"
bash "$target/install-k9.sh" "$socket"
# The project "REDIMO Nexus", its system thread and their permanent binding exist from installation.
sh "$target/install-canonical-thread.sh" "$socket" "$state"
echo "4/4  Vektorové vyhľadávanie a prvý vstup"
bash "$target/install-vector.sh"
if [[ $dictation = 2 ]]; then bash "$target/install-dictation.sh" --enable
elif [[ $dictation = 1 ]]; then
    dictation_rc=0; bash "$target/install-dictation.sh" --enable || dictation_rc=$?
    if [[ $dictation_rc = 3 ]]; then echo "Nexus funguje ďalej bez diktovania."
    elif [[ $dictation_rc != 0 ]]; then
        echo "Slovenský prepis sa teraz nepodarilo pripraviť. Nexus funguje ďalej; prípravu ponúkne rozhovor po stlačení mikrofónu."
    fi
fi
install -m 0755 "$target/redimo-nexus-connect" "$connector"
# install-project-repository.sh validates the main and GitHub units together before installing them.
install -m 0644 "$target/redimo-nexus-prepare.socket" /etc/systemd/system/redimo-nexus-prepare.socket
install -m 0644 "$target/redimo-nexus-prepare-worker.service" /etc/systemd/system/redimo-nexus-prepare@.service
# P8 R6c (12. 12. 2026): the Slovak recognizer runs as its own minimal-rights unit, never as a child of the console.
install -m 0644 "$target/redimo-nexus-speech.socket" /etc/systemd/system/redimo-nexus-speech.socket
install -m 0644 "$target/redimo-nexus-speech.slice" /etc/systemd/system/redimo-nexus-speech.slice
install -m 0644 "$target/redimo-nexus-speech-worker.service" /etc/systemd/system/redimo-nexus-speech@.service
for name in service timer; do
    install -m 0644 "$target/redimo-nexus-update.$name" "/etc/systemd/system/redimo-nexus-update.$name"
    install -m 0644 "$target/redimo-nexus-audit-seal.$name" "/etc/systemd/system/redimo-nexus-audit-seal.$name"
done
config=/etc/redimo-nexus
[[ ! -L $config ]] || exit 1
[[ -d $config ]] || install -d -o root -g root -m 0755 "$config"
[[ $(stat -c %u "$config") = 0 && $(( 8#$(stat -c %a "$config") & 022 )) = 0 ]] || exit 1
bash "$target/install-project-repository.sh"
# Optional (B1): the local bridge launcher starts a manager's Claude Code under the owner's own account
# and its addressed-message worker under nxbridge-<id>; only the registrar account may change identity.
if [[ $with_bridge_launcher = 1 ]]; then
    [[ -n $owner && $owner != root ]] || { echo "Spúšťač mosta potrebuje vlastníka (sudo z jeho účtu)." >&2; exit 2; }
    bash "$target/bridge-accounts.sh" registrar
    # R6a.2: the Grok launcher runs as its own registrar account (Grok context and registration only).
    bash "$target/bridge-accounts.sh" grok-registrar
    if [[ ! -e $config/bridge-launcher.json ]]; then
        printf '{"holders":["%s"],"worker_uid_range":[61000,61999]}\n' "$owner" > "$config/bridge-launcher.json.new"
        chown root:root "$config/bridge-launcher.json.new"; chmod 0644 "$config/bridge-launcher.json.new"
        mv "$config/bridge-launcher.json.new" "$config/bridge-launcher.json"
    fi
    [[ ! -L $config/bridge-launcher.json && $(stat -c %u "$config/bridge-launcher.json") = 0 && $(( 8#$(stat -c %a "$config/bridge-launcher.json") & 022 )) = 0 ]] || exit 1
    install -m 0644 "$target/redimo-nexus-bridge-launcher.service" /etc/systemd/system/redimo-nexus-bridge-launcher.service
    install -m 0644 "$target/redimo-nexus-grok-bridge-launcher.service" /etc/systemd/system/redimo-nexus-grok-bridge-launcher.service
fi
for file in updates.json publisher-ed25519.pem; do
    if [[ -e $config/$file || -L $config/$file ]]; then
        [[ ! -L $config/$file && -f $config/$file && $(stat -c %u "$config/$file") = 0 && $(( 8#$(stat -c %a "$config/$file") & 022 )) = 0 ]] || exit 1
    elif [[ -f $target/$file ]]; then
        install -o root -g root -m 0644 "$target/$file" "$config/$file"
    fi
done
install -m 0755 "$target/nexus-pripojit" /usr/local/bin/nexus-pripojit
# nexus-most (the Claude Code profile command of Nexus managers) follows the current release.
if [[ -f $target/nexus-most ]]; then
    [[ ! -e /usr/local/bin/nexus-most || -L /usr/local/bin/nexus-most ]] || exit 1
    ln -sfn "$base/current/nexus-most" /usr/local/bin/nexus-most
fi
if [[ $lan_mode != off ]]; then
    install -o root -g root -m 0644 "$target/redimo-nexus-owner.pam" /etc/pam.d/redimo-nexus-owner
    install -o root -g root -m 0644 "$target/redimo-nexus-owner-password.socket" /etc/systemd/system/redimo-nexus-owner-password.socket
    install -o root -g root -m 0644 "$target/redimo-nexus-owner-password-worker.service" /etc/systemd/system/redimo-nexus-owner-password@.service
    lan_args=(install-defaults)
    if [[ -n $lan_interface ]]; then lan_args+=(--interface "$lan_interface"); fi
    python3 -B "$target/lan_tls_setup.py" "${lan_args[@]}"
    install -m 0644 "$target/nexus-browser-login.sh" /etc/profile.d/redimo-nexus-browser.sh
    install -d -m 0755 "$unit.d"
    install -m 0644 "$target/lan-tls.conf" "$unit.d/20-lan.conf"
elif [[ -e $config/lan.json ]]; then
    echo "Táto inštalácia už má nakonfigurovanú LAN. Nastavenie lokálneho vstupu musí vykonať správca." >&2
    exit 1
fi
systemctl daemon-reload
if [[ $lan_mode != off ]]; then
    systemctl enable --now redimo-nexus-owner-password.socket
    [[ -S /run/redimo-nexus-owner-password.sock ]] || exit 1
fi
# R7 P8 round 1: the dictation socket first. With an installed recognizer, a cold start and two recognitions go
# through the exact system unit before the console starts and holds its single connection.
systemctl enable --now redimo-nexus-speech.socket
if [[ -e /opt/redimo-nexus-speech/model/model.bin || -e /opt/redimo-nexus/providers/speech-sk/model/model.bin ]]; then
    runuser -u nexus-console -- python3 -B -I "$target/speech_worker.py" check /run/redimo-nexus-speech.sock | grep -q '"ready": true' ||
        echo "Diktovanie sa po inštalácii nepodarilo overiť. Nexus funguje ďalej; stav diktovania ukáže rozhovor."
fi
systemctl enable --now redimo-nexus-prepare.socket redimo-nexus.service redimo-nexus-update.timer redimo-nexus-audit-seal.timer
if [[ $with_bridge_launcher = 1 ]]; then
    systemctl enable --now redimo-nexus-bridge-launcher.service
    # The Grok launcher has nothing to serve until a Grok holder (provider "grok") is configured: it stays
    # installed and disabled until then (with no Grok holder it would stop with config_empty).
    if python3 -I -c 'import json,sys;h=json.load(open(sys.argv[1])).get("holders",[]);sys.exit(0 if any(isinstance(x,dict) and x.get("provider")=="grok" for x in h) else 1)' "$config/bridge-launcher.json"; then
        systemctl enable --now redimo-nexus-grok-bridge-launcher.service
    fi
fi
for unused in {1..20}; do [[ -S /run/redimo-nexus/owner.sock ]] && break; sleep .5; done
systemctl is-active --quiet redimo-nexus.service
[[ -S /run/redimo-nexus/owner.sock ]] || { echo "Služba nevytvorila súkromný vstup."; exit 1; }
# Verify the actual first page before announcing the installation to the owner.
console_url=http://127.0.0.1:18745
verify_first_page() (
    local check_dir route expected expected_size status risk_sha
    check_dir=$(mktemp -d /run/nexus-console-check.XXXXXXXX) || return 1
    trap 'rm -f -- "$check_dir/index.html" "$check_dir/body"; rmdir -- "$check_dir"' EXIT
    /usr/bin/python3 -IB "$target/console_assets.py" "$revision" >"$check_dir/index.html" || return 1
    risk_sha=$(sha256sum -- "$target/risk-screen.js") || return 1
    for route in / /risk-screen.js "/risk-screen.js?v=${risk_sha:0:12}"; do
        expected="$target/risk-screen.js"
        if [[ $route = / ]]; then expected="$check_dir/index.html"; fi
        expected_size=$(stat -c %s -- "$expected") || return 1
        [[ $expected_size -gt 0 ]] || return 1
        status=$(curl -q --noproxy '*' --fail --silent --show-error --max-time 8 \
                      --max-filesize "$expected_size" --output "$check_dir/body" --write-out '%{http_code}' "$console_url$route") || return 1
        [[ $status = 200 ]] && cmp -s -- "$check_dir/body" "$expected" || return 1
    done
)
if ! verify_first_page; then
    echo "Úvodná obrazovka nezodpovedá nainštalovanému vydaniu. Skontroluj službu redimo-nexus." >&2
    exit 1
fi
status=$(curl --noproxy '*' --silent --show-error --max-time 8 --output /dev/null --write-out '%{http_code}' "$console_url/consent")
[[ $status = 403 ]] || { echo "Súkromný vstup vlastníka neprešiel kontrolou." >&2; exit 1; }
# Use the same native package socket as the wizard. No account is created here.
provider_args=()
[[ $with_claude = 1 ]] || provider_args+=(--skip claude)
[[ $require_claude = 0 ]] || provider_args+=(--require claude)
for provider in meta qwen mistral grok kimi deepseek cerebras groq gemini; do
    flag=with_$provider
    [[ ${!flag} = 0 ]] || provider_args+=(--require "$provider")
done
for chat in "${with_chat[@]}"; do provider_args+=(--require "$chat"); done
provider_rc=0
bash "$target/provider-preparation.sh" "$provider_command" "${provider_args[@]}" || provider_rc=$?
if [[ $provider_rc != 0 && $provider_rc != 3 && $provider_rc != 4 ]]; then
    echo "Prehľad prípravy klientov sa nepodarilo vytvoriť." >&2
    exit "$provider_rc"
fi
/usr/bin/python3 -IB "$target/provider_bootstrap.py" summary
bash "$target/provider-preparation.sh" install-monitor
if [[ $provider_rc = 3 ]]; then
    echo "Príprava výslovne vyžiadanej aplikácie neprešla. Ostatné výsledky sú v prehľade." >&2
    exit 3
fi
if [[ $lan_mode != off ]]; then
    python3 -B "$target/lan_tls_setup.py" status
    echo "Na notebooku otvor Nexus. Inštalátor pre Windows ho otvorí automaticky. Pri inštalácii z konzoly vlož spojovací údaj uvedený vyššie do Open-Nexus.vbs."
    echo "Na čerstvej inštalácii zadaj v prehliadači meno $owner a svoje heslo Ubuntu. Ak tento účet používa iba kľúč, zvoľ v Nexuse možnosť párovania."
else
    echo "Lokálny vstup je pripravený. Na notebooku použi správcovský postup SSH z návodu."
fi
# The portal and its verified entry point remain usable when optional preparation is incomplete.
if [[ $provider_rc = 4 ]]; then
    echo "Portál je pripravený. Príprava poskytovateľov je neúplná (kód 4)." >&2
    exit 4
fi
