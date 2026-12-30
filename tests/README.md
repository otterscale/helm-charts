Render tests for the charts: each `test_*.py` runs `helm template` and asserts on the resulting objects.
`test_push_charts.py` is the exception: it runs `.github/scripts/push-charts.sh` with a stand-in for GHCR.
Run them all with `make test`.
Requires git, helm and python3 with PyYAML.
The subcharts of prometheus-stack and otterscale are not committed: `make test` runs `helm dependency build` for each chart missing them, which needs their repos added:

```sh
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo add codecentric https://codecentric.github.io/helm-charts
helm repo add harbor https://helm.goharbor.io
helm repo add valkey https://valkey.io/valkey-helm/
```
