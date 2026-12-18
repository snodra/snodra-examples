# The Snodra examples sandbox. Docker Compose v2 and uv (for the tests) are needed; Docker is whatever the
# environment points at (DOCKER_HOST, the current context).
#
# Every host port can be overridden, for make and compose alike: make up HUB_HTTP_PORT=17001 GRAFANA_PORT=13000

PROJECT := snodra-examples
COMPOSE := docker compose -p $(PROJECT) -f infra/compose.yaml
QUIET := -f infra/compose.quiet.yaml
SCALE := -f infra/compose.scale.yaml

HUB_HTTP_PORT ?= 7001
HUB_GRPC_PORT ?= 7002
HUB2_HTTP_PORT ?= 7011
HUB2_GRPC_PORT ?= 7012
GRAFANA_PORT ?= 3000
EXAMPLE_A_PORT ?= 8091
EXAMPLE_B_PORT ?= 8092
EXAMPLE_C_PORT ?= 8093
EXAMPLE_D_PORT ?= 8094
EXAMPLE_E_PORT ?= 8096
FAKE_PARTNER_PORT ?= 8095

# What the tests reach, derived from the ports unless set.
HUB_URL ?= http://localhost:$(HUB_HTTP_PORT)
HUB2_URL ?= http://localhost:$(HUB2_HTTP_PORT)
GRAFANA_URL ?= http://localhost:$(GRAFANA_PORT)
EXAMPLE_A_URL ?= http://localhost:$(EXAMPLE_A_PORT)
EXAMPLE_B_URL ?= http://localhost:$(EXAMPLE_B_PORT)
EXAMPLE_C_URL ?= http://localhost:$(EXAMPLE_C_PORT)
EXAMPLE_D_URL ?= http://localhost:$(EXAMPLE_D_PORT)
EXAMPLE_E_URL ?= http://localhost:$(EXAMPLE_E_PORT)

export HUB_HTTP_PORT HUB_GRPC_PORT HUB2_HTTP_PORT HUB2_GRPC_PORT GRAFANA_PORT
export EXAMPLE_A_PORT EXAMPLE_B_PORT EXAMPLE_C_PORT EXAMPLE_D_PORT EXAMPLE_E_PORT FAKE_PARTNER_PORT
export HUB_URL HUB2_URL GRAFANA_URL EXAMPLE_A_URL EXAMPLE_B_URL EXAMPLE_C_URL EXAMPLE_D_URL EXAMPLE_E_URL

.PHONY: help up quiet scale down test test-all test-clean logs ps secrets addresses

help:
	@echo "make up                       start the sandbox, the examples' schedule on"
	@echo "make quiet                    the same with the schedule off"
	@echo "make scale SERVICE=<name> N=<n>  run N instances of one example service"
	@echo "make down                     remove the sandbox's containers, volumes and networks"
	@echo "make test                     the tests (under quiet; the schedule is restored afterwards)"
	@echo "make test-all                 the tests, the disruptive ones included"
	@echo "make test-clean               check that make down leaves nothing (brings the sandbox down)"
	@echo "make logs [SERVICE=<name>]    follow the logs"
	@echo "make ps                       the sandbox's containers"
	@echo "PROJECT=<name>                use another compose project (every target); export the *_PORT values too"
	@echo "  the suite reads COMPOSE_PROJECT_NAME and the same *_PORT/*_URL values for an isolated run"

secrets:
	@infra/scripts/dev-hub-pki.sh

up: secrets
	$(COMPOSE) up -d --build --wait
	@$(MAKE) --no-print-directory addresses

quiet: secrets
	$(COMPOSE) $(QUIET) up -d --build --wait
	@$(MAKE) --no-print-directory addresses

# The through-hub mode the running sandbox was started with, for the targets that keep it (scale, test, test-all):
# EXAMPLES_THROUGH_HUB when it is given; otherwise false when example-a's container has its library's setting false,
# and true when it has it true or no sandbox runs.
define through-hub-mode
$${EXAMPLES_THROUGH_HUB:-$$($(COMPOSE) ps -q example-a 2>/dev/null | head -n 1 | xargs docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | grep -qx 'SNODRA_SERVER_ALWAYS_ROUTE_THROUGH_HUB=false' && echo false || echo true)}
endef

# The usage is checked before anything else runs (the secrets included). The sandbox keeps its through-hub mode.
scale:
	@[ -n "$(SERVICE)" ] && [ -n "$(N)" ] || { echo "usage: make scale SERVICE=<name> N=<n>" >&2; exit 2; }
	@$(MAKE) --no-print-directory secrets
	EXAMPLES_THROUGH_HUB=$(through-hub-mode) $(COMPOSE) $(SCALE) up -d --build --wait --scale $(SERVICE)=$(N)
	@$(MAKE) --no-print-directory addresses

down:
	$(COMPOSE) down -v --remove-orphans

addresses:
	@echo ""
	@echo "Dashboard   http://localhost:$(HUB_HTTP_PORT)/   (hub-2: http://localhost:$(HUB2_HTTP_PORT)/)"
	@echo "Events      http://localhost:$(HUB_HTTP_PORT)/#/events"
	@echo "Grafana     http://localhost:$(GRAFANA_PORT)/   (folder Snodra)"

# The tests run under `quiet`. The schedule is on unless example-a says it is off (GET /schedule); a service that
# does not answer counts as on, so `make up` restores it afterwards. The sandbox's through-hub mode is kept: `quiet`,
# the tests (and the make calls they run) and the final `up` all get it. The exit status is pytest's.
define run-tests
	@on=1; \
	if curl -sf -m 3 "$(EXAMPLE_A_URL)/schedule" 2>/dev/null | grep -Eq '"enabled" *: *false'; then on=0; fi; \
	export EXAMPLES_THROUGH_HUB=$(through-hub-mode); \
	echo "EXAMPLES_THROUGH_HUB=$$EXAMPLES_THROUGH_HUB"; \
	$(MAKE) --no-print-directory quiet || exit $$?; \
	(cd tests && COMPOSE_PROJECT_NAME=$(PROJECT) uv run pytest -m "$(1)"); status=$$?; \
	if [ $$on -eq 1 ]; then $(MAKE) --no-print-directory up || [ $$status -ne 0 ] || status=1; fi; \
	exit $$status
endef

test:
	$(call run-tests,not disruptive and not clean)

test-all:
	$(call run-tests,not clean)

test-clean:
	cd tests && COMPOSE_PROJECT_NAME=$(PROJECT) uv run pytest -m clean

logs:
	$(COMPOSE) logs -f $(SERVICE)

ps:
	$(COMPOSE) ps -a
