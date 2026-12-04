# B2 â†’ Z7 single-node operator review

This companion is an operator input for independent review, outside both release ZIPs. Its only supported manifests are B2 `03cfdadb9564841664aa40630a8592ca5e91fc0436b625c13896fdcfa380923a` and Z7 `535ec3e2670a01a465b57d2a4c974a30e3f578de7be0a137b4c29b067d1e4bdf`. The Z7 ZIP SHA-256 is `001722619f371a04ef4477e2ccda84dc63a834e25d19776c8226a749b2a27896`.

Use only during the approved operator window. Keep the existing ingress fence while draining ordinary B2 Cockpit sessions, preparing the recovery point, updating and verifying the result. A disk-only host snapshot excludes process memory. Take the final recovery point before admission. Restoring it after new writes would discard those writes. The operator updates only the release and local terminal components. It never restores the DB.

The host must already have the enrolled personal owner, the Ubuntu tmux package, the private Cockpit units matching the release, a masked standard Cockpit socket and a working B2 HTTP health endpoint. The original owner via sudo or an authorized root operator runs this root-owned, separately hash-verified tool. A locally changed unit or active ordinary Cockpit service requires review. An open B2 shell can finish before the attempt. The application restart breaks its old ephemeral browser transports.

```sh
b2=03cfdadb9564841664aa40630a8592ca5e91fc0436b625c13896fdcfa380923a
z7=535ec3e2670a01a465b57d2a4c974a30e3f578de7be0a137b4c29b067d1e4bdf
python3 -IB /root/upgrade_b2_z7.py plan --archive /root/z7.zip --approve-manifest "$z7"
python3 -IB /root/upgrade_b2_z7.py apply --archive /root/z7.zip --approve-manifest "$z7"
```

The operator uses the verified, unchanged B2 installation's archive, lock, stage, switch and health functions. It verifies the absence of a database migration, the three exact new unit names, their definitions and the personal UID. It validates systemd's effective unit paths and private socket permissions and checks the metadata service as nexus-console. The old/new release trees stay intact. The durable journal uses the standard setup lock and pending path. Its private marker prevents an older generic recovery from interpreting the transition.

An interrupted operation leaves the pending journal. Resume with `python3 -IB /root/upgrade_b2_z7.py recover --approve-manifest "$b2"`. If the successful commit is already durable it verifies Z7 and removes the journal. Otherwise it restores B2. After a successful apply use `python3 -IB /root/upgrade_b2_z7.py rollback --approve-manifest "$b2"` for a deliberate return, with ingress closed and Cockpit transports drained. Confirm the local public `/source` manifest, private terminal socket status and real personal browser access before admission.

Rollback disables and removes the new control socket and removes its service and helper. If the personal tmux service is alive its matching unenabled template and running cgroup remain intact. Private tmux programs continue running on their own per-user socket. B2 cannot display those Z7 windows. Returning to the identical Z7 verifies the retained receipt, owner and bytes before reattaching. Workspace metadata and user project files remain intact. A newly created empty helper directory can also remain. This is a reversible application update with deliberate process preservation, not a byte-identical machine restore.

## Isolated acceptance

Run the five archive, failure and recovery tests with `python3 -IB tools/test_upgrade_b2_z7.py B2.zip Z7.zip`. Run the system integration fixture in a disposable Ubuntu 24.04 environment as root with `bash tools/test-upgrade-b2-z7-systemd.sh B2.zip Z7.zip /path/to/systemd-nspawn`. It boots a private-network systemd namespace, stages the two real archives and uses the released personal units with Ubuntu tmux. A synthetic source/authorization HTTP service isolates this operating-system test from live accounts and databases. The test verifies a real pane PID across B2 â†’ Z7 â†’ B2 â†’ Z7 and confirms the control socket disappears on return and reappears after reenrollment.
