-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 0084: restore the roster branches 0075 dropped by mistake. 0060 listed, besides the first thread and project
-- threads, the owner's personal manager threads (owner_manager_thread_live, mgr-* without project_id) and the
-- canonical nominated manager (canonical_unique_manager). 0075 rebuilt owner_console_thread_members from the
-- older shape to add grok_bridge_ready and lost both, so owner_post_addressed in a personal manager thread
-- answered recipient_unavailable. This keeps the 0075 column set and readiness bit and adds the two branches back.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
    SELECT t.id AS thread_id,p.provider_key,p.display_name,
           p.provider_key='grok' AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=t.id AND a.provider_id=p.id)=1 AS grok_bridge_ready
    FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    JOIN owner_setup_members m ON m.start_revision=c.start_revision
    JOIN provider p ON p.id=m.provider_id AND p.is_active=1
    WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
        SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=p.id
    )
 UNION ALL SELECT e.thread_id,e.provider_key,p.display_name,
           p.provider_key='grok' AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=e.thread_id AND a.provider_id=p.id)=1
    FROM owner_manager_thread_live e JOIN provider p ON p.provider_key=e.provider_key
 UNION ALL SELECT n.thread,n.provider_key,n.display_name,
           n.provider_key='grok' AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=n.thread AND a.provider_id=n.provider_id)=1
    FROM canonical_unique_manager n;
