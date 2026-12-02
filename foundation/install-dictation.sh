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
shift
[[ $# = 0 || ( $# = 3 && $1 = --offline && -d $2 && -d $3 ) ]] || {
    echo "Voliteľná inštalácia bez siete: --enable --offline ABSOLÚTNA_CESTA_K_WHEELS ABSOLÚTNA_CESTA_K_MODELU"; exit 2
}
sha256sum --strict -c SHA256SUMS >/dev/null
target=/opt/redimo-nexus-speech
worker=/opt/redimo-nexus/current/speech_worker.py
[[ -r $worker ]] && id nexus-console >/dev/null || { echo "Najprv nainštaluj základ Nexus."; exit 1; }
exec 9>/run/lock/redimo-nexus-speech.lock
flock -x 9
probe() {
    runuser -u nexus-console -- env HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
        timeout 90 "$1/venv/bin/python" -I "$worker" probe "$1/model" | \
        python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("ready") is True else 1)'
}
if [[ -e $target || -L $target ]]; then
    [[ -d $target && ! -L $target ]] && (cd "$target/model" && sha256sum --strict -c "$src/speech-model.sha256" >/dev/null) && probe "$target" || {
        echo "Existujúci modul sa nepodarilo overiť. Ďalšiu zmenu musí posúdiť správca."; exit 1
    }
    echo "Miestne diktovanie je pripravené."; exit 0
fi
stage=$(mktemp -d /opt/.redimo-nexus-speech.XXXXXXXX)
trap 'if [[ -d $stage ]]; then rm -rf -- "$stage"; fi' EXIT
if [[ $# = 0 ]]; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove --no-install-recommends python3-venv libseccomp2 ca-certificates curl
    packages=(--index-url https://pypi.org/simple)
else
    python3 -c 'import ensurepip, pathlib, sys; sys.exit(0 if list(pathlib.Path("/usr/share/python-wheels").glob("pip-*.whl")) else 1)' >/dev/null 2>&1 || {
        echo "Pre inštaláciu bez siete najprv z lokálneho zdroja Ubuntu priprav python3-venv vrátane python3.12-venv a jeho závislostí."; exit 1
    }
    packages=(--no-index --find-links "$(realpath -- "$2")")
fi
python3 -m venv "$stage/venv"
"$stage/venv/bin/python" -m pip --isolated --disable-pip-version-check --no-input install \
    --only-binary=:all: --require-hashes --no-deps "${packages[@]}" -r "$src/speech-requirements.lock"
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
mv -T -- "$stage" "$target"
echo "Miestne diktovanie je pripravené. V prvom rozhovore klikni na mikrofón."
