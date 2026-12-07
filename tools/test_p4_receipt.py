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
    parser.add_argument("--predecessor", type=Path, help="Verified 0056 foundation source for testing from an older checkout")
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
        manifest = foundation/"schema-migrations.json"
        doc = json.loads(manifest.read_bytes())
        # Load the exact approved predecessor unit without rewriting its historical bytes.
        revision="c15b8b3a58302d7c4f86cc93ce29923282fb8dc9"
        def previous_blob(file):
            if args.predecessor:
                return (args.predecessor/file).read_bytes()
            return subprocess.check_output(["git","-C",str(source),"show",revision+":foundation/"+file])
        if doc["units"][-1]["id"]=="0055":
            prior=json.loads(previous_blob("schema-migrations.json"))["units"][-1]
            assert prior["id"]=="0056" and prior["sha256"]=="aa5426bed78a55b32703216b02bc5863e30bc92c63b41cf5c6be7aa4da753622"
            raw=previous_blob(prior["file"])
            assert hashlib.sha256(raw).hexdigest()==prior["sha256"]
            (foundation/prior["file"]).write_bytes(raw)
            doc["units"].append(prior)
        assert doc["units"][-1]["id"]=="0056"
        manifest.write_text(json.dumps(doc,indent=1)+"\n",encoding="utf-8")
        if args.upgrade:
            shutil.copytree(foundation,work/"previous")
        unit=json.loads((work/"tools/pending-migrations/p4-0057.json").read_bytes())
        payload=(work/"tools/pending-migrations"/unit["file"]).read_bytes()
        assert unit["id"]=="0057" and hashlib.sha256(payload).hexdigest()==unit["sha256"]
        (foundation/unit["file"]).write_bytes(payload)
        doc["units"].append(unit)
        manifest.write_text(json.dumps(doc,indent=1)+"\n",encoding="utf-8")
        env = dict(os.environ,NEXUS_QA_CEO_DLP="focused",NEXUS_QA_P4_SYNTHETIC_OTHERS="1")
        if args.upgrade:
            env["NEXUS_QA_P4_PREDECESSOR"] = str(work/"previous")
        command = [sys.executable,"-B",str(work/"tools/test_manager_public_pickup.py"),
                   str(args.maria_prefix.resolve()),"claude",str(foundation/"nexus_mcp.py")]
        subprocess.run(command,env=env,cwd=work,check=True)


if __name__ == "__main__":
    main()
