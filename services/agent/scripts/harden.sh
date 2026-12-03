#!/usr/bin/env bash
# harden.sh — disable password login and root login over SSH. Run ONLY after key login of the deploy user was verified.
set -e
[ "$(id -u)" = 0 ] || exit 1
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' > /etc/ssh/sshd_config.d/00-platform.conf
sshd -t && (systemctl reload ssh 2>/dev/null || systemctl reload sshd)
echo '{"status":"ok","msg":"Password and root login are off"}'
