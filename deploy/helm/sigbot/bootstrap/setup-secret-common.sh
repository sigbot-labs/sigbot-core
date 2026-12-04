#!/usr/bin/env bash
# Shared CLI, validation and Kubernetes mirroring for all Sigbot secret stores.
set -Eeuo pipefail

readonly BOOTSTRAP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SECRET_TEMPLATE="${BOOTSTRAP_DIR}/sigbot-secret.env.example"

SIGBOT_RELEASE="${SIGBOT_RELEASE:-sigbot}"
SIGBOT_NAMESPACE="${SIGBOT_NAMESPACE:-sigbot-system}"
SIGBOT_AUTHGUARD_NAMESPACE="${SIGBOT_AUTHGUARD_NAMESPACE:-}"
SIGBOT_SECRET_NAME="${SIGBOT_SECRET_NAME:-sigbot-runtime}"
SIGBOT_SECRET_FILE="${SIGBOT_SECRET_FILE:-${PWD}/sigbot-secrets.env}"
SIGBOT_WORKER_SECRET_FILE="${SIGBOT_WORKER_SECRET_FILE:-}"
SIGBOT_AUTHGUARD_SECRET_FILE="${SIGBOT_AUTHGUARD_SECRET_FILE:-}"
SIGBOT_EXTERNAL_AUTHGUARD=false
SIGBOT_SKIP_KUBERNETES_MIRROR="${SIGBOT_SKIP_KUBERNETES_MIRROR:-false}"
SIGBOT_DRY_RUN=false

log() { printf '%s\n' "[sigbot-bootstrap] $*" >&2; }
die() { log "error: $*"; exit 1; }
require_command() { command -v "$1" >/dev/null 2>&1 || die "required command is missing: $1"; }
need_value() { [[ $# -eq 2 && -n "$2" && "$2" != --* ]] || die "$1 requires a value"; }

print_common_options() {
  cat <<'EOF'
Common options:
  --release NAME                Helm release (default: sigbot).
  --namespace NAME              Platform namespace (default: sigbot-system).
  --authguard-namespace NAME    External IAM namespace (default: platform namespace).
  --secret-name NAME            Runtime Secret name (default: sigbot-runtime).
  --secret-file PATH            Filled Sigbot env-file.
  --worker-secret-file PATH     Optional controller worker credential env-file.
  --authguard-secret-file PATH  Required bundled Authguard credential env-file.
  --external-authguard          Use an independently managed Authguard deployment.
  --skip-kubernetes-mirror      Do not mirror local files to Kubernetes Secrets.
  --dry-run                     Validate and print intended targets only.
EOF
}

parse_common_args() {
  while (($#)); do
    case "$1" in
      --release) need_value "$1" "${2:-}"; SIGBOT_RELEASE="$2"; shift 2 ;;
      --namespace) need_value "$1" "${2:-}"; SIGBOT_NAMESPACE="$2"; shift 2 ;;
      --authguard-namespace) need_value "$1" "${2:-}"; SIGBOT_AUTHGUARD_NAMESPACE="$2"; shift 2 ;;
      --secret-name) need_value "$1" "${2:-}"; SIGBOT_SECRET_NAME="$2"; shift 2 ;;
      --secret-file) need_value "$1" "${2:-}"; SIGBOT_SECRET_FILE="$2"; shift 2 ;;
      --worker-secret-file) need_value "$1" "${2:-}"; SIGBOT_WORKER_SECRET_FILE="$2"; shift 2 ;;
      --authguard-secret-file) need_value "$1" "${2:-}"; SIGBOT_AUTHGUARD_SECRET_FILE="$2"; shift 2 ;;
      --external-authguard) SIGBOT_EXTERNAL_AUTHGUARD=true; shift ;;
      --skip-kubernetes-mirror) SIGBOT_SKIP_KUBERNETES_MIRROR=true; shift ;;
      --dry-run) SIGBOT_DRY_RUN=true; shift ;;
      -h|--help) print_common_options; exit 0 ;;
      *) die "unknown option: $1" ;;
    esac
  done
}

