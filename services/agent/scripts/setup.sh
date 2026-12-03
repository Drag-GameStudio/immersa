#!/usr/bin/env bash
# setup.sh — idempotent server setup. Runs as root (or via sudo -n). Prints JSON progress lines.
# Env: DEPLOY_USER PUBKEY SSH_PORT CADDY_IMAGE PLATFORM_VERSION
set -uo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
TOTAL=6; U="${DEPLOY_USER:-deploy}"; SSHP="${SSH_PORT:-22}"; ST=/opt/platform/state
j() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr '\n\t' '  '; }
say() { printf '{"step":%s,"total":%s,"status":"%s","msg":"%s"}\n' "$1" "$TOTAL" "$2" "$(j "$3")"; }
die() { say "$1" error "$2"; exit 1; }
[ "$(id -u)" = 0 ] || die 0 "must run as root"
. /etc/os-release; case "$ID" in ubuntu|debian) ;; *) die 0 "unsupported OS: $ID";; esac
mkdir -p "$ST" /opt/platform
done_() { [ -f "$ST/$1.done" ]; }
mark() { date -u +%FT%TZ > "$ST/$1.done"; }
APT() { apt-get -y -o Dpkg::Options::=--force-confold -o Dpkg::Options::=--force-confdef "$@" </dev/null >/tmp/platform-apt.log 2>&1; }

# 1. system
say 1 running "System: packages, time (UTC), swap"
if ! done_ s1_pkgs; then
  APT update && APT install ca-certificates curl gnupg ufw fail2ban unattended-upgrades chrony || die 1 "apt failed: $(tail -3 /tmp/platform-apt.log)"
  mark s1_pkgs
fi
timedatectl set-timezone UTC 2>/dev/null || true
systemctl enable --now chrony >/dev/null 2>&1 || true
RAM=$(awk '/MemTotal/{printf "%d",$2/1024}' /proc/meminfo); SW=$RAM; [ "$SW" -gt 4096 ] && SW=4096
if [ "$(awk '/SwapTotal/{print $2}' /proc/meminfo)" = 0 ]; then
  fallocate -l "${SW}M" /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count="$SW" status=none
  chmod 600 /swapfile; mkswap /swapfile >/dev/null; swapon /swapfile; grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
printf 'vm.swappiness=20\nnet.core.somaxconn=1024\nnet.ipv4.tcp_tw_reuse=1\nfs.inotify.max_user_watches=262144\n' > /etc/sysctl.d/99-platform.conf; sysctl --system >/dev/null 2>&1
say 1 ok "System ready (swap ${SW} MB)"

# 2. deploy user
say 2 running "User $U with sudo and your SSH key"
id "$U" >/dev/null 2>&1 || useradd -m -s /bin/bash "$U" || die 2 "cannot create user $U"
echo "$U ALL=(ALL) NOPASSWD:ALL" > "/etc/sudoers.d/90-$U"; chmod 440 "/etc/sudoers.d/90-$U"
install -d -m 700 -o "$U" -g "$U" "/home/$U/.ssh" || die 2 "cannot create /home/$U/.ssh"
[ -n "${PUBKEY:-}" ] && { grep -qF "$PUBKEY" "/home/$U/.ssh/authorized_keys" 2>/dev/null || echo "$PUBKEY" >> "/home/$U/.ssh/authorized_keys"; }
chown "$U:$U" "/home/$U/.ssh/authorized_keys" && chmod 600 "/home/$U/.ssh/authorized_keys" || die 2 "cannot write the SSH key for $U"
[ -z "${PUBKEY:-}" ] || grep -qF "$PUBKEY" "/home/$U/.ssh/authorized_keys" || die 2 "the SSH key was not installed for $U"
say 2 ok "User $U ready"

# 3. firewall, fail2ban, security updates
say 3 running "Firewall (22, 80, 443), fail2ban, security updates"
if iptables -S INPUT 2>/dev/null | grep -qE '^-A INPUT .*(REJECT|DROP)' && ! ufw status 2>/dev/null | grep -q "Status: active"; then
  for p in "$SSHP" 80 443; do iptables -C INPUT -p tcp --dport "$p" -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p tcp --dport "$p" -j ACCEPT; done
  iptables -C INPUT -p udp --dport 443 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p udp --dport 443 -j ACCEPT
  (command -v netfilter-persistent >/dev/null || APT install iptables-persistent) ; netfilter-persistent save >/dev/null 2>&1 || true
