#!/usr/bin/env bash
# Removes a temporary iptables chain that denied containers the metadata service, once the
# persistent firewall of spec 019 is loaded and passes its check. The chain's name is the one
# argument; the chain is unhooked from DOCKER-USER, emptied and deleted.
set -euo pipefail

chain="${1:?usage: retire-temporary-rules.sh CHAIN}"
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 2; }
case "$chain" in
  DOCKER*|INPUT|OUTPUT|FORWARD|PREROUTING|POSTROUTING|""|*[!A-Za-z0-9_-]*)
    echo "not a temporary chain: $chain" >&2; exit 2 ;;
esac
/usr/bin/python3 -I /usr/local/lib/projectdavid/workload_preflight.py --guard-only
systemctl is-enabled --quiet projectdavid-metadata-guard.service
for tool in iptables ip6tables; do
  command -v "$tool" >/dev/null || continue
  "$tool" -n -L "$chain" >/dev/null 2>&1 || continue
  while "$tool" -C DOCKER-USER -j "$chain" 2>/dev/null; do "$tool" -D DOCKER-USER -j "$chain"; done
  "$tool" -F "$chain"
  "$tool" -X "$chain"
  echo "$tool: removed $chain"
done
