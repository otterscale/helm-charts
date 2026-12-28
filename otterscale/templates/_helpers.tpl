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

{{- /*
The top-level token claim Keycloak writes the dashboard client's roles into
and Harbor reads its groups from. Not a value: the realm and Harbor's settings
must agree on it, and the server's roles claim cannot double as it, since
Harbor reads only a top-level claim.
*/ -}}
{{- define "otterscale.harbor.rolesClaim" -}}
harbor_roles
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

{{- /* Keycloak's path prefix, without the trailing slash. */ -}}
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

{{- /*
The realm this chart seeds a new Keycloak with, as JSON. The setup Job takes
the settings it brings an existing realm to from it too.
*/ -}}
{{- define "otterscale.keycloak.realm" -}}
{{- tpl (.Files.Get "files/keycloak-realm.json") . -}}
{{- end -}}

{{- /*
The same realm for what runs against it, which fails on a realm that does not
parse: fromJson reports that as a map with only an Error key, and left alone,
the Job would get an empty plan and no realm name.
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

{{- /* Keycloak reads its admin user from this ConfigMap. */ -}}
{{- define "otterscale.keycloak.envConfigMapName" -}}
{{- printf "%s-env" (include "otterscale.keycloak.fullname" .) -}}
{{- end -}}

{{- /* Keycloak reads its admin password from this Secret. */ -}}
{{- define "otterscale.keycloak.adminSecretName" -}}
{{- printf "%s-admin" (include "otterscale.keycloak.fullname" .) -}}
{{- end -}}

{{- /*
The client of the realm the setup Job logs in as, with its service account
only. Not a value: the realm, the Job and the steps in README.md to make it by
hand must agree on it.
*/ -}}
{{- define "otterscale.keycloakSetup.clientId" -}}
otterscale-keycloak-setup
{{- end -}}

{{- /* Keycloak's built-in client that holds a realm's admin roles. */ -}}
{{- define "otterscale.keycloak.realmManagementClient" -}}
realm-management
{{- end -}}

{{- /*
The roles of the realm-management client that the setup client's service
account holds, space-separated: the fewest the Job runs with on Keycloak
26.8.2. Without manage-clients it cannot find a client, without manage-users a
group, and without manage-realm it cannot add or change a mapper or set the
admin permissions (Keycloak 26.8.2 takes manage-realm for that).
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

{{- /* The key of a Keycloak client's secret in the Secret that holds it. */ -}}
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

{{- /* Keycloak's own image, for kcadm.sh: no other image to ship. */ -}}
{{- define "otterscale.keycloakSetup.image" -}}
{{- with .Values.keycloak.image -}}
image: "{{ .repository }}{{ if .digest }}@{{ .digest }}{{ else }}:{{ .tag }}{{ end }}"
imagePullPolicy: {{ .pullPolicy }}
{{- end -}}
{{- end -}}

{{- /* What files/keycloak-common.sh reads: Keycloak, and the setup client. */ -}}
{{- define "otterscale.keycloakSetup.clientEnv" -}}
- name: KEYCLOAK_URL
  value: {{ printf "http://%s-http:%v%s" (include "otterscale.keycloak.fullname" .) .Values.keycloak.service.httpPort (include "otterscale.keycloak.relativePath" .) | quote }}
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

{{- /*
Keycloak's admin console. The master realm's is at master/console/ under it,
and another realm's at <realm>/console/.
*/ -}}
{{- define "otterscale.keycloak.consoleURL" -}}
{{- printf "%s%s/admin/" (include "otterscale.externalURL" .) (include "otterscale.keycloak.relativePath" .) -}}
{{- end -}}

{{- /*
The steps to make the setup client by hand: the part of README.md between the
markers below, its only copy. The Job prints them when it cannot log in.
*/ -}}
{{- define "otterscale.keycloakSetup.manualStepsBegin" -}}
<!-- keycloak-setup-manual-steps:begin -->
{{- end -}}

{{- define "otterscale.keycloakSetup.manualStepsEnd" -}}
<!-- keycloak-setup-manual-steps:end -->
{{- end -}}

{{- /*
README.md split at the markers, as a JSON list: the part before them, the
steps, and the rest. Fails unless each marker is there once, begin first.
*/ -}}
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
Where the steps are: README.md and the anchor GitHub gives the heading above
them (lower case, punctuation but hyphens and underscores dropped, spaces to
hyphens).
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
