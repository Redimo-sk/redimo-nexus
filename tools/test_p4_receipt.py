# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Stage unnumbered P4 SQL only inside an isolated disposable MariaDB test."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("maria_prefix", type=Path)
    parser.add_argument("--upgrade", action="store_true")
    args = parser.parse_args()
    if sys.platform != "linux" or os.getuid() != 0:
        parser.error("Use an isolated Ubuntu mount and network namespace as its root.")
    if os.readlink("/proc/self/ns/net") == os.readlink("/proc/1/ns/net"):
        parser.error("A private network namespace is required.")
    source = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        work.chmod(0o755)
        for directory in ("foundation","tools"):
            shutil.copytree(source/directory, work/directory, ignore=shutil.ignore_patterns("__pycache__"))
        foundation = work/"foundation"
        sql = "ceo-text-dlp.sql"
        payload = (work/"tools/pending-migrations"/sql).read_bytes()
        manifest = foundation/"schema-migrations.json"
        doc = json.loads(manifest.read_bytes())
        assert all(u["file"] != sql for u in doc["units"])
        next_test_id = "%04d" % (int(doc["units"][-1]["id"])+1)
        if args.upgrade:
            shutil.copytree(foundation,work/"previous")
        doc["units"].append(dict(id=next_test_id,file=sql,kind="expand",sha256=hashlib.sha256(payload).hexdigest(),
                                 rerunnable=True,rollback="Ephemeral QA schema register only."))
        (foundation/sql).write_bytes(payload)
        manifest.write_text(json.dumps(doc,indent=1)+"\n",encoding="utf-8")
        env = dict(os.environ,NEXUS_QA_CEO_DLP="focused")
        if args.upgrade:
            env["NEXUS_QA_P4_PREDECESSOR"] = str(work/"previous")
        command = [sys.executable,"-B",str(work/"tools/test_manager_public_pickup.py"),
                   str(args.maria_prefix.resolve()),"claude",str(foundation/"nexus_mcp.py")]
        subprocess.run(command,env=env,cwd=work,check=True)


if __name__ == "__main__":
    main()
