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

# The number of the last rule of DOCKER-USER that jumps into the chain. A jump usually matches
# something, a destination for one, and `-D DOCKER-USER -j CHAIN` deletes only one that matches
# nothing.
last_jump() {
  "$1" -S DOCKER-USER 2>/dev/null |
    awk -v chain="$chain" '$1 != "-A" { next }
      { rule++ }
      $(NF - 1) ~ /^-[jg]$/ && $NF == chain { found = rule }
      END { if (found) print found }'
}

for tool in iptables ip6tables; do
  command -v "$tool" >/dev/null || continue
  "$tool" -n -L "$chain" >/dev/null 2>&1 || continue
  while number=$(last_jump "$tool") && [ -n "$number" ]; do
    "$tool" -D DOCKER-USER "$number"
  done
  "$tool" -F "$chain"
  "$tool" -X "$chain"
  echo "$tool: removed $chain"
done
