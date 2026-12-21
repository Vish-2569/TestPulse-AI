#!/usr/bin/env bash
# For a fresh Ubuntu 24.04 EC2 instance. Run with sudo, not on a shared host.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

die() {
    echo "$1" >&2
    exit 1
}

[[ $EUID == 0 ]] || die 'Use sudo to run setup.'
# shellcheck source=/dev/null
. /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 ]] || die 'Expected Ubuntu 24.04.'
arch=$(dpkg --print-architecture)
[[ $arch == amd64 || $arch == arm64 ]] || die 'Expected amd64 or arm64.'
id ubuntu >/dev/null || die 'Missing ubuntu account.'
# Never enable the firewall over a nonstandard SSH port or without a port 22 listener.
if [[ -z ${SSH_CONNECTION:-} || ${SSH_CONNECTION##* } != 22 ]]; then
    die 'Cannot verify SSH on port 22. Use sudo --preserve-env=SSH_CONNECTION. No changes made.'
fi
[[ -n $(ss -H -ltn 'sport = :22') ]] || die 'No listener on SSH port 22. No changes made.'

echo 'Updating Ubuntu and enabling daily security upgrades...'
apt-get update
apt-get -y -o Dpkg::Options::=--force-confold upgrade
apt-get install -y ca-certificates curl git python3 ufw unattended-upgrades cron
cat >/etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
systemctl enable --now apt-daily.timer apt-daily-upgrade.timer cron

echo 'Checking firewall rules before enabling UFW...'
# Refuse to overwrite another administrator's rules, especially an SSH deny rule.
rules=$(ufw show added)
if grep '^ufw ' <<<"$rules" | grep -Ev '^ufw allow (22|80|443)/tcp$' >/dev/null; then
    die 'Unexpected UFW rules. Review them manually before continuing.'
fi
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw default deny incoming
ufw default allow outgoing
ufw --force enable
ufw status

echo 'Checking 2 GiB swap...'
swap=/swapfile
if [[ ! -e $swap ]]; then
    (umask 077; dd if=/dev/zero of="$swap" bs=1M count=2048 status=none conv=excl)
    mkswap "$swap" >/dev/null
fi
[[ -f $swap && ! -L $swap && $(stat -c %s "$swap") == 2147483648 ]] ||
    die 'Unexpected /swapfile. Review manually; it was not overwritten.'
chmod 600 "$swap"
if ! swapon --show=NAME --noheadings | grep -Fxq "$swap"; then
    swapon "$swap"
fi
if ! grep -Eq '^/swapfile[[:space:]]' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi

echo "Installing Docker Engine, Buildx and Compose for $arch from Docker's Ubuntu repository..."
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
cat >/etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: $arch
Signed-By: /etc/apt/keyrings/docker.asc
EOF
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
usermod -aG docker ubuntu
docker compose version
echo 'Done. Verify a second SSH login as ubuntu before closing this one. Docker group = root access.'
if [[ -e /var/run/reboot-required ]]; then
    echo 'A reboot is required to finish system updates.'
fi
