#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Check default Claude preparation, recovery and hard errors without network access."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

FOUNDATION = Path(__file__).resolve().parents[1] / "foundation"


def inside():
    assert os.geteuid() == 0
    assert os.stat("/proc/self/ns/mnt").st_ino != os.stat("/proc/1/ns/mnt").st_ino
    subprocess.run(["mount", "--make-rprivate", "/"], check=True)
    subprocess.run(["mount", "-t", "tmpfs", "none", "/opt"], check=True)
    # Exercise the actual option parser and dispatch statements without Ubuntu package changes.
    setup = (FOUNDATION / "setup-ubuntu.sh").read_text()
    parser = setup[setup.index("lan_mode=auto"):setup.index("[[ $EUID = 0 && -n $owner")]
    dispatch = setup[setup.index("provider_args=()"):setup.index("provider_rc=0")]
    assert '"$target/provider-preparation.sh" "$provider_command" "${provider_args[@]}"' in setup
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp)
        shim = target / "install-claude-native.sh"
        env = dict(os.environ, target=tmp)
        for args, expected in (([], "prepare"), (["--without-claude"], "prepare --skip claude"),
                               (["--with-claude"], "prepare --require claude"), (["--local-only"], "prepare"),
                               (["--providers-check-only"], "check"),
                               (["--with-groq-chat","--with-claude","--without-claude"],"prepare --skip claude --require groq-chat")):
            result = subprocess.check_output(["bash", "-ec", parser + "\n" + dispatch +
                                             '\nprintf "%s " "$provider_command" "${provider_args[@]}"', "_", *args],
                                             env=env, text=True)
            assert result.strip() == expected, (args,result)
        curl = target / "curl"
        curl.write_text('#!/bin/sh\nprintf "%s" "$QA_HTTP"\nexit "$QA_RC"\n')
        curl.chmod(0o755)
        env["PATH"] = tmp + ":" + os.environ["PATH"]
        for code, http, defer, success in ((22,"503",True,True),(28,"000",True,True),
                                           (22,"404",True,False),(60,"000",True,False),
                                           (22,"503",False,False),(0,"200",True,False)):
            result = subprocess.run(["bash", str(FOUNDATION / shim.name)] +
                                    (["--defer-temporary-download"] if defer else []),
                                    env=dict(env, QA_RC=str(code), QA_HTTP=http), capture_output=True)
            assert (result.returncode == 0) == success, (code,http,defer)
            assert not Path("/opt/redimo-nexus-claude/claude").exists()
            if success:
                assert "sprievodcovi" in result.stderr.decode()
    print("PASS setup preparation defaults, opt-out and explicit package requirements; signed Claude installer rejects invalid TLS, missing releases and invalid signing material.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        inside()
    else:
        subprocess.run(["unshare", "--mount", "--net", "--fork", sys.executable, "-B",
                        __file__, "--inside"], check=True)
