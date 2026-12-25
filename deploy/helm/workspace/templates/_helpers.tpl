{{- define "workspace.labels" -}}
app.kubernetes.io/name: workspace
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}

{{- define "workspace.podSecurity" -}}
runAsNonRoot: true
seccompProfile: { type: RuntimeDefault }
{{- end }}

{{- define "workspace.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: { drop: ["ALL"] }
{{- end }}

{{/* Settings every process needs. */}}
{{- define "workspace.env" -}}
- { name: APP_ENV, value: production }
- { name: LOG_LEVEL, value: {{ .Values.logLevel | quote }} }
- name: DATABASE_URL
  valueFrom: { secretKeyRef: { name: {{ .Values.existingSecret | quote }}, key: DATABASE_URL } }
- { name: TENANT_DAILY_TOKEN_LIMIT, value: {{ .Values.limits.dailyTokens | int64 | quote }} }
{{- if .Values.metrics.enabled }}
- { name: METRICS_PORT, value: {{ .Values.metrics.port | quote }} }
{{- end }}
{{- with .Values.otlpEndpoint }}
- { name: OTEL_EXPORTER_OTLP_ENDPOINT, value: {{ . | quote }} }
{{- end }}
{{- with .Values.extraEnv }}
{{ toYaml . }}
{{- end }}
{{- end }}

{{- define "workspace.modelEnv" -}}
{{- if .Values.model.profile }}
- { name: MODEL_PROFILE, value: {{ .Values.model.profile | quote }} }
- { name: MODEL_ID, value: {{ required "model.id is required when model.profile is set" .Values.model.id | quote }} }
- { name: MODEL_REMOTE, value: {{ .Values.model.remote | quote }} }
{{- with .Values.model.baseUrl }}
- { name: MODEL_BASE_URL, value: {{ . | quote }} }
{{- end }}
{{- range list "MODEL_API_KEY" "HF_TOKEN" }}
- name: {{ . }}
  valueFrom: { secretKeyRef: { name: {{ $.Values.existingSecret | quote }}, key: {{ . }}, optional: true } }
{{- end }}
{{- end }}
{{- end }}

{{- define "workspace.cspOrigins" -}}
{{- if .Values.oidc.cspOrigins -}}
{{ .Values.oidc.cspOrigins }}
{{- else -}}
{{- $url := urlParse .Values.oidc.issuer -}}
{{ $url.scheme }}://{{ $url.host }}
{{- end -}}
{{- end }}
