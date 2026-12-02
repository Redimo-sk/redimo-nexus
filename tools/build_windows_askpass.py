# SPDX-License-Identifier: AGPL-3.0-only
"""Rebuild the reviewed Windows SSH dialog in an x64 MSVC developer prompt."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from check_distribution import INVENTORY, public_inventory

SOURCE = Path(__file__).resolve().parents[1] / "foundation" / "NexusSshAskpass.cpp"


def main():
    if os.environ.get("VSCMD_ARG_TGT_ARCH") != "x64":
        raise SystemExit("Run in an x64 Native Tools Command Prompt for Visual Studio.")
    executable = SOURCE.with_suffix(".exe")
    digest = public_inventory(INVENTORY.read_text(encoding="ascii"))[executable.name]
    with tempfile.TemporaryDirectory() as output:
        subprocess.run(["cl", "/nologo", "/std:c++17", "/utf-8", "/EHsc", "/MT", "/O2",
                        "/W4", "/WX", "/DUNICODE", "/D_UNICODE", str(SOURCE),
                        "/Fe:" + executable.name, "/link", "/subsystem:windows", "/DYNAMICBASE",
                        "/NXCOMPAT", "/DEPENDENTLOADFLAG:0x800", "/Brepro"], cwd=output, check=True)
        built = (Path(output) / executable.name).read_bytes()
    if hashlib.sha256(built).hexdigest() != digest or built != executable.read_bytes():
        raise SystemExit("Rebuild differs from the reviewed Windows SSH dialog.")
    print(f"{executable.name}  {digest}")


if __name__ == "__main__":
    main()
