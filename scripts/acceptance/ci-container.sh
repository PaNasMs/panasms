#!/bin/sh
set -eu

dpkg-deb --extract /candidate.deb /
useradd --create-home --shell /bin/sh --groups sudo acceptance
useradd --create-home --shell /bin/sh member
mkdir -p /etc/panasms
printf '{"member":{"uid":%s,"panel":true}}\n' "$(id -u member)" > /etc/panasms/accounts.json
chpasswd < /run/acceptance-credentials
mkdir -p /var/lib/panasms-agent /var/lib/panasms
export PANASMS_ALLOWED_USERS=acceptance,member
/usr/lib/panasms/panasms-agent -socket /run/agent.sock -peer-uid 0 -peer-gid 0 &
exec /usr/lib/panasms/panasms-core -listen 0.0.0.0:18080 -allow-http \
    -agent /run/agent.sock -db /var/lib/panasms/state.db
