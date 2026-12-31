{{/*
Render the multi-document baseFile, deep-merging the tpl'd patchGlob files by kind/name.
Args (dict): baseFile, patchGlob, certName (as in inject-ca-from), context (root).
*/}}
{{- define "kserve-common.renderMultiResourceWithPatches" -}}
{{- $baseContent := .context.Files.Get .baseFile -}}
{{- $baseContent = include "kserve-common.replaceNamespace" (list $baseContent .context.Release.Namespace) -}}

{{- $pattern := printf "cert-manager.io/inject-ca-from: kserve/%s" .certName -}}
{{- $replacement := printf "cert-manager.io/inject-ca-from: %s/%s" .context.Release.Namespace .certName -}}
{{- $baseContent = $baseContent | replace $pattern $replacement -}}

{{- $allPatchContent := "" -}}
{{- range $path, $_ := .context.Files.Glob .patchGlob -}}
  {{- $patchContent := $.context.Files.Get $path | toString -}}
  {{- if $patchContent -}}
    {{- $allPatchContent = printf "%s\n---\n%s" $allPatchContent $patchContent -}}
  {{- end -}}
{{- end -}}

{{- $patchRendered := tpl $allPatchContent .context -}}

{{- $baseMap := dict -}}
{{- range $obj := splitList "---" $baseContent -}}
  {{- $trimmed := trim $obj -}}
  {{- if $trimmed -}}
    {{- $parsed := fromYaml $trimmed -}}
    {{- if and $parsed $parsed.kind $parsed.metadata $parsed.metadata.name -}}
      {{- $key := printf "%s/%s" $parsed.kind $parsed.metadata.name -}}
      {{- $_ := set $baseMap $key $parsed -}}
    {{- end -}}
  {{- end -}}
{{- end -}}

{{- $patchMap := dict -}}
{{- range $obj := splitList "---" $patchRendered -}}
  {{- $trimmed := trim $obj -}}
  {{- if $trimmed -}}
    {{- $parsed := fromYaml $trimmed -}}
    {{- if and $parsed $parsed.kind $parsed.metadata $parsed.metadata.name -}}
      {{- $key := printf "%s/%s" $parsed.kind $parsed.metadata.name -}}
      {{- $_ := set $patchMap $key $parsed -}}
    {{- end -}}
  {{- end -}}
{{- end -}}

{{- range $key, $patch := $patchMap -}}
  {{- if hasKey $baseMap $key -}}
    {{- $base := get $baseMap $key -}}
    {{- $merged := include "kserve-common.deepMerge" (list $base $patch) | fromYaml -}}
    {{- $_ := set $baseMap $key $merged -}}
  {{- else -}}
    {{- $_ := set $baseMap $key $patch -}}
  {{- end -}}
{{- end -}}

{{- range $key := keys $baseMap | sortAlpha }}
{{- $resource := index $baseMap $key }}
---
{{ toYaml $resource }}
{{ end -}}
{{- end -}}
