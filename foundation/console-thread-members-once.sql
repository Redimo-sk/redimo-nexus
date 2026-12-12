-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 0091: owner_console_thread_members with the same columns and rows as 0087, but every helper view read once.
-- 0084 and 0087 repeated bridge_grok_launch in each branch (five times) and canonical_unique_manager twice; MariaDB
-- expands each repetition, so the definition grew from 37 to 212 opened tables and every view built on it (28) grew
-- with it. Here the four sources are one UNION ALL; per thread and provider a window counts the bridge launch rows
-- and marks a canonical nomination, which gives both the readiness bit and the fourth branch's two conditions.
-- Sources (kind): 0 setup member of an allowed thread (the first thread, or a project thread the provider manages),
-- 1 personal manager thread, 2 canonical nominated manager, 3 bridge launch row. Rows of kinds 0-2 are listed as
-- before (one row each); a launch row is listed only as before in 0087: alone for its pair, in an allowed canonical
-- thread (project_id NULL, not the first), active provider, and no canonical nomination for the same pair.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
    -- Every source's thread is NOT NULL; IFNULL only keeps that in the column type, which the window's derived
    -- table would otherwise report as nullable (0087: int(10) unsigned NOT NULL).
    SELECT IFNULL(w.thread_id,CAST(0 AS UNSIGNED)) AS thread_id,
           IF(w.kind=0 OR w.kind=3,p.provider_key,w.provider_key) AS provider_key,
           IF(w.kind=2,w.display_name,p.display_name) AS display_name,
           (w.kind=3 OR IF(w.kind=0,p.provider_key,w.provider_key) IN ('grok','codex')) AND w.launches=1
               AS grok_bridge_ready
    FROM (
        SELECT u.thread_id,u.provider_id,u.kind,u.provider_key,u.display_name,
               SUM(u.kind=3) OVER (PARTITION BY u.thread_id,u.provider_id) AS launches,
               MAX(u.kind=2) OVER (PARTITION BY u.thread_id,u.provider_id) AS nominated
        FROM (
            SELECT t.id AS thread_id,m.provider_id,0 AS kind,NULL AS provider_key,NULL AS display_name
            FROM owner_thread t
            JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
            JOIN owner_setup_members m ON m.start_revision=c.start_revision
            WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
                SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=m.provider_id
            )
         UNION ALL SELECT e.thread_id,p.id,1,e.provider_key,NULL
            FROM owner_manager_thread_live e JOIN provider p ON p.provider_key=e.provider_key
         UNION ALL SELECT n.thread,n.provider_id,2,n.provider_key,n.display_name
            FROM canonical_unique_manager n
         UNION ALL SELECT a.thread_id,a.provider_id,3,NULL,NULL
            FROM bridge_grok_launch a
        ) u
    ) w
    LEFT JOIN provider p ON p.id=w.provider_id
    LEFT JOIN owner_console_threads allowed ON allowed.id=w.thread_id
    LEFT JOIN owner_thread t ON t.id=w.thread_id
    WHERE (w.kind=0 AND allowed.id IS NOT NULL AND p.is_active=1)
       OR w.kind=1 OR w.kind=2
       OR (w.kind=3 AND w.launches=1 AND NOT w.nominated AND allowed.id IS NOT NULL AND p.is_active
           AND t.project_id IS NULL AND t.thread_key<>'first');
