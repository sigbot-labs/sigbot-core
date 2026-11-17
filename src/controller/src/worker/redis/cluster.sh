#!/bin/sh
# Orchestration only: Redis server and redis-cli own topology, slots and persistence.
set -eu
export REDISCLI_AUTH="${REDIS_PASSWORD:?Redis password is required}"
cli() { redis-cli --no-auth-warning -t 2 -h 127.0.0.1 -p 6379 "$@"; }
slots() { cli --raw cluster info | awk -F: '/^cluster_slots_assigned:/ {gsub("\r", "", $2); print $2}'; }
healthy() { cli --raw cluster info 2>/dev/null | grep -q '^cluster_state:ok'; }
recover() {
    # Empty nodes belong to the upstream/new-cluster bootstrap; never reset persisted state.
    assigned="$(slots 2>/dev/null || true)"
    [ "${assigned:-0}" -gt 0 ] || return 0
    peers="${REDIS_NODES:-}"
    if [ -z "$peers" ]; then
        peers="$(cli --raw cluster nodes | awk '$3 !~ /myself/ {split($2,a,","); if(a[2]!="") print a[2]}')"
    fi
    if [ -z "$peers" ] && [ -n "${POD_NAMESPACE:-}" ]; then
        count="$(cli --raw cluster info | awk -F: '/^cluster_known_nodes:/ {gsub("\r", "", $2); print $2}')"
        index=0
        while [ "$index" -lt "${count:-0}" ]; do
            peers="$peers ${HOSTNAME%-*}-${index}.${HOSTNAME%-*}-headless.${POD_NAMESPACE}.svc.${REDIS_CLUSTER_DOMAIN:-cluster.local}"
            index=$((index + 1))
        done
    fi
    for peer in $peers; do
        # CLIENT INFO resolves the stable hostname and reports its current socket IP.
        address="$(redis-cli --no-auth-warning -t 2 -h "$peer" -p 6379 --raw client info 2>/dev/null | tr ' ' '\n' | sed -n 's/^laddr=//p' || true)"
        [ -n "$address" ] || continue
        ip="$(printf '%s' "${address%:*}" | tr -d '[]')"
        cli cluster meet "$ip" 6379 >/dev/null 2>&1 || true
    done
}
if [ "${1:-recover}" = recover ]; then
    attempt=0
    until cli ping >/dev/null 2>&1; do
        attempt=$((attempt + 1)); [ "$attempt" -lt 60 ] || exit 1; sleep 1
    done
    recover
    exit 0
fi
[ "$1" = serve ] || exit 2
: "${REDIS_NODES:?Redis cluster seeds are required}"
mkdir -p /data
announce="${REDIS_ANNOUNCE_HOSTNAME:-$HOSTNAME}"
redis-server --dir /data --port 6379 --cluster-enabled yes \
    --cluster-config-file /data/nodes.conf --cluster-node-timeout 5000 \
    --cluster-announce-ip "$(hostname -i | awk '{print $1}')" \
    --cluster-announce-hostname "$announce" --cluster-preferred-endpoint-type hostname \
    --appendonly yes --requirepass "$REDIS_PASSWORD" --masterauth "$REDIS_PASSWORD" &
server_pid=$!
trap 'kill -TERM "$server_pid" 2>/dev/null || true; wait "$server_pid" || true' EXIT
trap 'exit 0' TERM INT
attempt=0
until cli ping >/dev/null 2>&1; do
    kill -0 "$server_pid"; attempt=$((attempt + 1)); [ "$attempt" -lt 60 ] || exit 1; sleep 1
done
if [ "${REDIS_CLUSTER_CREATOR:-no}" = yes ] && [ "$(slots)" -eq 0 ]; then
    endpoints=""
    existing=false
    for peer in $REDIS_NODES; do
        attempt=0
        until redis-cli --no-auth-warning -t 2 -h "$peer" -p 6379 ping 2>/dev/null | grep -q PONG; do
            attempt=$((attempt + 1)); [ "$attempt" -lt 120 ] || exit 1; sleep 1
        done
        assigned="$(redis-cli --no-auth-warning -t 2 -h "$peer" -p 6379 --raw cluster info | awk -F: '/^cluster_slots_assigned:/ {gsub("\r", "", $2); print $2}')"
        [ "${assigned:-0}" -eq 0 ] || existing=true
        endpoints="$endpoints $peer:6379"
    done
    if [ "$existing" = false ]; then
        # redis-cli performs the complete cluster creation workflow.
        redis-cli --no-auth-warning --cluster create $endpoints --cluster-replicas "${REDIS_CLUSTER_REPLICAS:-1}" --cluster-yes
    fi
fi
recover
attempt=0
until healthy; do
    recover; attempt=$((attempt + 1)); [ "$attempt" -lt 120 ] || exit 1; sleep 1
done
wait "$server_pid"
