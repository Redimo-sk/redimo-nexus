#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run against a disposable, already populated MariaDB as the authorized console OS user."""
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "foundation"))
from maria_owner import OwnerStore
from onboarding import Onboarding
import manager_bootstrap


def main():
    owner = OwnerStore(sys.argv[1])
    service = Onboarding(owner)
    topics = service.start_topics()["topics"]
    expected = {"authority","quorum","recovery","db-first","first-node","pairing","isolation","billing",
                "projects","migration","operations","topology","knowledge"}
    assert {row["topic_key"] for row in topics} == expected
    assert len(topics) == len(expected)
    assert {row["kind"] for row in topics} == {"rule","available","partial","planned"}
    assert all(row["topic_revision"] >= 1 and row["guidance"] and row["title"] for row in topics)
    with owner.cursor() as cur:
        assert manager_bootstrap.read(cur)["digest"] == manager_bootstrap.DIGEST
    print("Validated 13 local chapters, actual console role and unchanged historical brief")


if __name__ == "__main__":
    main()
