# Local K9 credential for a standalone Nexus installation

Only an installation administrator with the existing local OpenBao owner authorization may provision a broker. Provision uses the product's Unix socket and encrypted systemd credential. Neither an Internet service nor a Redimo server participates. The existing owner still holds the unseal and recovery material. K9 cannot recover or unseal the vault.

## First installation

1. Confirm the local OpenBao belongs to this installation. Follow the local owner enrollment in VAULT.md. Keep the public cluster ID in the owner's independent recovery record. Confirm the Ubuntu installation can create a persistent systemd host key or use its available TPM. An ephemeral filesystem without supported encryption does not satisfy this requirement.
2. Run the normal registered installer. Before the schema is applied, `install-k9.sh <local-mariadb-socket> --units` prepares the accounts and service units. Complete the documented schema/update procedure. Initial full setup accepts no marker and no credential drop-in. A full setup with the credential missing leaves the broker awaiting provisioning.
3. The authorized administrator invokes `k9-admin.py provision --first` using the existing local owner input procedure. Keep the administration token out of command arguments, logs and shell history. It is consumed on stdin. The command writes only the encrypted broker document at `/etc/redimo-nexus/credentials/k9-broker-token.cred`. Its stdout contains the public cluster ID and a stored flag. An attempt to provision as an ordinary service user is refused. A second first provisioning is refused if the vault already holds a broker token. The evidence line on stderr comes as soon as the vault made the new token; if storing the encrypted document fails after that, the command says so and the provision is repeated with `--expect-cluster-id` and the cluster ID of that line.
4. Complete `install-k9.sh <local-mariadb-socket> --product` and check its systemd credential readback. When the broker is active, verify its health and run the project's authorized acceptance case. A provider account's secret or the owner's recovery shares must never be copied for this test.

## Existing historical external source

A normal install or update stops on the old `ecosystem` marker. The historical drop-in is retained solely to identify the installed input and restore it during a failed migration. Passing the former `--ecosystem` flag cannot activate it.

1. Schedule K9 maintenance with the existing operator. Keep the web TLS and terminal services in their own current configuration. Confirm the old marker and drop-in are the exact historical pair, and retain an independently restorable local configuration and owner recovery record. Record service status and nonsecret account counts. Drain the broker and all socket-activated work, and keep the affected units stopped throughout the switch.
2. Have the authorized owner supply the local encrypted broker document for the independently confirmed OpenBao cluster ID. The switch itself will neither create credentials nor rotate accounts. Before choosing to run `k9-admin.py provision --expect-cluster-id ID`, understand that a successful rotation revokes earlier broker tokens and their readers. A later disk or systemd failure cannot undo that revocation. Keep services stopped and plan local recovery. Do not rotate merely to find out which cluster this is. If safe local authorization or the previous configuration cannot be established, leave the current setup untouched.
3. Use the reviewed release under its normal root-owned installation path. Run `python3 -IB k9-product.py migrate --expect-cluster-id ID` as installation administrator. The single-writer check covers this tool and the installer. An isolated transient service uses the dedicated broker UID, systemd's encrypted credential loader and the local Unix socket to verify cluster, accessor, broker policy and renewal. It needs the broker's existing socket ACL. An unavailable ACL, sealed vault, inactive credential, wrong cluster or outstanding work stops migration before changing the marker. No application or workload is started. Renewal can extend the existing broker token lease.
4. When admission succeeds, the tool changes the drop-in, reloads systemd and reads back both credential properties. It writes the `product` marker only after those checks succeed. On a handled failure after the first configuration change it puts back both original values, then reloads and verifies the previous effective configuration. It does not restart K9 or access a former token. If rollback verification also fails, or the machine loses power, keep K9 closed and have the operator compare the exact marker, both released drop-ins and effective D-Bus configuration against the saved configuration before starting anything.
5. The ordinary product installer now checks the local mode and restarts the broker with the local source. Verify D-Bus, the broker's reconciliation result, authorized accounts and the original web login separately. Do not infer a provider delivery or a working TLS boot from this change.

Do not run `install-k9.sh --remove` on an installation that still carries the `ecosystem` marker. It removes the historical drop-in but keeps the marker, after which the installer stops on the marker and `k9-product.py migrate` refuses the missing drop-in. If that already happened, restore the saved drop-in before planning the migration.

## VM119 when the marker is absent

Recheck the current marker, drop-in, broker and activation sockets before the approved maintenance window. The earlier inspection found no marker and an inactive broker.

- With no marker **and no drop-in**, use the first-install path. Check for already existing broker tokens before selecting first issue versus an explicitly authorized rotation.
- With an exact product drop-in and no marker, explicit `--product` can verify and adopt it. The script refuses automatic adoption.
- With a historical or unrecognized drop-in and no marker, no credential mode may be inferred. Restore known configuration from the installation record under the existing operator's control before attempting migration. Do not manufacture a marker or discard the drop-in.

K9 does not touch TLS. The certificate and private key of the web and terminal listeners stay outside K9 and outside this migration; any TLS change is a separate change under its own procedure. Never export a private key.

## Scope of verification

The installer regression uses real local system account tools in a disposable root and substitutes the database and service manager. The OpenBao test uses a newly enrolled offline vault, a disposable systemd host encryption key, a real unprivileged broker UID and an emulated unit credential directory. Source-switch tests cover admission, committing the marker last, conflicting inputs and restoration after a manager failure. Test the actual transient systemd unit, rollback and health checks on the assembled release in its allocated maintenance environment before accepting installation on VM119.
