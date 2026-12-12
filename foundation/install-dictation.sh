#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Optional owner-approved local Slovak recognizer for Ubuntu Server 24.04.
set -euo pipefail
umask 022
src=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$src"
source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(uname -m) = x86_64 ]] || exit 1
[[ $EUID = 0 && ${1:-} = --enable ]] || {
    echo "Spusti sudo bash install-dictation.sh --enable pre miestny slovenský prepis (približne 2 GB)."; exit 2
}
# P8 R6c (12. 12. 2026): the recognizer keeps its model loaded (owner, 8. 12.), about 1.7 GiB and 2.1 GiB while it
# recognizes, besides Ubuntu, the database and the console. Below 6 GiB of RAM (a 6 GiB machine reports a little less)
# it is not installed, so it never drives the server into the out-of-memory killer. Exit 3: left out for memory.
ram=$(awk '/^MemTotal:/{print int($2/1024)}' "${NEXUS_DICTATION_MEMINFO:-/proc/meminfo}")
if (( ram < 5632 )); then
    echo "Diktovanie sa nezapne: server má $(( (ram + 512) / 1024 )) GiB RAM a miestny slovenský prepis potrebuje aspoň 6 GiB. Po pridaní pamäte spusti sudo bash /opt/redimo-nexus/current/install-dictation.sh --enable."
    exit 3
