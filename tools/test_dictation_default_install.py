#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""The Slovak recognizer is installed with Nexus by default; --without-dictation leaves it out.

Owner's request of 8. 12.: dictation is installed and active from the first start. A failed download in the default
installation leaves Nexus installed (the chat then offers the preparation); an explicit --with-dictation still stops
on a failure. Runs the actual option parser and dispatch of setup-ubuntu.sh with a stand-in recognizer installer.
"""
import os
from pathlib import Path
import subprocess
import tempfile

FOUNDATION = Path(__file__).resolve().parents[1] / "foundation"
setup = (FOUNDATION / "setup-ubuntu.sh").read_text()
parser = setup[setup.index("lan_mode=auto"):setup.index("[[ $EUID = 0 && -n $owner")]
start = setup.index('if [[ $dictation = 2 ]]')
dispatch = setup[start:setup.index("\nfi\n", start) + 4]
with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "install-dictation.sh").write_text('echo "installer $*"; exit "$QA_RC"\n')
    for args, rc, called, ok in (([], 0, True, True), ([], 1, True, True), (["--local-only"], 0, True, True),
                                 (["--without-dictation"], 0, False, True), (["--with-dictation"], 0, True, True),
                                 (["--with-dictation"], 1, True, False)):
        result = subprocess.run(["bash", "-euo", "pipefail", "-c", parser + "\n" + dispatch + "\necho finished", "_", *args],
                                env=dict(os.environ, target=tmp, QA_RC=str(rc)), capture_output=True, text=True)
        assert ("installer --enable" in result.stdout) == called, (args, result.stdout)
        assert (result.returncode == 0 and "finished" in result.stdout) == ok, (args, rc, result.returncode, result.stdout)
        if called and rc and ok:
            assert "Nexus funguje ďalej" in result.stdout
print("PASS dictation installed by default, --without-dictation leaves it out, a failed default download keeps Nexus installed")
