#!/usr/bin/env bash
# Installs workload identities on the Core host (spec 019). It installs and starts the broker,
# which serves nothing until a container mounts its socket. The firewall changes behaviour the
# moment it loads, so it is a step of its own: run again with --enable-guard at the cutover.
#
#   sudo ./install.sh --config /path/to/workload-identity.json
#   sudo ./install.sh --enable-guard
#
# On a host that runs no workload (no container there needs AWS), the firewall alone:
#
#   sudo ./install.sh --no-workloads --enable-guard
#
# The configuration's "mode" (enforced or interim) chooses the firewall rules and whether the
# broker runs, so the two cannot disagree.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
lib=/usr/local/lib/projectdavid
etc=/etc/projectdavid
config=""
guard=false
workloads=true

while [ $# -gt 0 ]; do
  case "$1" in
    --config) config="$2"; shift 2 ;;
    --enable-guard) guard=true; shift ;;
    --no-workloads) workloads=false; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 2; }
$workloads || [ -z "$config" ] || { echo "--no-workloads takes no --config" >&2; exit 2; }
command -v nft >/dev/null || apt-get install -y nftables
! $workloads || /usr/bin/python3 -I -c 'import boto3' 2>/dev/null || apt-get install -y python3-boto3

install -d -m 0755 "$lib" "$etc"
install -m 0755 "$here/workload_broker.py" "$here/workload_preflight.py" "$lib/"
install -m 0644 "$here"/systemd/* /etc/systemd/system/
! $workloads ||
  install -m 0644 "$here/projectdavid-workload.tmpfiles.conf" /etc/tmpfiles.d/projectdavid-workload.conf
if [ -n "$config" ]; then
  /usr/bin/python3 -I "$lib/workload_broker.py" --config "$config" --check-config
  install -m 0600 "$config" "$etc/workload-identity.json"
fi
if $workloads; then
  [ -f "$etc/workload-identity.json" ] || { echo "no configuration yet: run with --config" >&2; exit 2; }
  /usr/bin/python3 -I "$lib/workload_broker.py" --config "$etc/workload-identity.json" --check-config
  mode="$(/usr/bin/python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["mode"])' "$etc/workload-identity.json")"
else
  [ ! -f "$etc/workload-identity.json" ] || { echo "this host has a workload configuration" >&2; exit 2; }
  mode=enforced
fi
case "$mode" in
  enforced) rules="$here/metadata-guard.nft" ;;
  interim) rules="$here/metadata-guard-interim.nft" ;;
esac
install -m 0644 "$rules" "$etc/metadata-guard.nft"
nft -c -f "$etc/metadata-guard.nft"

! $workloads || systemd-tmpfiles --create /etc/tmpfiles.d/projectdavid-workload.conf
systemctl daemon-reload
if ! $workloads; then
  : # no broker
elif [ "$mode" = enforced ]; then
  systemctl enable projectdavid-workload-broker.service
  # restart, not enable --now: a second run must load the new code and configuration.
  systemctl restart projectdavid-workload-broker.service
  systemctl is-active --quiet projectdavid-workload-broker.service ||
    { echo "the broker did not start: journalctl -u projectdavid-workload-broker" >&2; exit 1; }
else
  systemctl disable --now projectdavid-workload-broker.service 2>/dev/null || true
fi

if $guard; then
  systemctl enable projectdavid-metadata-guard.service projectdavid-metadata-guard-verify.timer
  # Never restart it: Docker requires it, so every container would restart with it.
  systemctl reload-or-restart projectdavid-metadata-guard.service
  systemctl start projectdavid-metadata-guard-verify.timer
  echo "metadata firewall loaded ($mode mode)"
else
  echo "installed; the metadata firewall is not loaded (--enable-guard at the cutover)"
fi