validate_env_file() {
  local path="$1"
  [[ -s "$path" ]] || die "secret file is missing or empty: $path; start with: cp ${SECRET_TEMPLATE} $path"
  grep -nE '^[[:space:]]*[^#].*=<[^>]+>' "$path" && die "replace every active placeholder in $path"
  local key value
  while IFS='=' read -r key value || [[ -n "$key" ]]; do
    [[ -z "$key" || "$key" == \#* ]] && continue
    [[ "$key" =~ ^[A-Z][A-Z0-9_]*$ && -n "$value" ]] || die "invalid key or empty value in $path"
  done <"$path"
  [[ "$(grep -Ev '^[[:space:]]*(#|$)' "$path" | cut -d= -f1 | sort | uniq -d | wc -l)" -eq 0 ]] \
    || die "duplicate secret keys in $path"
}

validate_secrets() {
  validate_env_file "$SIGBOT_SECRET_FILE"
  for key in POSTGRES_PASSWORD PGVECTOR_PASSWORD TIMESCALEDB_PASSWORD GRAFANA_ADMIN_USER GRAFANA_ADMIN_PASSWORD REDIS_PASSWORD ETCD_ROOT_PASSWORD MQTT_SIGNING_KEY MQTT_PASSWORD MINIO_ACCESS_KEY MINIO_SECRET_KEY; do
    grep -q "^${key}=" "$SIGBOT_SECRET_FILE" || die "required key is missing: $key"
  done
  [[ -z "$SIGBOT_WORKER_SECRET_FILE" ]] || validate_env_file "$SIGBOT_WORKER_SECRET_FILE"
  if [[ "$SIGBOT_EXTERNAL_AUTHGUARD" == false ]]; then
    [[ -n "$SIGBOT_AUTHGUARD_SECRET_FILE" ]] || die "bundled Authguard requires --authguard-secret-file; use --external-authguard only with authguard-middleware.enabled=false"
    [[ "${SIGBOT_AUTHGUARD_NAMESPACE:-$SIGBOT_NAMESPACE}" == "$SIGBOT_NAMESPACE" ]] || die "bundled Authguard uses the platform release namespace"
  fi
  if [[ -n "$SIGBOT_AUTHGUARD_SECRET_FILE" ]]; then
    validate_env_file "$SIGBOT_AUTHGUARD_SECRET_FILE"
    for key in AUTHGUARD__STORAGE__POSTGRES__PASSWORD AUTHGUARD__CACHE__REDIS__PASSWORD AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY AUTHGUARD__AUTHZ__API__TOKEN AUTHGUARD__AUTHN__TOKEN__PRIVATE_KEY_B64; do
      grep -q "^${key}=" "$SIGBOT_AUTHGUARD_SECRET_FILE" || die "required Authguard key is missing: $key"
    done
  fi
}

apply_secret() {
  local name="$1" path="$2" namespace="${3:-$SIGBOT_NAMESPACE}"
  kubectl -n "$namespace" create secret generic "$name" --from-env-file="$path" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
}

ensure_kubernetes_namespace() {
  local namespace="$1" existing
  existing="$(kubectl get namespace "$namespace" --ignore-not-found -o name)"
  [[ -n "$existing" ]] || kubectl create namespace "$namespace" >/dev/null
}

sync_kubernetes_secrets() {
  [[ "$SIGBOT_SKIP_KUBERNETES_MIRROR" == false ]] || { log "Kubernetes mirror skipped"; return; }
  if [[ "$SIGBOT_DRY_RUN" == true ]]; then
    log "would mirror runtime credentials to ${SIGBOT_NAMESPACE}/${SIGBOT_SECRET_NAME}"
    return
  fi
  require_command kubectl
  ensure_kubernetes_namespace "$SIGBOT_NAMESPACE"
  apply_secret "$SIGBOT_SECRET_NAME" "$SIGBOT_SECRET_FILE"
  # The upstream MinIO chart uses rootUser/rootPassword, independent of application env names.
  local minio_payload
  minio_payload="$(mktemp)"
  chmod 600 "$minio_payload"
  awk -F= '$1 == "MINIO_ACCESS_KEY" { print "rootUser=" substr($0,index($0,"=")+1) } $1 == "MINIO_SECRET_KEY" { print "rootPassword=" substr($0,index($0,"=")+1) }' "$SIGBOT_SECRET_FILE" > "$minio_payload"
  if [[ "$(wc -l < "$minio_payload")" -eq 2 ]]; then
    if ! apply_secret "${SIGBOT_SECRET_NAME}-minio" "$minio_payload"; then
      rm -f "$minio_payload"
      return 1
    fi
  fi
  rm -f "$minio_payload"
  local emqx_payload
  emqx_payload="$(mktemp)"
  chmod 600 "$emqx_payload"
  awk -F= '$1 == "MQTT_SIGNING_KEY" { print "EMQX_AUTHENTICATION__1__SECRET=" substr($0,index($0,"=")+1) } $1 == "ERL_AFLAGS" { print $0 }' "$SIGBOT_SECRET_FILE" > "$emqx_payload"
  if ! apply_secret "${SIGBOT_SECRET_NAME}-emqx" "$emqx_payload"; then
    rm -f "$emqx_payload"
    return 1
  fi
  rm -f "$emqx_payload"
  local timescale_payload
  timescale_payload="$(mktemp)"
  chmod 600 "$timescale_payload"
  awk -F= '$1 == "TIMESCALEDB_PASSWORD" { v=substr($0,index($0,"=")+1); print "PATRONI_SUPERUSER_PASSWORD=" v; print "PATRONI_REPLICATION_PASSWORD=" v; print "PATRONI_admin_PASSWORD=" v }' "$SIGBOT_SECRET_FILE" > "$timescale_payload"
  if ! apply_secret "${SIGBOT_SECRET_NAME}-timescaledb" "$timescale_payload"; then
    rm -f "$timescale_payload"
    return 1
  fi
  rm -f "$timescale_payload"
  [[ -z "$SIGBOT_WORKER_SECRET_FILE" ]] || apply_secret sigbot-workers "$SIGBOT_WORKER_SECRET_FILE"
  if [[ -n "$SIGBOT_AUTHGUARD_SECRET_FILE" ]]; then
    ensure_kubernetes_namespace "${SIGBOT_AUTHGUARD_NAMESPACE:-$SIGBOT_NAMESPACE}"
    apply_secret authguard-secrets "$SIGBOT_AUTHGUARD_SECRET_FILE" "${SIGBOT_AUTHGUARD_NAMESPACE:-$SIGBOT_NAMESPACE}"
  fi
  log "Kubernetes Secret mirror is ready"
}

write_values_file() {
  local path="$1" provider="$2" extra="${3:-}"
  [[ "$SIGBOT_DRY_RUN" == false ]] || { log "would write $path"; return; }
  umask 077
  printf 'secrets:\n  provider: %s\n  existingSecret: %s\n%s' "$provider" "$SIGBOT_SECRET_NAME" "$extra" >"$path"
  cat >>"$path" <<EOF
postgres:
  auth: {existingSecret: $SIGBOT_SECRET_NAME}
redis:
  existingSecret: $SIGBOT_SECRET_NAME
etcd:
  auth:
    rbac: {existingSecret: $SIGBOT_SECRET_NAME}
pgvector:
  auth: {existingSecret: $SIGBOT_SECRET_NAME}
timescaledb:
  secrets: {credentialsSecretName: ${SIGBOT_SECRET_NAME}-timescaledb}
minio:
  existingSecret: ${SIGBOT_SECRET_NAME}-minio
emqx:
  envFromSecret: ${SIGBOT_SECRET_NAME}-emqx
grafana:
  admin: {existingSecret: $SIGBOT_SECRET_NAME}
EOF
  log "wrote non-secret Helm values: $path"
}
