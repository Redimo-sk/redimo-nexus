-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 2001242: owner_console_thread_members with the same rows and columns, but a smaller expansion. After 0084 and 0087
-- the view referenced bridge_grok_launch six times (a correlated COUNT per union branch plus the bridge branch and
-- its own COUNT) and canonical_unique_manager twice; MariaDB opens every table of every reference, so a whole-schema
-- LOCK TABLES (mariadb-dump --opt) grew mariadbd by +6.8 GB on R6c2 and ordinary readers opened 700-1200 tables.
-- Here each of them is read once: the member branches (m: setup and project managers, live manager threads;
-- c: canonical managers) and the grouped holder-bridge pairs (b) form one derived table, and window functions over
-- (thread, provider) give each row the bridge count (the readiness flag) and whether a canonical manager exists (the
-- bridge branch is kept only without one; as in 0087 its readiness flag is always 1). Rows, columns, their order,
-- types and values are those of 0087;
-- k9_xai_slot_issue (0095) still reads it FOR UPDATE. Only the view is replaced: no table, row or grant changes and
-- nothing is removed (No-Delete).
USE nexus;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
SELECT w.thread_id,w.provider_key,w.display_name,
       CASE WHEN w.src='b' THEN 1
            ELSE w.provider_key IN ('grok','codex') AND COALESCE(w.bridge_rows,0)=1 END AS grok_bridge_ready
FROM (
    SELECT u.thread_id,u.provider_key,u.display_name,u.src,u.n,u.eligible,
           MAX(CASE WHEN u.src='b' THEN u.n END) OVER (PARTITION BY u.thread_id,u.provider_id) AS bridge_rows,
           COUNT(CASE WHEN u.src='c' THEN 1 END) OVER (PARTITION BY u.thread_id,u.provider_id) AS canonical
    FROM (
        SELECT t.id AS thread_id,p.id AS provider_id,p.provider_key,p.display_name,'m' AS src,NULL AS n,1 AS eligible
        FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
        JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
        JOIN owner_setup_members m ON m.start_revision=c.start_revision
        JOIN provider p ON p.id=m.provider_id AND p.is_active=1
        WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
            SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=p.id
        )
        UNION ALL SELECT e.thread_id,p.id,e.provider_key,p.display_name,'m',NULL,1
        FROM owner_manager_thread_live e JOIN provider p ON p.provider_key=e.provider_key
        UNION ALL SELECT n.thread,n.provider_id,n.provider_key,n.display_name,'c',NULL,1
        FROM canonical_unique_manager n
        UNION ALL SELECT g.thread_id,g.provider_id,p.provider_key,p.display_name,'b',g.n,
               t.id IS NOT NULL AND allowed.id IS NOT NULL AND p.is_active
        FROM (SELECT a.thread_id,a.provider_id,COUNT(*) AS n FROM bridge_grok_launch a
              GROUP BY a.thread_id,a.provider_id) g
        LEFT JOIN owner_thread t ON t.id=g.thread_id AND t.project_id IS NULL AND t.thread_key<>'first'
        LEFT JOIN owner_console_threads allowed ON allowed.id=t.id
        LEFT JOIN provider p ON p.id=g.provider_id
    ) u
) w
WHERE w.src<>'b' OR (w.eligible AND w.n=1 AND w.canonical=0);
