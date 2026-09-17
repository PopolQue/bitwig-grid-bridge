# Contributing

Bug reports, focused fixes, and clearer examples are welcome. Include the Bitwig version, bridge version, selected device type, and the smallest safe reproduction. Keep personal projects, recordings, credentials, and session records out of issues and pull requests.

## Development setup

Use Python 3.10 or newer for the server, Python 3.11 or newer for release tooling, and Java 21 with Maven for the extension.

```bash
git clone https://github.com/critx-jt/bitwig-grid-bridge.git
cd bitwig-grid-bridge
uv sync --frozen
make build-extension
```

## Check a change

```bash
uv run pytest
uv run mypy
uv run ruff check bitwig_mcp_server tests scripts tools
uv run make docs-test
mvn -B -f extension/pom.xml -q package
```

Run live checks only in a disposable project copy under the ignored `data/` directory. Do not modify the public example fixtures in place or rely on an active production session as a test environment.

## Preserve the runtime contract

- Observe identity and revisions before mutation; reject stale state rather than guessing.
- Keep read-only previews separate from authorized changes.
- Use live native ranges and port metadata. Catalog snapshots are references, not runtime identities.
- Read back native state after applying a change. A command receipt is not verification.
- Do not automatically retry a mutation after an ambiguous timeout.
- Keep bridge traffic local and exclude private artifacts from source and release packages.

The [data and safety reference](docs/agent/models.md) defines these boundaries. The [protocol reference](docs/agent/protocol.md) describes transport and lifecycle behavior.

## Keep documentation useful

Update the user-facing guide when behavior changes, and update the [tool reference](docs/agent/tools.md) when the public tool contract changes. Examples should be reproducible without private session files. Document compatibility limits and failure recovery next to the relevant operation.

Use plain technical language. A short explanation of what a command actually does is more useful than a promise that it is seamless.
