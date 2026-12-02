# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
ui = false
audit "file" "nexus" {
  options {
    file_path = "/var/lib/redimo-nexus-vault/requests.audit"
    log_raw = "false"
  }
}
api_addr = "http://127.0.0.1:8200"
cluster_addr = "https://127.0.0.1:8201"
storage "raft" {
  path = "/var/lib/redimo-nexus-vault"
}
# Raft needs a native TCP cluster listener. systemd PrivateNetwork isolates this loopback.
listener "tcp" {
  address = "127.0.0.1:8200"
  cluster_address = "127.0.0.1:8201"
  tls_disable = true
}
listener "unix" {
  address = "/run/redimo-nexus-vault/bao.sock"
  tls_disable = true
  # UMask=0077 on the unit keeps this socket owner-only until explicit per-UID grants.
}
