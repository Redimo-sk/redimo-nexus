#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# From the repository root in an isolated Ubuntu fixture. The original source files are read-only.
set -euo pipefail
export REGISTRAR_TEST_DIR
REGISTRAR_TEST_DIR=$(mktemp -d)
trap 'rm -rf -- "$REGISTRAR_TEST_DIR"' EXIT
python3 - "$REGISTRAR_TEST_DIR" <<'PY'
from pathlib import Path
import sys
out=Path(sys.argv[1])
s=Path('tools/test-manager-bootstrap.sh').read_text()
marker='mount --bind "$D/passwd" /etc/passwd'
assert s.count(marker)==1
s=s.replace(marker,"printf '%s\\n' 'nx-test-other:x:48126:65534:fixture:/nonexistent:/usr/sbin/nologin' 'nx-test-holder:x:48127:65534:fixture:/nonexistent:/usr/sbin/nologin' 'nexus-bridge-registrar:x:48128:65534:fixture:/nonexistent:/usr/sbin/nologin' >> \"$D/passwd\"\n"+marker)
marker='    db < tools/pending-migrations/addressed-message-bridge.sql'
if s.count(marker)==1:
    s=s.replace(marker,'''    export FIXTURE_SOCKET="$D/db.sock"
    db < tools/pending-migrations/addressed-message-bridge.sql
    db < tools/pending-migrations/local-bridge-registrar.sql
    db < "$REGISTRAR_TEST_DIR/registered.sql"
    python3 -B tools/test_local_bridge_registrar.py setup
    exit 0''')
    # Adapt the predecessor's private worker SQL in the isolated fixture.
    base=Path('tools/pending-migrations/addressed-message-bridge.sql').read_text()
    base=base[base.index('DELIMITER //'):]
    for old,new in (('g.login_name=BINARY mcp_socket_login()','g.login_name=BINARY bridge_local_holder(g.session_id,g.connection_id,g.thread_id,g.project_id)'),
                    ('t.lease_login=BINARY USER()', "t.lease_login=BINARY CONCAT(g.login_name,'@localhost')")):
        assert base.count(old)==1,old
        base=base.replace(old,new)
    (out/'registered.sql').write_text('USE nexus;\n'+base)
else:
    # Scoped acceptance on the independently packaged 682e72d worker contract; no test stubs.
    marker='    # Simulate the independently owned registrar only in this isolated DB.'
    assert s.count(marker)==1
    s=s.replace(marker,'''    export FIXTURE_SOCKET="$D/db.sock"
    db < tools/pending-migrations/local-bridge-registrar.sql
    python3 -B tools/test_local_bridge_registrar.py setup
    exit 0
'''+marker)
(out/'fixture.sh').write_text(s)
PY
bash "$REGISTRAR_TEST_DIR/fixture.sh" addressed-message-bridge
