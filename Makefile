HELM ?= helm

ROOT   := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
CHARTS := $(patsubst $(ROOT)/%/Chart.yaml,%,$(wildcard $(ROOT)/*/Chart.yaml))

# Serialized: helm shares one repository cache.
.NOTPARALLEL:

.PHONY: all deps repo-update list clean test help $(CHARTS)

all: deps

deps: $(CHARTS)

# Refresh the indexes once; each chart then uses --skip-refresh.
repo-update:
	@echo "==> helm repo update"
	@$(HELM) repo update

$(CHARTS): repo-update
	@echo "==> $@"
	$(HELM) dependency update --skip-refresh $(ROOT)/$@

list:
	@printf '%s\n' $(CHARTS)

clean:
	@rm -rf $(addprefix $(ROOT)/,$(addsuffix /charts,$(CHARTS)))
	@echo "removed vendored charts/ directories"

# Requirements: tests/README.md. Fetches the uncommitted subcharts if missing.
test:
	@ls $(ROOT)/prometheus-stack/charts/*.tgz >/dev/null 2>&1 || $(HELM) dependency build $(ROOT)/prometheus-stack
	@ls $(ROOT)/otterscale/charts/*.tgz >/dev/null 2>&1 || $(HELM) dependency build $(ROOT)/otterscale
	@for t in tests/test_*.py; do python3 $$t || exit 1; done

help:
	@echo "targets: all deps list clean test help"
	@echo "charts:  $(CHARTS)"
