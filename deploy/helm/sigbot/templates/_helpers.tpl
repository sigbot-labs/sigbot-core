{{/*
Expand the name of the chart.
*/}}
{{- define "sigbot.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
*/}}
{{- define "sigbot.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "sigbot.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "sigbot.labels" -}}
helm.sh/chart: {{ include "sigbot.chart" . }}
{{ include "sigbot.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: sigbot
{{- end }}

{{/*
Selector labels
*/}}
{{- define "sigbot.selectorLabels" -}}
app.kubernetes.io/name: {{ include "sigbot.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
Create the name of the service account to use
*/}}
{{- define "sigbot.serviceAccountName" -}}
{{- if .Values.sigbot.controller.serviceAccount.create }}
{{- default (include "sigbot.fullname" .) .Values.sigbot.controller.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.sigbot.controller.serviceAccount.name }}
{{- end }}
{{- end }}

{{/* All Sigbot images share registry/tag/digest handling and CN registry enforcement. */}}
{{- define "sigbot.image" -}}
{{- $image := .image -}}
{{- $repository := $image.repository -}}
{{- if $image.registry -}}
{{- $repository = printf "%s/%s" $image.registry $repository -}}
{{- end -}}
{{- if eq (default "global" .root.Values.global.imageSource) "aliyun" -}}
{{- if not (hasSuffix ".aliyuncs.com" (first (splitList "/" $repository))) -}}
{{- fail "IMAGE_SOURCE=aliyun requires aliyuncs.com images; render use-cases/marketpulse-autonomy-quantification/util/images.py --format helm" -}}
{{- end -}}
{{- end -}}
{{- if $image.digest -}}
{{- printf "%s@%s" $repository $image.digest -}}
{{- else -}}
{{- printf "%s:%s" $repository (default .root.Chart.AppVersion $image.tag) -}}
{{- end -}}
{{- end -}}

{{/* Operator middleware defaults use the same CN-aware image catalog as platform dependencies. */}}
{{- define "sigbot.tenantMiddlewareEnvironment" -}}
{{- range $name := list "postgres" "redis" "pgvector" "timescaledb" "emqx" }}
{{- $item := index $.Values.sigbot.controller.middleware $name }}
- {name: {{ printf "SIGBOT__SERVICES__PLATFORM__CONTROLLER__MIDDLEWARE__%s__IMAGE" (upper $name) }}, value: {{ $item.image | quote }}}
- {name: {{ printf "SIGBOT__SERVICES__PLATFORM__CONTROLLER__MIDDLEWARE__%s__RESOURCES__CPU_MILLIS" (upper $name) }}, value: {{ $item.resources.cpu_millis | quote }}}
- {name: {{ printf "SIGBOT__SERVICES__PLATFORM__CONTROLLER__MIDDLEWARE__%s__RESOURCES__MEMORY_MB" (upper $name) }}, value: {{ $item.resources.memory_mb | quote }}}
- {name: {{ printf "SIGBOT__SERVICES__PLATFORM__CONTROLLER__MIDDLEWARE__%s__RESOURCES__STORAGE_GB" (upper $name) }}, value: {{ $item.resources.storage_gb | quote }}}
{{- end }}
{{- end -}}

{{/* Only API adapters validate direct contexts signed by Authguard. */}}
{{- define "sigbot.authguardEnvironment" -}}
- {name: SIGBOT__AUTHGUARD__ENABLED, value: {{ .Values.authguard.integration.enabled | quote }}}
{{- if .Values.authguard.integration.enabled }}
- {name: SIGBOT__AUTHGUARD__APPLICATION_ID, value: {{ required "authguard.integration.applicationId is required" .Values.authguard.integration.applicationId | quote }}}
- {name: SIGBOT__AUTHGUARD__SERVICE, value: {{ .Values.authguard.integration.applicationId | quote }}}
- {name: SIGBOT__AUTHGUARD__OAUTH__ISSUER, value: {{ .Values.authguard.integration.issuer | quote }}}
- {name: SIGBOT__AUTHGUARD__OAUTH__DISCOVERY_URL, value: {{ printf "%s/.well-known/openid-configuration" .Values.authguard.integration.issuer | quote }}}
- {name: SIGBOT__AUTHGUARD__SERVICE_ENV, value: {{ required "authguard.integration.environment is required" .Values.authguard.integration.environment | quote }}}
- name: AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.secrets.existingSecret }}
      key: AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY
- name: AUTHGUARD__SDK__AUTHZ__TOKEN_PUBLIC_KEY_BASE64
  valueFrom:
    secretKeyRef:
      name: {{ .Values.secrets.existingSecret }}
      key: AUTHGUARD__SDK__AUTHZ__TOKEN_PUBLIC_KEY_BASE64
{{- else if .Values.sigbot.api.standalone.tokenSecretName }}
{{- $local := .Values.sigbot.api.standalone }}
- {name: SIGBOT__AUTHGUARD__SERVICE_TENANT_ID, value: {{ required "sigbot.api.standalone.tenantId is required" $local.tenantId | quote }}}
- {name: SIGBOT__AUTHGUARD__SERVICE_ENV, value: {{ required "sigbot.api.standalone.environment is required" $local.environment | quote }}}
- {name: SIGBOT__AUTHGUARD__SERVICE_PRINCIPAL_ID, value: {{ required "sigbot.api.standalone.principalId is required" $local.principalId | quote }}}
- name: SIGBOT_STANDALONE_TOKEN
  valueFrom:
    secretKeyRef:
      name: {{ $local.tokenSecretName }}
      key: SIGBOT_STANDALONE_TOKEN
{{- end }}
{{- end -}}

