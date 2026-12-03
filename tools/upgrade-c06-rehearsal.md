# Rehearsal for a single-node release based on c06b8885

This procedure prepares a disk-isolated rehearsal. The existing upgrade command accepts two other release pairs and rejects this pair. Keep those pins and the owner's existing approval mechanism intact. A successful rehearsal does not authorize cutover.

## Inputs and preflight

1. Obtain the old and candidate release archives from their authenticated distribution channel. Verify the archive and internal manifest against the approved release record. Confirm the old installed slot matches its entire manifest. The test below accepts either a flat release ZIP or the corresponding Git foundation archive and checks each file against the pinned manifest. Its read-only candidate pin identifies a test fixture.
2. On Ubuntu verify the exact CPU requirements with the candidate's ubuntu_cpu.py and check libseccomp2, MariaDB version, packager limits, free space for both full disks, rollback journal and backup. Confirm all persistent VM and vault volumes can be preserved together. Separate or external writers require their own fencing and consistent restore plan. Keep the existing vault, recovery material, owner identity and access grants untouched.
3. Inventory the actual unit FragmentPath, DropInPaths, service user and permission restrictions, socket activation, enabled timers, in-flight work and runtime paths. Compare packaged units with the old and new manifests. The existing gate rejects the normal LAN drop-in. The compared releases have identical packaged service, socket, timer, configuration and LAN TLS implementation bytes. Re-check generated units (including the vector installer), published helpers, optional dictation runtime and its updated installation script separately. Preserve prior configuration. Do not run first-install setup, DB initialization or a provider/model installer as an upgrade. Obtain personal authorization for an optional component if needed.
4. Record nonsecret counts and identities/digests of decisions, migration attempts, ownership, projects and enrollment. Capture metadata without writing private content into logs. Stop all writers and I/O before a cold full-disk copy. Hold the original disk offline and immutable. Boot only the candidate copy, with independently enforced network and writer fencing. Keep application inputs, schedulers, external effects and provider dispatch closed during validation. Never attach both disks writable in one guest or start two real instances of one identity.
5. On the candidate check that every new table, view and procedure name is unoccupied before DDL. Unexpected objects or grants require review. Apply only the exact additive suffix of browser-first.sql and new project-import.sql from the verified release. Do not replay old initialization or recreate the enrollment row. Verify restrictive console grants and MariaDB/owner identity; compare original history and test candidate health before admission.
6. On any failure before admission, shut down the isolated candidate and verify it is stopped and disconnected before selecting the original complete disk set. Any uncertainty about writes, external effects, disk membership or fencing blocks automatic return. Keep admission durably marked before enabling writers. From that point a rollback to stale disk or writer is forbidden. Recovery must preserve every acknowledged write and use a separately reviewed path.
7. Recheck service health, startup across reboot, socket/timer activation, local and HTTPS access. A transient TLS certificate may rotate and temporary sessions may expire on reboot. Reacquire the current public TLS profile through the verified personal access path; the owner makes any pairing or consent decision. Never copy a token, temporary TLS private key or user's browser profile to simulate continuity.

## Isolated database regression

Run as root on test Linux with a MariaDB installation prefix and the two release archives. The program creates its own local database, launches it with networking disabled and accepts no existing socket or database path.

    python3 tools/test_c06_cold_upgrade.py OLD.zip CANDIDATE.zip --mariadb-prefix /path/to/mariadb/usr

The fixture is pinned to manifests efb45e87322f3836dc17390f2a89c1f53551d57feffb85d9bb3021f181097417 and dbf7168553bbba30553a6f2b4ee7a6b8a062edbea284deb4aec67e3f85faff26. The latter has 254 manifest entries plus SHA256SUMS. The existing upgrade parser caps ZIPs at 256 members. A future packaging change must be checked against the actual resulting archive.

It creates a consumed enrollment window, an accepted owner decision, a migration path selection and an answered migration attempt. It compares all row values after upgrading, injects a validation failure after each of the two DDL groups and exercises an automatic return to the original database copy for each failure. The test checks the new object names before DDL and after restoration. A real Unix socket console-role identity can read the permitted view and import a synthetic project, while MariaDB denies its direct access to both private base tables. No admission to a live writer is exercised.

For the subsequent Windows GUI and calendar release, select its schema explicitly.

    python3 tools/test_c06_cold_upgrade.py OLD.zip GUI-CANDIDATE.zip --gui-release --mariadb-prefix /path/to/mariadb/usr

This second fixture uses manifest `71cf088a7bad83effa554f8ecf7c1cf19cba2df77825bc18c6ae73bad038f9e4`. It restores the database after an injected failure in each of four schema groups. Validation includes the original consent, consumed browser enrollment and answered migration, the cluster claim fields and their triggers, and a subscription payment in the new calendar. Run the tests on disposable databases. A newer archive requires verification of its own manifest and schema changes.

## Required on a disposable VM before a live change

A full boot-disk rehearsal must still prove disk selection and fencing across power loss, complete OpenBao storage and its mounts, systemd units/drop-ins, optional component isolation, limits of the actual package, server-side rollback health and the owner's browser re-entry. The database test cannot verify the hypervisor's boot target, memory or external jobs. Do not declare the one-node upgrade available until the final signed pair, approved switching mechanism and these checks pass.
