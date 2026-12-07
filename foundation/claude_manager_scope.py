# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Personal CLI integration for an explicitly provisioned K1 manager login."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import uuid

SOCKET = '/run/mysqld/mysqld.sock'
PACKAGE = Path(__file__).resolve().parent


def account_pin(report):
    """Exact first-party account address and organization. A changed identity needs new enrollment."""
    try:
        email = report['email']
        if (not isinstance(email, str) or email != email.strip() or not 1 <= len(email) <= 254
                or email.count('@') != 1 or not all(email.split('@'))
                or not email.isprintable() or any(ch.isspace() for ch in email)):
            return None
        raw_org = report.get('orgId')
        if raw_org is None:
            if report.get('subscriptionType') not in ('pro','max'):
                return None
            org = ''
        else:
            org = str(uuid.UUID(raw_org))
            if org != raw_org:
                return None
        if (report.get('loggedIn') is not True or report.get('authMethod') != 'claude.ai'
                or report.get('apiProvider') != 'firstParty'
                or report.get('subscriptionType') not in ('pro', 'max', 'team', 'enterprise')):
            return None
        if report.get('loginExpiresAt') is not None:
            if datetime.fromisoformat(report['loginExpiresAt'].replace('Z', '+00:00')) <= datetime.now(timezone.utc):
                return None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return hashlib.sha256(('claude-terminal-v1\0' + email + '\0' + org).encode('utf-8')).hexdigest()


class OwnerChatScope(tuple):
    """The same four expected values, restricted to first-conversation operations."""


def read_scope(account_pin):
    """Only the calling OS login can resolve its current authorized Claude scope."""
    if not isinstance(account_pin, str) or not re.fullmatch('[0-9a-f]{64}', account_pin):
        return None
    if os.getuid() == 0 or os.getuid() != os.geteuid() or not (PACKAGE / 'nexus_mcp.py').is_file():
        return None
    try:
        import pymysql
    except ImportError:
        return None
    lease = str(uuid.uuid4())
    try:
        with pymysql.connect(unix_socket=SOCKET, user=pwd.getpwuid(os.getuid()).pw_name,
                             database='nexus', autocommit=True, connect_timeout=2,
                             read_timeout=2, write_timeout=2) as db, db.cursor() as cur:
            cur.execute('CALL mcp_terminal_resume_scope(%s,%s)', (lease, account_pin))
            rows = cur.fetchmany(2)
            if not rows:
                while cur.nextset():
                    pass
                cur.execute('CALL mcp_owner_chat_open(%s,%s,NULL)', (lease, account_pin))
                rows=cur.fetchmany(2)
                protocol=2
            else:
                protocol=1
            if len(rows) != 1 or len(rows[0]) != 4:
                return None
            version, thread, generation, epoch = rows[0]
            if (type(version) is not int or version != protocol or type(thread) is not int
                    or not 1 <= thread <= 4294967295 or type(epoch) is not int
                    or not 1 <= epoch <= 4294967295 or not isinstance(generation, str)
                    or str(uuid.UUID(generation)) != generation):
                return None
            values=(thread,generation,epoch,lease)
            return OwnerChatScope(values) if protocol==2 else values
    except (pymysql.MySQLError, KeyError, ValueError, OSError):
        return None


def confirm_account(connection_id, observed):
    """Holder-only confirmation of an administrator-nominated generation."""
    try:
        if str(uuid.UUID(connection_id)) != connection_id:
            return False
    except (ValueError,TypeError):
        return False
    if not isinstance(observed,str) or not re.fullmatch('[0-9a-f]{64}',observed):
        return False
    try:
        import pymysql
    except ImportError:
        return False
    try:
        with pymysql.connect(unix_socket=SOCKET, user=pwd.getpwuid(os.getuid()).pw_name,
                             database='nexus', autocommit=True, connect_timeout=2,
                             read_timeout=2, write_timeout=2) as db, db.cursor() as cur:
            cur.execute('CALL mcp_terminal_confirm(%s,%s)', (connection_id,observed))
            return cur.fetchall() == ((1,),)
    except (pymysql.MySQLError,KeyError,OSError):
        return False


def nominated_project():
    """Resolve at most one currently authorized place and project for this Unix login."""
    try:
        import pymysql
    except ImportError:
        return None
    try:
        with pymysql.connect(unix_socket=SOCKET, user=pwd.getpwuid(os.getuid()).pw_name, database='nexus',
                             autocommit=True, connect_timeout=2, read_timeout=2, write_timeout=2) as db, db.cursor() as cur:
            cur.execute('CALL mcp_terminal_offer()')
            rows = cur.fetchmany(2)
            if len(rows) == 1 and len(rows[0]) == 5:
                cid,thread,epoch,project,name = rows[0]
                if (str(uuid.UUID(cid)) == cid and all(type(n) is int and n>0 for n in (thread,epoch,project))
                        and isinstance(name,str) and name.isprintable() and len(name)<=180):
                    return cid,thread,epoch,project,name
    except (pymysql.MySQLError,KeyError,OSError,ValueError,TypeError):
        pass
    return None


def accept_nomination(offer, pin):
    try:
        import pymysql
    except ImportError:
        return False
    try:
        with pymysql.connect(unix_socket=SOCKET, user=pwd.getpwuid(os.getuid()).pw_name, database='nexus',
                             autocommit=True, connect_timeout=2, read_timeout=2, write_timeout=2) as db, db.cursor() as cur:
            cur.execute('CALL mcp_terminal_confirm_offer(%s,%s,%s,%s,%s)',(*offer[:4],pin))
            answer = cur.fetchone()
            while cur.nextset():
                pass
            return answer == (1,)
    except (pymysql.MySQLError,KeyError,OSError):
        return False


def arguments(scope):
    """Reuse K1's native stdio configuration. No K1 authority comes from these arguments."""
    import manager_mcp_config
    thread, generation, epoch, lease = scope
    config = manager_mcp_config.config(str(PACKAGE / 'nexus_mcp.py'), SOCKET)
    server = config['mcpServers']['nexus']
    # The server rechecks these expectations on attachment and its lease on every tool call.
    server['args'].extend(['--expect-thread', str(thread), '--expect-generation', generation,
                           '--expect-epoch', str(epoch)])
    server['args'].append('--terminal-account')
    if isinstance(scope,OwnerChatScope):
        server['args'].append('--owner-chat')
    # The lease (class T4) never enters argv: the configuration keeps the ${NEXUS_LEASE_SESSION}
    # placeholder of manager_mcp_config and the launcher passes the value in the process environment.
    return ['--strict-mcp-config', '--mcp-config', json.dumps(config, separators=(',', ':')),
            '--permission-mode', 'default']


def waiting_arguments(generation):
    """Fixed first-chat-only MCP for an already personally confirmed manager."""
    import manager_mcp_config
    config=manager_mcp_config.config(str(PACKAGE/'nexus_mcp.py'),SOCKET)
    server=config['mcpServers']['nexus']
    server.pop('env')
    server['args'].extend(['--terminal-account','--await-chat-generation',generation])
    return ['--strict-mcp-config','--mcp-config',json.dumps(config,separators=(',', ':')),
            '--permission-mode','default']


def environment(scope):
    """The lease for the application's process environment (see arguments)."""
    return {'NEXUS_LEASE_SESSION': scope[3]}
