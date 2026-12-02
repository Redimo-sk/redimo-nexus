# SPDX-License-Identifier: AGPL-3.0-only
"""Check the CPU exposed to Ubuntu before installing the vector runtime."""
import platform
import sys
from pathlib import Path

REQUIRED = frozenset("cx16 lahf_lm popcnt pni ssse3 sse4_1 sse4_2".split())


def supports_vector_runtime(machine, cpuinfo):
    if machine not in ("x86_64", "amd64"):
        return False
    processors = []
    for record in cpuinfo.strip().split("\n\n"):
        fields = {}
        for line in record.splitlines():
            name, sep, value = line.partition(":")
            if sep:
                fields[name.strip()] = value.strip()
        if "processor" in fields:
            if not fields.get("flags"):
                raise ValueError("missing CPU flags")
            processors.append(set(fields["flags"].split()))
    if not processors:
        raise ValueError("missing CPU records")
    return all(REQUIRED <= flags for flags in processors)


def main():
    try:
        cpuinfo = Path("/proc/cpuinfo").read_text(encoding="ascii", errors="replace")
        supported = supports_vector_runtime(platform.machine().lower(), cpuinfo)
    except (OSError, ValueError):
        print("Ubuntu neposkytlo údaje na overenie procesora. Spusti kontrolu priamo v cieľovom Ubuntu.", file=sys.stderr)
        return 2
    if not supported:
        print("Vektorové vyhľadávanie v tomto vydaní potrebuje procesor x86-64-v2. "
              "Vo vypnutej VM v Proxmoxe otvor Hardvér → Procesory → Typ a vyber "
              "x86-64-v2-AES, ak ho hostiteľ podporuje. Spusť VM a zopakuj kontrolu. "
              "Pri inštalácii priamo na PC alebo notebook vyber kompatibilné zariadenie.", file=sys.stderr)
        return 42
    print("Procesor pre vektorové vyhľadávanie: OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