fi
shift
managed=0
if [[ $# = 1 && $1 = --managed ]]; then managed=1; shift; fi
# Offline cache is optional and provisioned by the administrator. The browser
# never chooses a package source. Both install modes enforce the release hashes.
cache=/var/cache/redimo-nexus/dictation
if [[ $managed = 1 && -d $cache ]]; then
    for dir in /var/cache/redimo-nexus "$cache" "$cache/wheels" "$cache/model"; do
        [[ -d $dir && ! -L $dir && $(stat -c %u "$dir") = 0 ]] || exit 1
        (( (8#$(stat -c %a "$dir") & 022) == 0 )) || exit 1
    done
    set -- --offline "$cache/wheels" "$cache/model"
fi
[[ $# = 0 || ( $# = 3 && $1 = --offline && -d $2 && -d $3 ) ]] || {
    echo "Voliteľná inštalácia bez siete: --enable --offline ABSOLÚTNA_CESTA_K_WHEELS ABSOLÚTNA_CESTA_K_MODELU"; exit 2
}
sha256sum --strict -c SHA256SUMS >/dev/null
legacy=/opt/redimo-nexus-speech
managed_root=/opt/redimo-nexus/providers/speech-sk
target=$legacy
if [[ $managed = 1 || -e $managed_root || -L $managed_root ]]; then target=$managed_root; fi
if [[ -e $legacy || -L $legacy ]]; then target=$legacy; fi
worker=/opt/redimo-nexus/current/speech_worker.py
if [[ $managed = 1 ]]; then
    [[ $(readlink -e /opt/redimo-nexus/current) = "$src" ]] || exit 1
    worker=$src/speech_worker.py
fi
[[ -r $worker ]] && id nexus-console >/dev/null || { echo "Najprv nainštaluj základ Nexus."; exit 1; }
install -d -m 0755 /opt/redimo-nexus/providers
exec 9>/opt/redimo-nexus/providers/.dictation-install.lock
flock -x 9
probe() {
    local reply
    # R7 P8 round 2: run as nobody without any group, like the worker's dynamic user: the whole chain (Python of the
    # venv and its libraries, packages, the worker, every model file) must be usable by "others".
    reply=$(setpriv --reuid=nobody --regid=nogroup --clear-groups -- env -i PATH=/usr/bin:/bin HF_HUB_OFFLINE=1 \
        TRANSFORMERS_OFFLINE=1 timeout 90 "$1/venv/bin/python" -I "$worker" probe "$1/model") || return 1
    if [[ $reply = '{"error": "low_memory"}' ]]; then
        echo "Server má teraz málo voľnej pamäte na overenie prepisu. Uvoľni pamäť a spusti sudo bash /opt/redimo-nexus/current/install-dictation.sh --enable znova."
        exit 3
    fi
    python3 -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1]).get("ready") is True else 1)' "$reply"
}
# R7 P8 round 1: the worker runs as a dynamic user without groups, so every directory of the recognizer (followed
# through links, also the Python of its venv) must be r-x and every file readable for everyone.
open_to_all() {
    local path dir
    # Directories r-x, files readable, executable files also executable for everyone (followed through links).
    [[ -z $(find -L "$1" \( \( -type d ! -perm -0005 \) -o \( ! -type d ! -perm -0004 \) -o \
        \( -type f -perm -0100 ! -perm -0001 \) \) -print -quit 2>&1) ]] || return 1
    # R7 P8 round 2: every directory above the recognizer and above every link target searchable by everyone.
    while IFS= read -r -d '' path; do
        dir=$path
        while [[ $dir != / ]]; do
            dir=$(dirname -- "$dir")
            (( (8#$(stat -Lc %a -- "$dir") & 1) == 1 )) || return 1
        done
    done < <(printf '%s\0' "$1"; find "$1" -type l -exec readlink -f -z -- {} \;)
}
# A cold start and two recognitions through the exact system unit. Only while the console does not hold the single
# connection; a running console checks a changed recognizer through the same unit itself.
through_unit() {
    systemctl is-active --quiet redimo-nexus-speech.socket || return 0
    systemctl is-active --quiet redimo-nexus.service && return 0
    runuser -u nexus-console -- python3 -B -I "$worker" check /run/redimo-nexus-speech.sock | grep -q '"ready": true'
}
unit_failed() {
    echo "Miestny prepis sa nepodarilo overiť cez jeho systémovú jednotku. Nexus funguje ďalej bez diktovania; ďalší krok musí posúdiť správca."
    exit 1
}
# Choose again inside the lock if a simultaneous manual installation finished.
if [[ -e $legacy || -L $legacy ]]; then target=$legacy
elif [[ -e $managed_root || -L $managed_root ]]; then target=$managed_root
fi
if [[ -e $target || -L $target ]]; then
    [[ -d $target && ! -L $target ]] && (cd "$target/model" && sha256sum --strict -c "$src/speech-model.sha256" >/dev/null) && probe "$target" && open_to_all "$target" || {
        echo "Existujúci modul sa nepodarilo overiť. Ďalšiu zmenu musí posúdiť správca."; exit 1
    }
    through_unit || unit_failed
    echo "Miestne diktovanie je pripravené."; exit 0
fi
stage=$(mktemp -d "$(dirname -- "$target")/.redimo-nexus-speech.XXXXXXXX")
trap 'if [[ -d $stage ]]; then rm -rf -- "$stage"; fi' EXIT
trap 'exit 1' TERM INT HUP
if [[ $# = 0 ]]; then
    if [[ $managed = 0 ]]; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove --no-install-recommends python3-venv libseccomp2 ca-certificates curl
    fi
    packages=(--index-url https://pypi.org/simple)
else
    python3 -c 'import ensurepip, pathlib, sys; sys.exit(0 if list(pathlib.Path("/usr/share/python-wheels").glob("pip-*.whl")) else 1)' >/dev/null 2>&1 || {
        echo "Pre inštaláciu bez siete najprv z lokálneho zdroja Ubuntu priprav python3-venv vrátane python3.12-venv a jeho závislostí."; exit 1
    }
    packages=(--no-index --find-links "$(realpath -- "$2")")
fi
python3 -m venv "$stage/venv"
"$stage/venv/bin/python" -m pip --isolated --disable-pip-version-check --no-input install \
    --no-cache-dir --only-binary=:all: --require-hashes --no-deps "${packages[@]}" -r "$src/speech-requirements.lock"
"$stage/venv/bin/python" -m pip --isolated check
mkdir "$stage/model"
base=https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo/resolve/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf
while read -r hash file; do
    case "$file" in config.json|model.bin|preprocessor_config.json|tokenizer.json|vocabulary.json) ;; *) exit 1 ;; esac
    if [[ $# = 0 ]]; then
        curl --fail --location --silent --show-error --proto '=https' --proto-redir '=https' --retry 2 --output "$stage/model/$file" "$base/$file"
    else
        install -m 0644 "$3/$file" "$stage/model/$file"
    fi
done < "$src/speech-model.sha256"
(cd "$stage/model" && sha256sum --strict -c "$src/speech-model.sha256" >/dev/null)
chmod 0755 "$stage"
probe "$stage"
open_to_all "$stage" || exit 1
if [[ $managed = 1 ]]; then [[ $(readlink -e /opt/redimo-nexus/current) = "$src" ]] || exit 1; fi
mv -Tn -- "$stage" "$target"
[[ ! -e $stage ]] || exit 1
through_unit || unit_failed
echo "Miestne diktovanie je pripravené. V prvom rozhovore klikni na mikrofón."