{{/* Map the one runtime Secret into the typed central configuration. */}}
{{- define "sigbot.secretEnvironment" -}}
- name: SIGBOT__STORAGE__POSTGRES__PASSWORD
  valueFrom:
    secretKeyRef: {name: {{ default .Values.secrets.existingSecret .Values.postgres.auth.existingSecret }}, key: {{ .Values.postgres.auth.secretKeys.userPasswordKey }}}
- name: SIGBOT__LLM__VECDB__PG_VECTOR__PASSWORD
  valueFrom:
    secretKeyRef: {name: {{ .Values.secrets.existingSecret }}, key: PGVECTOR_PASSWORD}
- name: SIGBOT__CACHE__REDIS__PASSWORD
  valueFrom:
    secretKeyRef: {name: {{ default .Values.secrets.existingSecret .Values.redis.existingSecret }}, key: {{ .Values.redis.existingSecretPasswordKey }}}
{{- range $name := list "TIMESCALEDB_PASSWORD" "MQTT_PASSWORD" "MINIO_ACCESS_KEY" "MINIO_SECRET_KEY" }}
- name: {{ printf "SIGBOT__SECRETS__VALUES__%s" $name }}
  valueFrom:
    secretKeyRef: {name: {{ $.Values.secrets.existingSecret }}, key: {{ $name }}}
{{- end }}
{{- end -}}

{{/* Non-sensitive Helm overrides for the single typed Sigbot configuration. */}}
{{- define "sigbot.configEnvironment" -}}
- {name: SIGBOT_CFG_PATH, value: /etc/sigbot/sigbot.yaml}
{{- if .Values.sigbot.api.gateway.enabled }}
{{- $origin := required "sigbot.api.gateway.publicOrigin is required" .Values.sigbot.api.gateway.publicOrigin }}
{{- if not (hasPrefix "https://" $origin) }}
{{- fail "sigbot.api.gateway.publicOrigin must use HTTPS" }}
{{- end }}
- {name: SIGBOT__SERVICES__PLATFORM__API__INTERNAL__ENDPOINT, value: {{ $origin | quote }}}
{{- end }}
- {name: SIGBOT__SERVICES__PLATFORM__API__INTERNAL__NAMESPACE, value: {{ .Release.Namespace | quote }}}
- {name: SIGBOT__SERVICES__PLATFORM__CONTROLLER__WORKERS__NAMESPACE_PREFIX, value: {{ .Values.sigbot.controller.workerNamespacePrefix | quote }}}
- {name: SIGBOT__STORAGE__PROVIDER, value: Postgres}
{{- if .Values.middleware.postgres.enabled }}
- {name: SIGBOT__STORAGE__POSTGRES__URL, value: ""}
{{- end }}
- {name: SIGBOT__STORAGE__POSTGRES__HOST, value: {{ include "sigbot.postgresHost" . | quote }}}
- {name: SIGBOT__STORAGE__POSTGRES__PORT, value: {{ .Values.middleware.postgres.external.port | quote }}}
- {name: SIGBOT__STORAGE__POSTGRES__USERNAME, value: {{ .Values.postgres.auth.username | quote }}}
- {name: SIGBOT__STORAGE__POSTGRES__DATABASE, value: {{ .Values.postgres.auth.database | quote }}}
- {name: SIGBOT__SERVICES__COMPONENT__MESSAGER__PROVIDER, value: MQTT}
- {name: SIGBOT__SERVICES__COMPONENT__MESSAGER__PROPERTIES__MQTT_SERVER, value: {{ include "sigbot.mqttHost" . | quote }}}
- {name: SIGBOT__SERVICES__COMPONENT__MESSAGER__PROPERTIES__MQTT_PORT, value: {{ .Values.middleware.emqx.external.port | quote }}}
- {name: SIGBOT__SERVICES__COMPONENT__MESSAGER__PROPERTIES__MQTT_USERNAME, value: {{ .Values.middleware.emqx.username | quote }}}
- name: SIGBOT__SERVICES__COMPONENT__MESSAGER__PROPERTIES__MQTT_CLIENT_ID
  valueFrom: {fieldRef: {fieldPath: metadata.name}}
