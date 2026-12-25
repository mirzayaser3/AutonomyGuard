{{- define "ag.name" -}}
{{- printf "%s-ag" .Release.Name | trunc 52 | trimSuffix "-" -}}
{{- end }}
{{- define "ag.labels" -}}
app.kubernetes.io/name: autonomyguard
app.kubernetes.io/instance: {{ .Release.Name | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service | quote }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}
{{- define "ag.selector" -}}
app.kubernetes.io/name: autonomyguard
app.kubernetes.io/instance: {{ .Release.Name | quote }}
app.kubernetes.io/component: dashboard
{{- end }}
{{- define "ag.image" -}}
{{- if .Values.image.digest -}}
{{ .Values.image.repository }}@{{ .Values.image.digest }}
{{- else -}}
{{ .Values.image.repository }}:{{ .Values.image.tag }}
{{- end -}}
{{- end }}
{{- define "ag.security" -}}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
seccompProfile:
  type: RuntimeDefault
{{- end }}
{{- define "ag.container" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: ["ALL"]
{{- end }}
{{- define "ag.profiles" -}}
{{- $profiles := .Values.profiles -}}
{{- if .Values.fixture.enabled -}}
{{- if not (hasPrefix "ag-lab-" .Release.Namespace) -}}{{ fail "Use a dedicated ag-lab-* namespace for the optional fixture" }}{{- end -}}
{{- $url := printf "http://%s-client.%s.svc.cluster.local:8080" (include "ag.name" .) .Release.Namespace -}}
{{- $checks := list (dict "name" "Uncached request" "url" (printf "%s/fresh" $url)) (dict "name" "Cached request" "url" (printf "%s/cached" $url)) (dict "name" "Local endpoint" "url" (printf "%s/live" $url)) -}}
{{- $fixture := dict "id" "fixture" "name" "Kubernetes fixture" "dependency" "Fixture origin" "duration" 18 "target" 18 "interval" 1 "grace" 60 "timeout" 3 "witness" (dict "name" "Origin probe" "url" (printf "%s/witness" $url) "failureStatus" 503) "checks" $checks -}}
{{- $profiles = append $profiles $fixture -}}
{{- end -}}
{{- if .Values.relay.enabled -}}
{{- $r := .Values.relay -}}
{{- if not (hasPrefix "ag-lab-" .Release.Namespace) -}}{{ fail "Use a dedicated ag-lab-* namespace for the relay" }}{{- end -}}
{{- if gt (int $r.targetSeconds) (int $r.durationSeconds) -}}{{ fail "relay.targetSeconds exceeds the duration" }}{{- end -}}
{{- $checks := $r.checks -}}
{{- if $r.demo -}}
{{- if $checks -}}{{ fail "Disable relay.demo before supplying your own checks" }}{{- end -}}
{{- $url := printf "http://%s-demo.%s.svc.cluster.local:8080" (include "ag.name" .) .Release.Namespace -}}
{{- $checks = list (dict "name" "Uncached request" "url" (printf "%s/fresh" $url)) (dict "name" "Cached request" "url" (printf "%s/cached" $url)) (dict "name" "Local endpoint" "url" (printf "%s/live" $url) "contains" "alive") -}}
{{- else if or (not $r.upstream) (not $checks) -}}{{ fail "Configure relay.upstream and relay.checks or enable relay.demo" }}{{- end -}}
{{- $relay := dict "id" "relay-outage" "mode" "relay" "name" "HTTP relay outage" "dependency" (ternary "External HTTPS origin" "Lab HTTP origin" (ne $r.upstream "")) "duration" $r.durationSeconds "target" $r.targetSeconds "interval" 1 "grace" 20 "timeout" 4 "checks" $checks -}}
{{- $profiles = append $profiles $relay -}}
{{- end -}}
{{- $ids := dict -}}
{{- range $p := $profiles -}}
{{- if hasKey $ids $p.id -}}{{ fail "Each profile needs a distinct id" }}{{- end -}}
{{- $_ := set $ids $p.id true -}}
{{- $duration := int (default 60 $p.duration) -}}
{{- $interval := int (default 2 $p.interval) -}}
{{- if and (hasKey $p "maxGap") (or (lt (int $p.maxGap) $interval) (gt (int $p.maxGap) $duration)) -}}{{ fail "maxGap must fit between interval and duration" }}{{- end -}}
{{- if or (gt (int (default 30 $p.target)) $duration) (lt $duration (mul 2 $interval)) (gt $duration (mul 6000 $interval)) -}}{{ fail "Set target within duration and use 2 to 6000 intervals" }}{{- end -}}
{{- $names := dict -}}
{{- $critical := false -}}
{{- if $p.witness -}}{{- $_ := set $names $p.witness.name true -}}{{- end -}}
{{- range $c := $p.checks -}}
{{- if gt (int (default 0 $c.target)) $duration -}}{{ fail "Each capability target must fit the drill" }}{{- end -}}
{{- if or (hasKey $names $c.name) (hasKey $c "failureStatus") -}}{{ fail "Use distinct check names and set failureStatus only on witnesses" }}{{- end -}}
{{- $_ := set $names $c.name true -}}
{{- if or (not (hasKey $c "critical")) $c.critical -}}{{- $critical = true -}}{{- end -}}
{{- end -}}
{{- if not $critical -}}{{ fail "Include at least one critical check per profile" }}{{- end -}}
{{- end -}}
{{- $bound := dict -}}
{{- $scopes := include "ag.scopes" . | fromJsonArray -}}
{{- range $g := .Values.guides -}}
{{- if or (not $.Values.inventory.enabled) (not (or (has "*" $scopes) (has $g.namespace $scopes))) -}}
{{- fail "Every guide needs a workload namespace in the enabled inventory" -}}
{{- end -}}
{{- if or (eq $g.profile "fixture") (not (hasKey $ids $g.profile)) (hasKey $bound $g.profile) -}}
{{- fail "Each guide needs a distinct configured profile or the enabled relay-outage profile" -}}
{{- end -}}
{{- $_ := set $bound $g.profile true -}}
{{- end -}}
{{- toJson $profiles -}}
{{- end }}

{{- define "ag.scopes" -}}
{{- $i := .Values.inventory -}}
{{- $scopes := list (default .Release.Namespace $i.namespace) -}}
{{- if and $i.namespace $i.namespaces -}}{{ fail "Choose inventory.namespace or inventory.namespaces" }}{{- end -}}
{{- if and $i.allNamespaces (or $i.namespace $i.namespaces $i.customResources) -}}{{ fail "Do not combine allNamespaces with named scopes or custom resources" }}{{- end -}}
{{- if $i.namespaces -}}{{- $scopes = $i.namespaces -}}{{- end -}}
{{- if $i.allNamespaces -}}{{- $scopes = list "*" -}}{{- end -}}
{{- $kinds := list "Pod" "Service" "PersistentVolumeClaim" "EndpointSlice" "Deployment" "StatefulSet" "ReplicaSet" "DaemonSet" "Job" "CronJob" "Ingress" "NetworkPolicy" "HorizontalPodAutoscaler" "PodDisruptionBudget" -}}
{{- range $c := $i.customResources -}}
{{- if has $c.kind $kinds -}}{{ fail "Each custom kind must be unique and distinct from the built-in kinds" }}{{- end -}}
{{- $kinds = append $kinds $c.kind -}}
{{- end -}}
{{- range $path := $i.httpPaths -}}{{- if contains "//" $path -}}{{ fail "Use absolute HTTP paths without double slashes" }}{{- end -}}{{- end -}}
{{- toJson $scopes -}}
{{- end -}}
