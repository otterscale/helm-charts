{{/* Render baseFile. Args (dict): baseFile, replaceNamespace (bool), context (root). */}}
{{- define "kserve-common.renderSimpleResource" -}}
{{- $baseContent := .context.Files.Get .baseFile -}}
{{- if .replaceNamespace -}}
{{- $baseContent = include "kserve-common.replaceNamespace" (list $baseContent .context.Release.Namespace) -}}
{{- end -}}
---
{{ $baseContent }}
{{- end -}}

{{/*
Render baseFile deep-merged with the tpl'd patchFile.
Args (dict): baseFile, patchFile, replaceNamespace (bool, base only), context (root).
*/}}
{{- define "kserve-common.renderPatchedResource" -}}
{{- $baseContent := .context.Files.Get .baseFile | toString -}}

{{- if .replaceNamespace -}}
{{- $baseContent = include "kserve-common.replaceNamespace" (list $baseContent .context.Release.Namespace) -}}
{{- end -}}

{{- $patchContent := .context.Files.Get .patchFile | toString -}}
{{- $patchRendered := tpl $patchContent .context -}}

{{- $base := fromYaml $baseContent -}}
{{- $patch := fromYaml $patchRendered -}}

{{- if and $base $patch -}}
{{- $merged := include "kserve-common.deepMerge" (list $base $patch) | fromYaml -}}
---
{{ toYaml $merged }}
{{- else if $base -}}
---
{{ toYaml $base }}
{{- end -}}
{{- end -}}
