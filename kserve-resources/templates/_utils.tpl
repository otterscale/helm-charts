{{/*
Merge $patch into $base recursively: lists of named items merge by name, other lists are replaced.
Usage: include "kserve-common.deepMerge" (list $base $patch) | fromYaml
*/}}
{{- define "kserve-common.deepMerge" -}}
{{- $base := index . 0 -}}
{{- $patch := index . 1 -}}
{{- range $key, $value := $patch -}}
  {{- if hasKey $base $key -}}
    {{- $baseValue := get $base $key -}}
    {{- if and (kindIs "map" $value) (kindIs "map" $baseValue) -}}
      {{- $merged := include "kserve-common.deepMerge" (list $baseValue $value) | fromYaml -}}
      {{- $_ := set $base $key $merged -}}
    {{- else if and (kindIs "slice" $value) (kindIs "slice" $baseValue) -}}
      {{- $canMergeByName := false -}}
      {{- if gt (len $value) 0 -}}
        {{- $firstElem := index $value 0 -}}
        {{- if kindIs "map" $firstElem -}}
          {{- if hasKey $firstElem "name" -}}
            {{- $canMergeByName = true -}}
          {{- end -}}
        {{- end -}}
      {{- end -}}
      {{- if $canMergeByName -}}
        {{- $mergedResult := include "kserve-common.mergeArrayByName" (list $baseValue $value) | fromYaml -}}
        {{- $_ := set $base $key (get $mergedResult "items") -}}
      {{- else -}}
        {{- $_ := set $base $key $value -}}
      {{- end -}}
    {{- else -}}
      {{- $_ := set $base $key $value -}}
    {{- end -}}
  {{- else -}}
    {{- $_ := set $base $key $value -}}
  {{- end -}}
{{- end -}}
{{ toYaml $base }}
{{- end }}

{{/*
Merge two lists by item name; unmatched items of both are kept.
Usage: include "kserve-common.mergeArrayByName" (list $baseArray $patchArray) | fromYaml
*/}}
{{- define "kserve-common.mergeArrayByName" -}}
{{- $baseArray := index . 0 -}}
{{- $patchArray := index . 1 -}}
{{- $processedNames := dict -}}
{{- $result := dict "items" (list) -}}

{{- range $baseItem := $baseArray -}}
  {{- if not (hasKey $baseItem "name") -}}
    {{- fail "mergeArrayByName: base array item missing 'name' field" -}}
  {{- end -}}
  {{- $name := $baseItem.name -}}
  {{- $matched := false -}}
  {{- range $patchItem := $patchArray -}}
    {{- if not (hasKey $patchItem "name") -}}
      {{- fail "mergeArrayByName: patch array item missing 'name' field" -}}
    {{- end -}}
    {{- if eq $patchItem.name $name -}}
      {{- $merged := include "kserve-common.deepMerge" (list $baseItem $patchItem) | fromYaml -}}
      {{- $_ := set $result "items" (append (get $result "items") $merged) -}}
      {{- $_ := set $processedNames $name true -}}
      {{- $matched = true -}}
    {{- end -}}
  {{- end -}}
  {{- if not $matched -}}
    {{- $_ := set $result "items" (append (get $result "items") $baseItem) -}}
  {{- end -}}
{{- end -}}

{{- range $patchItem := $patchArray -}}
  {{- if not (hasKey $patchItem "name") -}}
    {{- fail "mergeArrayByName: patch array item missing 'name' field in second pass" -}}
  {{- end -}}
  {{- if not (hasKey $processedNames $patchItem.name) -}}
    {{- $_ := set $result "items" (append (get $result "items") $patchItem) -}}
  {{- end -}}
{{- end -}}

{{ toYaml $result }}
{{- end }}

{{/* Replaces only the exact "namespace: kserve" line. */}}
{{- define "kserve-common.replaceNamespace" -}}
{{- $content := index . 0 -}}
{{- $namespace := index . 1 -}}
{{- $pattern := "namespace: kserve\n" -}}
{{- $replacement := printf "namespace: %s\n" $namespace -}}
{{- $content | replace $pattern $replacement -}}
{{- end -}}