- {name: SIGBOT__MGMT__OTEL__ENABLED, value: {{ or .Values.middleware.jaeger.enabled (ne .Values.middleware.jaeger.external.endpoint "") | quote }}}
- {name: SIGBOT__MGMT__OTEL__ENDPOINT, value: {{ include "sigbot.otlpEndpoint" . | quote }}}
{{- if .Values.pgvector.enabled }}
- {name: SIGBOT__LLM__VECDB__PG_VECTOR__URL, value: ""}
{{- end }}
- {name: SIGBOT__LLM__VECDB__PG_VECTOR__HOST, value: {{ .Values.pgvector.fullnameOverride | quote }}}
- {name: SIGBOT__LLM__VECDB__PG_VECTOR__USERNAME, value: {{ .Values.pgvector.auth.username | quote }}}
- {name: SIGBOT__LLM__VECDB__PG_VECTOR__DATABASE, value: {{ .Values.pgvector.auth.database | quote }}}
- {name: SIGBOT__CACHE__PROVIDER, value: Redis}
- {name: SIGBOT__CACHE__REDIS__NODES, value: {{ include "sigbot.redisNodes" . | quote }}}
{{- with .Values.sigbot.extraEnv }}
{{ toYaml . }}
{{- end }}
{{- end -}}

{{/* Every database-owning service waits for and applies the checksum-guarded baseline. */}}
{{- define "sigbot.migrationInitContainer" -}}
- name: migrate
  image: {{ include "sigbot.image" (dict "root" .root "image" .image) | quote }}
  imagePullPolicy: {{ .root.Values.sigbot.image.pullPolicy }}
  command: ["/usr/local/bin/sigbot", "migrate", "--config", "/app/config/sigbot.yaml"]
  env:
    - {name: SIGBOT__STORAGE__PROVIDER, value: Postgres}
    - {name: SIGBOT__STORAGE__POSTGRES__HOST, value: {{ include "sigbot.postgresHost" .root | quote }}}
    - {name: SIGBOT__STORAGE__POSTGRES__PORT, value: {{ .root.Values.middleware.postgres.external.port | quote }}}
    - {name: SIGBOT__STORAGE__POSTGRES__USERNAME, value: {{ .root.Values.postgres.auth.username | quote }}}
    - {name: SIGBOT__STORAGE__POSTGRES__DATABASE, value: {{ .root.Values.postgres.auth.database | quote }}}
    - name: SIGBOT__STORAGE__POSTGRES__PASSWORD
      valueFrom:
        secretKeyRef:
          name: {{ default .root.Values.secrets.existingSecret .root.Values.postgres.auth.existingSecret }}
          key: {{ .root.Values.postgres.auth.secretKeys.userPasswordKey }}
  securityContext:
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    capabilities: {drop: [ALL]}
  volumeMounts:
    - {name: scratch, mountPath: /tmp}
{{- end -}}

{{- define "sigbot.workerRoleRules" -}}
rules:
  - apiGroups: [""]
    resources: ["services", "configmaps"]
    verbs: ["get", "create", "patch", "delete"]
  - apiGroups: [""]
    resources: ["persistentvolumeclaims"]
    verbs: ["get"]
  - apiGroups: ["apps"]
    resources: ["deployments", "statefulsets"]
    verbs: ["get", "create", "patch", "delete"]
  - apiGroups: ["batch"]
    resources: ["jobs"]
    verbs: ["get", "create", "patch", "delete"]
  - apiGroups: ["networking.k8s.io"]
    resources: ["networkpolicies"]
    verbs: ["get", "create", "patch", "delete"]
{{- end -}}

{{- define "sigbot.postgresHost" -}}
{{- if .Values.middleware.postgres.enabled -}}{{ default (printf "%s-postgres" (include "sigbot.fullname" .)) .Values.postgres.fullnameOverride }}
{{- else -}}{{ required "disabled PostgreSQL requires middleware.postgres.external.host" .Values.middleware.postgres.external.host }}{{- end -}}
{{- end -}}
{{- define "sigbot.redisNodes" -}}
{{- if .Values.middleware.redis.enabled -}}
{{- $name := default (printf "%s-redis" (include "sigbot.fullname" .)) .Values.redis.fullnameOverride -}}
{{- $nodes := list -}}
{{- range $index := until (int .Values.redis.cluster.nodes) -}}
{{- $nodes = append $nodes (printf "redis://%s-%d.%s-headless.%s.svc.cluster.local:6379" $name $index $name $.Release.Namespace) -}}
{{- end -}}
{{- join "," $nodes -}}
{{- else -}}{{ join "," (required "disabled Redis requires middleware.redis.external.nodes" .Values.middleware.redis.external.nodes) }}{{- end -}}
{{- end -}}
{{- define "sigbot.mqttHost" -}}
{{- if .Values.middleware.emqx.enabled -}}{{ default (printf "%s-emqx" (include "sigbot.fullname" .)) .Values.emqx.fullnameOverride }}
{{- else -}}{{ required "disabled EMQX requires middleware.emqx.external.host" .Values.middleware.emqx.external.host }}{{- end -}}
{{- end -}}
{{- define "sigbot.otlpEndpoint" -}}
{{- if .Values.middleware.jaeger.enabled -}}http://{{ default (printf "%s-jaeger" (include "sigbot.fullname" .)) .Values.jaeger.fullnameOverride }}-collector:4317
{{- else -}}{{ .Values.middleware.jaeger.external.endpoint }}{{- end -}}
{{- end -}}
