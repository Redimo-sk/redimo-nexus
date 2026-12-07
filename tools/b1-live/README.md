# B1 live boundary test of the local bridge launcher

Runs in a disposable container (root only inside it) on the test workshop, never on a production host.
`run.sh` adds the registrar, a holder, a foreign account and one nxbridge worker, writes the root-owned
configuration and starts `neg.py` as `nexus-bridge-registrar` with only CAP_SETUID, CAP_SETGID and
CAP_SETPCAP and no new privileges, exactly as `redimo-nexus-bridge-launcher.service`.

Checked (architect's requirement 2(d)): setuid/setresuid/setgid to 0 and to a foreign id give EPERM,
adding a group gives EPERM, setgroups([]) is allowed, holder and worker identities are allowed, the x32
setuid call is killed; holder and worker children have the program's pid, uid/gid 4x, no groups,
NoNewPrivs and CapInh/CapPrm/CapEff/CapBnd/CapAmb all zero, only LANG and PATH; stop() ends them;
children end when the launcher dies; root and foreign ids are refused by spawn; SO_PEERCRED accepts only
the configured holder (worker, foreign account and root are denied).

Example (skusky-01): `docker run --rm --network none --security-opt seccomp=unconfined
-v SRC:/src:ro -v tools/b1-live:/qa:ro -v /usr/bin/setpriv:/usr/bin/setpriv:ro IMAGE bash /qa/run.sh`
where SRC holds the foundation files of the tested commit and SRC/COMMIT its id.