else
  ufw allow "$SSHP"/tcp >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; ufw allow 443/udp >/dev/null
  ufw status | grep -q "Status: active" || ufw --force enable >/dev/null
fi
mkdir -p /etc/fail2ban/jail.d; printf '[sshd]\nenabled = true\nport = %s\nmaxretry = 5\nbantime = 1h\n' "$SSHP" > /etc/fail2ban/jail.d/platform.local || die 3 "cannot configure fail2ban"; systemctl enable --now fail2ban >/dev/null 2>&1; systemctl restart fail2ban >/dev/null 2>&1
printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' > /etc/apt/apt.conf.d/20auto-upgrades
say 3 ok "Firewall and protection on"

# 4. Docker
say 4 running "Docker Engine + Compose"
if ! done_ s4_docker || ! docker info >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc || die 4 "cannot reach download.docker.com"
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$ID $VERSION_CODENAME stable" > /etc/apt/sources.list.d/docker.list
  APT update && APT install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin || die 4 "Docker install failed: $(tail -3 /tmp/platform-apt.log)"
  mark s4_docker
fi
mkdir -p /etc/docker
[ -f /etc/docker/daemon.json ] || printf '{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"},"live-restore":true}\n' > /etc/docker/daemon.json
systemctl enable --now docker >/dev/null 2>&1; systemctl reload docker >/dev/null 2>&1 || true
usermod -aG docker "$U"
docker info >/dev/null 2>&1 || die 4 "Docker does not start"
say 4 ok "Docker $(docker --version | sed -n 's/Docker version \([^,]*\),.*/\1/p')"

# 5. platform: shared Caddy (HTTPS) that routes apps by domain
say 5 running "Platform: Caddy with automatic HTTPS"
IMG="${CADDY_IMAGE:-caddy:2.11.7-alpine}"
H="/home/$U"; mkdir -p "$H/vrsb-edge/sites" "$H/apps"
# :80 answers right away (443 starts listening only when the first app site with a host name exists)
grep -q '^:80' "$H/vrsb-edge/Caddyfile" 2>/dev/null || printf ':80 {\n\trespond "Immersa server is ready" 200\n}\nimport sites/*\n' > "$H/vrsb-edge/Caddyfile"
chown -R "$U:$U" "$H/vrsb-edge" "$H/apps"
ln -sfn "$H/vrsb-edge" /opt/platform/caddy
if ! docker ps -a --format '{{.Names}}' | grep -qx vrsb-edge; then
  for p in 80 443; do ss -ltn "( sport = :$p )" 2>/dev/null | grep -q LISTEN && die 5 "port $p is used by another program ($(ss -ltnpH "( sport = :$p )" | sed -n 's/.*(("\([^"]*\)".*/\1/p' | head -1)). Stop it first."; done
  docker run -d --name vrsb-edge --restart unless-stopped --network host -v "$H/vrsb-edge:/etc/caddy" -v caddy_data:/data "$IMG" >/dev/null || die 5 "cannot start Caddy"
else
  docker inspect -f '{{.Config.Image}}' vrsb-edge | grep -qx "$IMG" || { docker rm -f vrsb-edge >/dev/null; docker run -d --name vrsb-edge --restart unless-stopped --network host -v "$H/vrsb-edge:/etc/caddy" -v caddy_data:/data "$IMG" >/dev/null; }
  docker start vrsb-edge >/dev/null 2>&1 || true
  docker restart vrsb-edge >/dev/null 2>&1 || true  # picks up the Caddyfile
fi
say 5 ok "Caddy $IMG running"

# 6. self-check
say 6 running "Final check"
sleep 3
docker ps --format '{{.Names}}' | grep -qx vrsb-edge || die 6 "Caddy is not running: $(docker logs --tail 5 vrsb-edge 2>&1)"
(ss -ltn "( sport = :80 )" | grep -q LISTEN) || die 6 "Caddy does not listen on port 80: $(docker logs --tail 5 vrsb-edge 2>&1)"
echo "${PLATFORM_VERSION:-1}" > /opt/platform/VERSION; touch /var/lib/vrsb-ready
say 6 ok "Server is ready (platform v$(cat /opt/platform/VERSION))"
