# MCP Client

FirstCoder's MCP client is a configuration-driven extension boundary for
external tools. It deliberately does not create a second agent loop, tool
registry, or permission system: a connected MCP tool becomes a normal
FirstCoder tool named `mcp__<server>__<tool>`.

## Mental model

```text
firstcoder mcp add / TOML configuration
  -> AppConfig loads desired servers
  -> McpManager connects and calls tools/list
  -> adapter creates regular Tool objects and a compact local search catalog
  -> app.factory.McpToolProvider merges executors with builtins
  -> mcp_tool_search discovers at most 8 matching MCP definitions per user turn
  -> SessionBootstrap / session registry + PermissionAwareToolRegistry
  -> AgentLoop calls the tool and records the normal session events
```

MCP is merged at the **composition root**, not by inventing a second tool
registry or agent loop. MCP executors remain registered for normal dispatch, but
concrete MCP schemas are not sent to the provider until `mcp_tool_search` finds
them. Failed or disabled servers simply omit tools.

Configuration is persistent intent. Connection state (`connected`, `failed`,
or `disabled`) is process-local and is rebuilt when FirstCoder starts.

## Install and manage servers from the CLI

Use the CLI to write global MCP configuration without editing TOML:

```sh
# Local stdio server. Everything after the name is its command argv.
firstcoder mcp add everything npx -y @modelcontextprotocol/server-everything

# Remote Streamable HTTP server.
firstcoder mcp add parallel --url https://search.parallel.ai/mcp

# Floo: build and run production web apps with your agent (hosting, Postgres,
# auth, scheduled jobs and storage, managed through MCP). Export your Floo
# API key as FLOO_KEY first, then add Floo's remote MCP server.
firstcoder mcp add floo --url https://api.getfloo.com/mcp \
  --bearer-token-env-var FLOO_KEY

# Local variables and remote headers are kept in TOML but never printed by list.
firstcoder mcp add local-db --env DATABASE_URL='{env:DATABASE_URL}' uvx my-db-mcp
firstcoder mcp add company --url https://mcp.example.com/mcp \
  --header 'Authorization=Bearer {env:COMPANY_MCP_TOKEN}'

firstcoder mcp list
firstcoder mcp remove everything
```

`firstcoder mcp list` shows saved configuration, not a live connection. Restart
FirstCoder after changing it, then use the TUI commands below to inspect the
running process.

## Configuration

Put server definitions in either global `~/.config/firstcoder/config.toml` or
project `./firstcoder.toml`. A project definition with the same server name
completely replaces the global definition.

```toml
[mcp.local_echo]
type = "local"
command = ["python", "-m", "my_mcp_server"]
enabled = true
timeout_ms = 5000
env = { SERVICE_TOKEN = "{env:SERVICE_TOKEN}" }
allowed_tools = ["echo", "files_*"]

[mcp.company]
type = "remote"
url = "https://mcp.example.com/mcp"
headers = { Authorization = "Bearer {env:COMPANY_MCP_TOKEN}" }
enabled = true
timeout_ms = 8000

[mcp.github]
type = "remote"
url = "https://api.githubcopilot.com/mcp/"
bearer_token_env_var = "GITHUB_PAT_TOKEN"

[mcp.floo]
type = "remote"
url = "https://api.getfloo.com/mcp"
bearer_token_env_var = "FLOO_KEY"
```

`local` launches a stdio server without a shell. Its configured environment is
added to the host environment, so the command can still find `PATH`. `remote`
uses the MCP SDK Streamable HTTP client and forwards the configured URL and
headers. `allowed_tools` is optional and accepts tool-name glob patterns.

For the common Bearer-token scheme, use `bearer_token_env_var`; FirstCoder
adds the `Authorization: Bearer ...` header at connection time. Use `headers`
for other schemes such as `X-API-Key`.

Use `{env:NAME}` for credentials rather than putting them in configuration.
Placeholders are resolved only while connecting; if one is absent, that server
fails safely and the message identifies only the variable name, never its
value.

## Permissions and status

Every MCP call has the `mcp_tool` permission action and an exact target of
`<server>/<tool>`. In standard and aggressive modes it pauses for confirmation
by default; bypass mode is the sole automatic path. An explicit “allow always”
grant is limited to that exact server/tool pair.

Use these commands in the TUI:

```text
/mcp list
/mcp doctor <server>
/mcp reconnect <server|all>
```

They show connection state, discovered tool count, and safe errors. They do
not print configured headers, resolved environment values, or other secrets.
A failed, disabled, or timed-out server does not block startup and contributes
no tools.

## On-demand tool schemas

The initial provider request contains built-in tools and `mcp_tool_search`, but
not every `mcp__<server>__<tool>` schema. The search is local and deterministic:
it matches the server name, tool name, and description from the already filtered
`tools/list` catalog. It returns at most eight matching names and their compact
descriptions. The next provider request exposes those matching schemas.

Activation is scoped to the current user turn. Tool-loop rounds, prompt-too-long
retries, and permission confirmation resume keep the activated definitions. A
new user message clears them; ordinary `ask_user` answers are new messages and
therefore also clear them. No activation set is written as a new session event.

Hiding a schema is not an execution permission: if the model guesses an
unactivated `mcp__...` name, AgentLoop rejects it before permission preflight and
before `McpManager.call_tool`, returning a normal tool error that asks the model
to search first. Once activated, the existing exact `<server>/<tool>` permission
check remains mandatory.

`enabled` and `allowed_tools` are applied before the local search catalog is
created, so search cannot reveal a disabled or disallowed MCP tool.

## Troubleshooting

- Confirm the command works as an MCP stdio server when run independently;
  ordinary logs must go to stderr, not stdout.
- Check that the configured `command` is an argv list, the remote URL is HTTP
  or HTTPS, and server/tool names contain only letters, numbers, `_`, or `-`.
- Run `/mcp doctor <server>` after changing configuration. Use
  `/mcp reconnect <server|all>` to reconnect in the background without
  restarting the TUI. Connection state is process-local and is not stored in a
  session.
- If a tool is missing, inspect `allowed_tools` and name collisions with
  built-in or another MCP tool. If a secret placeholder is missing, export the
  named variable before launch.

## Deliberately unsupported

This client does not implement MCP resources, prompts, sampling, roots,
elicitation, OAuth, or a plugin marketplace/installation system. `mcp add`
only writes safe local/remote configuration; it never downloads an arbitrary
plugin or authenticates to a third-party account. It also does not alter
FirstCoder's built-in `web_search` tool.

## Verification

```sh
.venv/bin/python -m pytest tests/test_mcp_integration.py -q
```

See also: [Architecture](ARCHITECTURE.md) and [Tools](TOOLS_DESIGN.md).
