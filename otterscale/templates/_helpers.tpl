{{- define "otterscale.fullname" -}}
{{- if contains .Chart.Name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}

{{- define "otterscale.server.fullname" -}}
{{- printf "%s-server" (include "otterscale.fullname" .) -}}
{{- end -}}

{{- define "otterscale.dashboard.fullname" -}}
{{- printf "%s-dashboard" (include "otterscale.fullname" .) -}}
{{- end -}}

{{- define "otterscale.keycloak.fullname" -}}
{{- if contains "keycloak" .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-keycloak" .Release.Name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end -}}

{{- define "otterscale.valkey.secretName" -}}
{{- printf "%s-valkey-auth" .Release.Name -}}
{{- end -}}

{{- define "otterscale.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "otterscale.labels" -}}
helm.sh/chart: {{ include "otterscale.chart" . }}
{{ include "otterscale.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "otterscale.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "otterscale.server.labels" -}}
{{ include "otterscale.labels" . }}
app.kubernetes.io/component: backend
{{- end -}}

{{- define "otterscale.server.selectorLabels" -}}
{{ include "otterscale.selectorLabels" . }}
app.kubernetes.io/component: backend
{{- end -}}

{{- define "otterscale.dashboard.labels" -}}
{{ include "otterscale.labels" . }}
app.kubernetes.io/component: frontend
{{- end -}}

{{- define "otterscale.dashboard.selectorLabels" -}}
{{ include "otterscale.selectorLabels" . }}
app.kubernetes.io/component: frontend
{{- end -}}

{{- define "otterscale.server.imageTag" -}}
{{- .Values.server.image.tag -}}
{{- end -}}

{{- define "otterscale.dashboard.imageTag" -}}
{{- .Values.dashboard.image.tag -}}
{{- end -}}

{{- define "otterscale.appVersion" -}}
{{- if .Values.releaseVersion -}}
  {{- .Values.releaseVersion -}}
{{- else -}}
  {{- $server := regexReplaceAll "@sha256:.*$" (include "otterscale.server.imageTag" .) "" -}}
  {{- $dashboard := regexReplaceAll "@sha256:.*$" (include "otterscale.dashboard.imageTag" .) "" -}}
  {{- printf "%s / %s" $server $dashboard -}}
{{- end -}}
{{- end -}}

{{- define "otterscale.externalURL" -}}
{{- .Values.externalURL | trimSuffix "/" -}}
{{- end -}}

{{- define "otterscale.host" -}}
{{- regexReplaceAll ":[0-9]+$" (include "otterscale.externalURL" . | trimPrefix "https://") "" -}}
{{- end -}}

{{- define "otterscale.harbor.externalURL" -}}
{{- .Values.harbor.externalURL | trimSuffix "/" -}}
{{- end -}}

{{- define "otterscale.harbor.host" -}}
{{- $hostport := include "otterscale.harbor.externalURL" . | trimPrefix "https://" -}}
{{- regexReplaceAll ":[0-9]+$" $hostport "" -}}
{{- end -}}

{{- define "otterscale.harbor.port" -}}
{{- $hostport := include "otterscale.harbor.externalURL" . | trimPrefix "https://" -}}
{{- $found := regexFind ":[0-9]+$" $hostport -}}
{{- if $found -}}
  {{- trimPrefix ":" $found -}}
{{- else -}}
  {{- 443 -}}
{{- end -}}
{{- end -}}


{{- define "otterscale.harbor.sectionName" -}}
https-harbor
{{- end -}}

{{- /*
The listener hostname for a host (the argument), or empty when the host is an
IP: Gateway API does not allow an IP as a listener hostname, and a client that
dials an IP sends no SNI for Envoy to match one against.
*/ -}}
{{- define "otterscale.listenerHostname" -}}
{{- if not (regexMatch `^([0-9.]+|\[.*\])$` .) -}}
  {{- . -}}
{{- end -}}
{{- end -}}

{{- define "otterscale.tunnel.externalURL" -}}
{{- .Values.tunnel.externalURL -}}
{{- end -}}

{{- define "otterscale.keycloak.relativePath" -}}
{{- .Values.keycloak.http.relativePath | trimSuffix "/" -}}
{{- end -}}

{{- define "otterscale.tunnel.host" -}}
{{- $hostport := include "otterscale.tunnel.externalURL" . | trimSuffix "/" | trimPrefix "https://" -}}
{{- regexReplaceAll ":[0-9]+$" $hostport "" -}}
{{- end -}}

{{- define "otterscale.tunnel.port" -}}
{{- $hostport := include "otterscale.tunnel.externalURL" . | trimSuffix "/" | trimPrefix "https://" -}}
{{- $found := regexFind ":[0-9]+$" $hostport -}}
{{- if $found -}}
  {{- trimPrefix ":" $found -}}
{{- else -}}
  {{- 443 -}}
{{- end -}}
{{- end -}}

{{- define "otterscale.tunnel.sectionName" -}}
tls-tunnel
{{- end -}}

{{- define "otterscale.tunnel.serviceName" -}}
{{- printf "%s-tunnel" (include "otterscale.server.fullname" .) -}}
{{- end -}}

{{- /*
Through the Gateway, TCP when the tunnel host is an IP (no SNI to route on),
TLS passthrough when it is a DNS name.
*/ -}}
{{- define "otterscale.tunnel.protocol" -}}
{{- if include "otterscale.listenerHostname" (include "otterscale.tunnel.host" .) -}}
TLS
{{- else -}}
TCP
{{- end -}}
{{- end -}}

{{- define "otterscale.keycloak.realmURL" -}}
{{- printf "%s%s/realms/%s" (include "otterscale.externalURL" .) (include "otterscale.keycloak.relativePath" .) .Values.keycloakRealm.name -}}
{{- end -}}

{{- define "otterscale.keycloak.realm" -}}
{{- tpl (.Files.Get "files/keycloak-realm.json") . -}}
{{- end -}}

{{- /*
fromJson reports JSON that does not parse as a map with only an Error key.
*/ -}}
{{- define "otterscale.keycloakSetup.realm" -}}
{{- $realm := include "otterscale.keycloak.realm" . | fromJson -}}
{{- if hasKey $realm "Error" -}}
  {{- fail (printf "files/keycloak-realm.json is not valid JSON once the values are written into it: %s. A value it takes, such as a client id or secret under keycloakRealm, or harborOIDC.adminGroup, likely holds a double quote or a backslash" $realm.Error) -}}
{{- end -}}
{{- if not $realm.realm -}}
  {{- fail "files/keycloak-realm.json has no \"realm\": the Keycloak setup job needs the name of the realm it works on" -}}
{{- end -}}
{{- toJson $realm -}}
{{- end -}}

{{- /*
Harbor reads its groups only from a top-level claim. It reads this one before
the setup job ran, or when it failed, so Harbor admins keep their role.
*/ -}}
{{- define "otterscale.keycloak.groupsClaim" -}}
groups
{{- end -}}

{{- /*
The protocol mapper of the plugin in keycloak.extraInitContainers.
*/ -}}
{{- define "otterscale.keycloak.groupClaimMapper" -}}
otterscale-group-claim-mapper
{{- end -}}

{{- /*
Where the group cleanup syncs a copy of the directory's groups. Their members
are in the copies too while it runs, so tokens leave this group out.
*/ -}}
{{- define "otterscale.keycloakSetup.checkGroup" -}}
otterscale-group-check
{{- end -}}

{{- /*
The lines of the setup job's plan for the realm's mappers of one type.
*/ -}}
{{- define "otterscale.keycloakSetup.mapperPlan" -}}
{{- $lines := list -}}
{{- range $client := .realm.clients -}}
{{- range $m := $client.protocolMappers -}}
{{- if eq $m.protocolMapper $.type -}}
{{- $fields := list "mapper" $client.clientId $m.name $m.protocol $m.protocolMapper -}}
{{- range $k, $v := $m.config -}}
{{- $fields = append $fields (printf "%s=%s" $k $v) -}}
{{- end -}}
{{- $lines = append $lines (join "\t" $fields) -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- join "\n" $lines -}}
{{- end -}}

{{- define "otterscale.keycloak.envConfigMapName" -}}
{{- printf "%s-env" (include "otterscale.keycloak.fullname" .) -}}
{{- end -}}

{{- define "otterscale.keycloak.adminSecretName" -}}
{{- printf "%s-admin" (include "otterscale.keycloak.fullname" .) -}}
{{- end -}}

{{- define "otterscale.keycloakSetup.clientId" -}}
otterscale-keycloak-setup
{{- end -}}

{{- define "otterscale.keycloak.realmManagementClient" -}}
realm-management
{{- end -}}

{{- /*
Without manage-clients it cannot find a client, without manage-users a
group, and without manage-realm it cannot add or change a mapper.
*/ -}}
{{- define "otterscale.keycloakSetup.clientRoles" -}}
manage-clients manage-realm manage-users
{{- end -}}

{{- /*
The client scope a token must come from for Keycloak's Admin API (26.8.2 and
later): a client without it in its scopes gets 401 for any request.
*/ -}}
{{- define "otterscale.keycloak.adminApiScope" -}}
kc-admin-api
{{- end -}}

{{- define "otterscale.keycloak.clientSecretKey" -}}
client-secret
{{- end -}}

{{- define "otterscale.keycloakSetup.clientSecretName" -}}
{{- printf "%s-setup-client-secret" (include "otterscale.keycloak.fullname" .) -}}
{{- end -}}

{{- define "otterscale.keycloakSetup.clientSecret" -}}
{{- include "otterscale.credential" (dict "ctx" . "cache" "_cachedKeycloakSetupClientSecret"
    "name" (include "otterscale.keycloakSetup.clientSecretName" .)
    "key" (include "otterscale.keycloak.clientSecretKey" .)
    "override" "" "length" 32) -}}
{{- end -}}

{{- define "otterscale.keycloakSetup.name" -}}
{{- printf "%s-setup" (include "otterscale.keycloak.fullname" .) -}}
{{- end -}}

{{- define "otterscale.keycloakSetup.image" -}}
{{- with .Values.keycloak.image -}}
image: "{{ .repository }}{{ if .digest }}@{{ .digest }}{{ else }}:{{ .tag }}{{ end }}"
imagePullPolicy: {{ .pullPolicy }}
{{- end -}}
{{- end -}}

{{- define "otterscale.keycloakSetup.clientEnv" -}}
- name: KEYCLOAK_URL
  value: {{ printf "http://%s-http:%v%s" (include "otterscale.keycloak.fullname" .) .Values.keycloak.service.httpPort (include "otterscale.keycloak.relativePath" .) | quote }}
- name: KEYCLOAK_LOG_COMMAND
  value: {{ printf "kubectl -n %s logs -l app.kubernetes.io/name=keycloak,app.kubernetes.io/instance=%s -c keycloak --tail=-1" .Release.Namespace .Release.Name | quote }}
- name: KEYCLOAK_REALM
  value: {{ (include "otterscale.keycloakSetup.realm" . | fromJson).realm | quote }}
- name: KEYCLOAK_SETUP_CLIENT
  value: {{ include "otterscale.keycloakSetup.clientId" . | quote }}
# kcadm.sh reads the client secret from KC_CLI_CLIENT_SECRET, so it is never an
# argument that the pod's process list shows.
- name: KC_CLI_CLIENT_SECRET
  valueFrom:
    secretKeyRef:
      name: {{ include "otterscale.keycloakSetup.clientSecretName" . }}
      key: {{ include "otterscale.keycloak.clientSecretKey" . }}
{{- end -}}

{{- define "otterscale.keycloak.consoleURL" -}}
{{- printf "%s%s/admin/" (include "otterscale.externalURL" .) (include "otterscale.keycloak.relativePath" .) -}}
{{- end -}}

{{- define "otterscale.keycloakSetup.manualStepsBegin" -}}
<!-- keycloak-setup-manual-steps:begin -->
{{- end -}}

{{- define "otterscale.keycloakSetup.manualStepsEnd" -}}
<!-- keycloak-setup-manual-steps:end -->
{{- end -}}

{{- define "otterscale.keycloakSetup.readmeParts" -}}
{{- $readme := .Files.Get "README.md" -}}
{{- $begin := include "otterscale.keycloakSetup.manualStepsBegin" . -}}
{{- $end := include "otterscale.keycloakSetup.manualStepsEnd" . -}}
{{- $atBegin := splitList $begin $readme -}}
{{- $atEnd := splitList $end (last $atBegin) -}}
{{- if or (ne (len $atBegin) 2) (ne (len $atEnd) 2) (contains $end (first $atBegin)) -}}
  {{- fail (printf "README.md must have %s once, then %s once, around the setup Job's manual steps" $begin $end) -}}
{{- end -}}
{{- list (first $atBegin) (first $atEnd) (last $atEnd) | toJson -}}
{{- end -}}

{{- define "otterscale.keycloakSetup.manualSteps" -}}
{{- index (include "otterscale.keycloakSetup.readmeParts" . | fromJsonArray) 1 | trim -}}
{{- end -}}

{{- /*
The anchor GitHub gives a heading: lower case, punctuation but hyphens and
underscores dropped, spaces to hyphens.
*/ -}}
{{- define "otterscale.keycloakSetup.manualStepsSource" -}}
{{- $before := index (include "otterscale.keycloakSetup.readmeParts" . | fromJsonArray) 0 -}}
{{- $heading := regexReplaceAll "^#+ " (regexFindAll "(?m)^#+ .*$" $before -1 | last) "" -}}
{{- printf "README.md#%s" (regexReplaceAll "[^a-z0-9 _-]" (lower $heading) "" | replace " " "-") -}}
{{- end -}}

{{- define "otterscale.gateway.name" -}}
{{- .Values.expose.gateway.name -}}
{{- end -}}

{{- define "otterscale.gateway.namespace" -}}
{{- .Values.expose.gateway.namespace | default .Release.Namespace -}}
{{- end -}}

{{- define "otterscale.listenerSet.name" -}}
{{- include "otterscale.fullname" . -}}
{{- end -}}

{{- define "otterscale.listenerSet.sectionName" -}}
https-hci
{{- end -}}

{{- define "otterscale.listenerSet.port" -}}
{{- .Values.expose.listener.port | default 443 -}}
{{- end -}}

{{- define "otterscale.listenerSet.certSource" -}}
{{- .Values.expose.listener.tls.certSource -}}
{{- end -}}

{{- define "otterscale.listenerSet.tlsSecretName" -}}
{{- if eq (include "otterscale.listenerSet.certSource" .) "auto" -}}
  {{- .Values.expose.listener.tls.auto.secretName -}}
{{- else -}}
  {{- .Values.expose.listener.tls.secret.secretName -}}
{{- end -}}
{{- end -}}

{{- define "otterscale.trustedCA.secretName" -}}
{{- if .Values.trustedCA.secretName -}}
  {{- .Values.trustedCA.secretName -}}
{{- else if eq (include "otterscale.listenerSet.certSource" .) "auto" -}}
  {{- .Values.expose.listener.tls.auto.caSecretName -}}
{{- end -}}
{{- end -}}

{{- define "otterscale.trustedCA.dir" -}}
/etc/otterscale/ca
{{- end -}}

{{- define "otterscale.trustedCA.path" -}}
{{- printf "%s/%s" (include "otterscale.trustedCA.dir" .) .Values.trustedCA.key -}}
{{- end -}}

{{- define "otterscale.harbor.serviceName" -}}
{{- if eq (toString .Values.harbor.expose.type) "nodePort" -}}
  {{- .Values.harbor.expose.nodePort.name | default "harbor" -}}
{{- else -}}
  {{- .Values.harbor.expose.clusterIP.name | default "harbor" -}}
{{- end -}}
{{- end -}}

{{- define "otterscale.harbor.servicePort" -}}
{{- if eq (toString .Values.harbor.expose.type) "nodePort" -}}
  {{- .Values.harbor.expose.nodePort.ports.http.port | default 80 -}}
{{- else -}}
  {{- .Values.harbor.expose.clusterIP.ports.httpPort | default 80 -}}
{{- end -}}
{{- end -}}

{{- define "otterscale.credential" -}}
{{- $ctx := .ctx -}}
{{- if not (index $ctx.Values .cache | default "") -}}
  {{- $value := .override | default "" -}}
  {{- if not $value -}}
    {{- $existing := lookup "v1" "Secret" $ctx.Release.Namespace .name -}}
    {{- if and $existing (hasKey $existing.data .key) -}}
      {{- $value = index $existing.data .key | b64dec -}}
    {{- else -}}
      {{- $value = randAlphaNum (.length | int) -}}
    {{- end -}}
  {{- end -}}
  {{- $_ := set $ctx.Values .cache $value -}}
{{- end -}}
{{- index $ctx.Values .cache -}}
{{- end -}}

{{- define "otterscale.harbor.adminSecretName" -}}
{{- .Values.harbor.existingSecretAdminPassword -}}
{{- end -}}

{{- define "otterscale.harbor.adminSecretKey" -}}
{{- .Values.harbor.existingSecretAdminPasswordKey | default "HARBOR_ADMIN_PASSWORD" -}}
{{- end -}}

{{- define "otterscale.harbor.adminPassword" -}}
{{- include "otterscale.credential" (dict "ctx" . "cache" "_cachedHarborAdminPassword"
    "name" (include "otterscale.harbor.adminSecretName" .)
    "key" (include "otterscale.harbor.adminSecretKey" .)
    "override" .Values.harbor.harborAdminPassword "length" 16) -}}
{{- end -}}

{{- define "otterscale.joinSecret" -}}
{{- include "otterscale.credential" (dict "ctx" . "cache" "_cachedJoinSecret"
    "name" (include "otterscale.server.fullname" .)
    "key" "join-secret"
    "override" .Values.joinSecret "length" 32) -}}
{{- end -}}

{{- define "otterscale.keycloak.adminPassword" -}}
{{- include "otterscale.credential" (dict "ctx" . "cache" "_cachedKeycloakAdminPassword"
    "name" (include "otterscale.keycloak.adminSecretName" .)
    "key" "KC_BOOTSTRAP_ADMIN_PASSWORD"
    "override" .Values.keycloakRealm.auth.adminPassword "length" 10) -}}
{{- end -}}

{{- define "otterscale.keycloak.postgresPassword" -}}
{{- include "otterscale.credential" (dict "ctx" . "cache" "_cachedKeycloakPostgresPassword"
    "name" .Values.keycloak.database.existingSecret
    "key" "postgres-password"
    "override" .Values.keycloakPostgres.password "length" 10) -}}
{{- end -}}

{{- define "otterscale.keycloak.dashboardClientSecret" -}}
{{- include "otterscale.credential" (dict "ctx" . "cache" "_cachedDashboardClientSecret"
    "name" (printf "%s-dashboard-client-secret" (include "otterscale.keycloak.fullname" .))
    "key" (include "otterscale.keycloak.clientSecretKey" .)
    "override" .Values.keycloakRealm.clients.dashboard.secret "length" 32) -}}
{{- end -}}

{{- define "otterscale.keycloak.harborClientSecret" -}}
{{- include "otterscale.credential" (dict "ctx" . "cache" "_cachedHarborClientSecret"
    "name" (printf "%s-harbor-client-secret" (include "otterscale.keycloak.fullname" .))
    "key" (include "otterscale.keycloak.clientSecretKey" .)
    "override" .Values.keycloakRealm.clients.harbor.secret "length" 32) -}}
{{- end -}}

{{- define "otterscale.valkey.password" -}}
{{- include "otterscale.credential" (dict "ctx" . "cache" "_cachedValkeyPassword"
    "name" (include "otterscale.valkey.secretName" .)
    "key" "default"
    "override" "" "length" 24) -}}
{{- end -}}
