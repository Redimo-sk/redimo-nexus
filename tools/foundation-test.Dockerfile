# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Throwaway Ubuntu 24.04 with the packages the installer uses. Tests run it without network.
FROM ubuntu:24.04
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    mariadb-server mariadb-client mariadb-backup python3 python3-pymysql python3-cryptography age ca-certificates \
    && rm -rf /var/lib/apt/lists/*
