#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance fixture only. Works solely with a throwaway private Secret Service and synthetic data."""
import json
import os
import subprocess as sp
import sys
if os.getenv("HOME")!="/profile" or os.getenv("DBUS_SESSION_BUS_ADDRESS")!="unix:path=/session/bus":sys.exit(70)
tool="/usr/bin/secret-tool"; attrs=["nexus-agy-case","synthetic"]
args=sys.argv[1:]
if args==["--version"]:
    print("1.5.26")
elif args[:2]==["acp","--login"]:
    print("SYNTHETIC OWNER CONFIRM",flush=True)
    if input()!="QA-SELECT":sys.exit(71)
    sys.exit(sp.run([tool,"store","--label=Nexus QA",*attrs],input=b"synthetic-only",stdout=sp.DEVNULL,stderr=sp.DEVNULL).returncode)
elif args==["usage","--json"]:
    # This fixture probes only its own marker, never a provider credential.
    if sp.run([tool,"lookup",*attrs],stdout=sp.DEVNULL,stderr=sp.DEVNULL).returncode:sys.exit(1)
    print(json.dumps({"status":"SUCCESS","response":"synthetic quota result"}))
elif args[:1]==["--log-file"]:
    print("SYNTHETIC LOGOUT PROMPT",flush=True)
    if input()!="/logout":sys.exit(72)
    sys.exit(sp.run([tool,"clear",*attrs],stdout=sp.DEVNULL,stderr=sp.DEVNULL).returncode)
else:sys.exit(73)
