Render tests for the charts: each `test_*.py` runs `helm template` and asserts on the resulting objects.
Run them all with `make test`.
Requires helm, python3 with PyYAML, and bash 4 or later with GNU date (to check and run the scripts a chart ships).
The subcharts of prometheus-stack and otterscale are not committed: `make test` runs `helm dependency build` for each chart missing them, which needs their repos added:

```sh
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add codecentric https://codecentric.github.io/helm-charts
helm repo add harbor https://helm.goharbor.io
helm repo add valkey https://valkey.io/valkey-helm/
```
