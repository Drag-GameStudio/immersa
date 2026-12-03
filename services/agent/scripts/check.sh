#!/usr/bin/env bash
# check.sh — READ ONLY. Prints one JSON object. Runs on the server as the login user (root or sudo).
export LC_ALL=C
j() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr '\n\t' '  '; }
S() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo -n "$@" 2>/dev/null; fi; }
. /etc/os-release 2>/dev/null
os_id="${ID:-unknown}"; os_ver="${VERSION_ID:-}"; os_name="${PRETTY_NAME:-unknown}"
arch="$(uname -m)"
virt="$(systemd-detect-virt 2>/dev/null || echo unknown)"
cpus="$(nproc 2>/dev/null || echo 1)"
ram_mb="$(awk '/MemTotal/{printf "%d",$2/1024}' /proc/meminfo)"
ram_avail_mb="$(awk '/MemAvailable/{printf "%d",$2/1024}' /proc/meminfo)"
swap_mb="$(awk '/SwapTotal/{printf "%d",$2/1024}' /proc/meminfo)"
disk_free_gb="$(df -BG --output=avail / | tail -1 | tr -dc '0-9')"
disk_total_gb="$(df -BG --output=size / | tail -1 | tr -dc '0-9')"
inode_free_pct="$(df --output=ipcent / 2>/dev/null | tail -1 | tr -dc '0-9')"; inode_free_pct=$((100-${inode_free_pct:-0}))
if [ "$(id -u)" = 0 ]; then sudo_mode=root
elif sudo -n true 2>/dev/null; then sudo_mode=nopasswd
elif command -v sudo >/dev/null; then sudo_mode=password
else sudo_mode=none; fi
port_owner() { ss -ltnpH "( sport = :$1 )" 2>/dev/null | head -1 | sed -n 's/.*users:(("\([^"]*\)".*/\1/p'; }
p80_busy=false; p443_busy=false
ss -ltnH 2>/dev/null | awk '{print $4}' | grep -qE '[:.]80$' && p80_busy=true
ss -ltnH 2>/dev/null | awk '{print $4}' | grep -qE '[:.]443$' && p443_busy=true
p80_owner="$(S bash -c "$(declare -f port_owner); port_owner 80" 2>/dev/null)"; p443_owner="$(S bash -c "$(declare -f port_owner); port_owner 443" 2>/dev/null)"
docker_ver="$(docker --version 2>/dev/null | sed -n 's/Docker version \([^,]*\),.*/\1/p')"
docker_ok=false; [ -n "$docker_ver" ] && S docker info >/dev/null 2>&1 && docker_ok=true
platform_ver="$(cat /opt/platform/VERSION 2>/dev/null)"
net() { if command -v curl >/dev/null; then curl -s -m 8 -o /dev/null -w '%{http_code}' "$1" 2>/dev/null | grep -qE '^[1-5]' ; else timeout 8 bash -c "exec 3<>/dev/tcp/$2/443" 2>/dev/null; fi; }
net_dockerhub=false; net https://registry-1.docker.io/v2/ registry-1.docker.io && net_dockerhub=true
net_github=false; net https://github.com github.com && net_github=true
net_le=false; net https://acme-v02.api.letsencrypt.org/directory acme-v02.api.letsencrypt.org && net_le=true
dns_ok=false; getent hosts github.com >/dev/null 2>&1 && dns_ok=true
ntp="$(timedatectl show -p NTPSynchronized --value 2>/dev/null)"; [ -z "$ntp" ] && ntp=unknown
entropy="$(cat /proc/sys/kernel/random/entropy_avail 2>/dev/null || echo 0)"
fw="none"
if command -v ufw >/dev/null && S ufw status 2>/dev/null | grep -q "Status: active"; then fw=ufw
elif S iptables -S 2>/dev/null | grep -qE '^-A INPUT .*(REJECT|DROP)'; then fw=iptables-reject
elif command -v nft >/dev/null && S nft list ruleset 2>/dev/null | grep -q "chain input"; then fw=nftables; fi
fw_blocks_web=false
if [ "$fw" = iptables-reject ]; then S iptables -C INPUT -p tcp --dport 443 -j ACCEPT 2>/dev/null || fw_blocks_web=true; fi
cloud=""; [ -f /etc/oracle-cloud-agent/agent.yml ] || [ -d /var/lib/oracle-cloud-agent ] && cloud=oracle
grep -qi "amazon\|ec2" /sys/class/dmi/id/sys_vendor 2>/dev/null && cloud=aws
password_ssh="$(S sshd -T 2>/dev/null | awk '/^passwordauthentication/{print $2}')"; [ -z "$password_ssh" ] && password_ssh=unknown
root_login="$(S sshd -T 2>/dev/null | awk '/^permitrootlogin/{print $2}')"; [ -z "$root_login" ] && root_login=unknown
cat <<JSON
{"os_id":"$(j "$os_id")","os_version":"$(j "$os_ver")","os_name":"$(j "$os_name")","arch":"$arch","virt":"$(j "$virt")",
"cpus":$cpus,"ram_mb":${ram_mb:-0},"ram_avail_mb":${ram_avail_mb:-0},"swap_mb":${swap_mb:-0},"disk_free_gb":${disk_free_gb:-0},"disk_total_gb":${disk_total_gb:-0},"inode_free_pct":$inode_free_pct,
"sudo":"$sudo_mode","user":"$(id -un)","p80_busy":$p80_busy,"p443_busy":$p443_busy,"p80_owner":"$(j "$p80_owner")","p443_owner":"$(j "$p443_owner")",
"docker":"$(j "$docker_ver")","docker_ok":$docker_ok,"platform":"$(j "$platform_ver")",
"net_dockerhub":$net_dockerhub,"net_github":$net_github,"net_letsencrypt":$net_le,"dns":$dns_ok,"ntp":"$ntp","entropy":$entropy,
"firewall":"$fw","fw_blocks_web":$fw_blocks_web,"cloud":"$cloud","ssh_password_auth":"$password_ssh","ssh_root_login":"$root_login"}
JSON
