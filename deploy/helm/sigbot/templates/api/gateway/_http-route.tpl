{{/* Shared Gateway attachment for the HTTP, Web and A2A routes. */}}
{{- define "sigbot.apiRouteSpec" -}}
parentRefs:
  - name: {{ .Values.sigbot.api.gateway.name }}
    sectionName: https
    {{- with .Values.sigbot.api.gateway.namespace }}
    namespace: {{ . }}
    {{- end }}
hostnames:
  {{- toYaml (required "sigbot.api.gateway.hostnames is required" .Values.sigbot.api.gateway.hostnames) | nindent 2 }}
{{- end -}}
