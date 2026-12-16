.PHONY: build-extension build-extension-6.2 build-extension-6.1 install-extension install-extension-6.2 install-extension-6.1 remap verify-bindings build-python release-bundle test test-python grid-compatibility-suite grid-compatibility-dry-run check docs-test docs

ifeq ($(shell uname -s),Darwin)
BITWIG_EXTENSIONS_DIR ?= $(HOME)/Documents/Bitwig Studio/Extensions
else
BITWIG_EXTENSIONS_DIR ?= $(HOME)/Bitwig Studio/Extensions
endif

# Two variants from one source tree: Bitwig 6.2 (Controller API 26, all
# features) and Bitwig 6.1.x (API 25, without the 6.2 live features).
EXT_62 := extension/target/bitwig-6.2/BitwigGridBridge.jar
EXT_61 := extension/target/bitwig-6.1/BitwigGridBridge-6.1.jar

build-extension: build-extension-6.2 build-extension-6.1

build-extension-6.2:
	@mvn -B -f extension/pom.xml package

build-extension-6.1:
	@mvn -B -f extension/pom.xml package -P bitwig-6.1

install-extension: install-extension-6.2 install-extension-6.1

install-extension-6.2: build-extension-6.2
	@mkdir -p "$(BITWIG_EXTENSIONS_DIR)"
	@cp $(EXT_62) "$(BITWIG_EXTENSIONS_DIR)/BitwigGridBridge.bwextension"

install-extension-6.1: build-extension-6.1
	@mkdir -p "$(BITWIG_EXTENSIONS_DIR)"
	@cp $(EXT_61) "$(BITWIG_EXTENSIONS_DIR)/BitwigGridBridge-6.1.bwextension"

# Propose a private-symbol table for a new Bitwig build, e.g.
#   make remap FROM=6.1.4 FROM_APP="/Applications/Bitwig Studio 5.app" TO_APP="/Applications/Bitwig Studio.app"
remap:
	@uv run python tools/bitwig_remap/remap.py --from-version "$(FROM)" \
		--from-app "$(FROM_APP)" --to-app "$(TO_APP)" $(ARGS)

# Check that a build's private bindings resolve, e.g.
#   make verify-bindings APP="/Applications/Bitwig Studio 5.app" EXT=$(EXT_61)
verify-bindings:
	@uv run python tools/bitwig_remap/verify.py --app "$(APP)" --extension "$(or $(EXT),$(EXT_62))" $(ARGS)

build-python:
	@uv build

release-bundle: build-extension build-python
	@version="$$(uv run python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"; \
	uv run python scripts/build_release_bundle.py \
		--version "$$version" \
		--extension $(EXT_62) --extension-6-1 $(EXT_61) \
		--output release

test-python:
	@uv run pytest tests -q

test: test-python

grid-compatibility-dry-run:
	@uv run python scripts/grid_compatibility_suite.py --dry-run $(ARGS)

grid-compatibility-suite:
	@uv run python scripts/grid_compatibility_suite.py $(ARGS)

check: docs-test
	@uv run ruff check bitwig_mcp_server tests scripts tools
	@mvn -B -f extension/pom.xml -q package
	@mvn -B -f extension/pom.xml -q package -P bitwig-6.1

docs-test:
	@uv run python tools/tool_reference.py --check
	@uv run python tools/prepare_docs.py --help > /dev/null

docs:
	@rm -rf site_review
	@uv run python tools/prepare_docs.py \
		--base-url https://bgb.jeti.cc/ \
		--output site_review
