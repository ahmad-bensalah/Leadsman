# CLI Reference

```
ld [options]
```

---

## Flags

| Flag | Default | Description |
|---|---|---|
| `--url URL` | `http://localhost:8000` | leadsman-cli API base URL (env: `LEADSMAN_CLI_URL`) |
| `--query TEXT` / `-q TEXT` | — | Run a single query and exit (non-interactive) |
| `--no-stream` | off | Disable streaming — wait for full response |
| `--session-id ID` | — | Resume a previous session by ID — loads history from the local store **and replays the stored transcript on launch** (user turns in green, assistant turns as markdown). For interactive picking use `/sessions` or `/resume` inside the REPL. |
| `--list` | — | List recent sessions and exit |
| `--search QUERY` | — | Full-text search across session history and exit |
| `--user-id ID` | auto | Persistent user ID (saved to `~/.leadsman-cli/user-id`) |
| `--api-key KEY` | — | Bearer token for auth-enabled servers (env: `LEADSMAN_CLI_API_KEY`) |
| `--ca-cert PATH` | — | Custom CA certificate bundle for TLS verification |
| `--output {rich,plain}` | `rich` | `rich` for markdown rendering; `plain` for pipe-friendly raw text |
| `--model NAME` | `leadsman-v2` | Model name sent in requests (env: `LEADSMAN_CLI_MODEL`) |
| `--user-name NAME` | `You` | Your display name in the prompt (env: `LEADSMAN_CLI_USER_NAME`) |
| `--agent-name NAME` | `leadsman-cli` | Assistant name in saved conversations (env: `LEADSMAN_CLI_AGENT_NAME`) |
| `--no-banner` / `--quiet` | off | Suppress logo and header (useful for screen recordings) |
| `--no-health-check` | off | Skip startup health-check retry loop (env: `LEADSMAN_CLI_SKIP_HEALTH_CHECK`) |
| `--debug` / `--verbose` | off | Log raw HTTP requests/responses to stderr and `~/.leadsman-cli/leadsman-cli.log` |
| `--version` | — | Print version and exit |

### Backend selection

| Flag | Default | Description |
|---|---|---|
| `--backend {leadsman-cli,openai,azure}` | `leadsman-cli` | Select the LLM backend (env: `LEADSMAN_CLI_BACKEND`) |
| `--openai-api-key KEY` | — | OpenAI API key when `--backend openai` (env: `LEADSMAN_CLI_OPENAI_API_KEY`) |
| `--openai-endpoint URL` | `https://api.openai.com` | Override OpenAI endpoint (env: `LEADSMAN_CLI_OPENAI_ENDPOINT`) |
| `--azure-openai-api-key KEY` | — | Azure OpenAI API key (env: `LEADSMAN_CLI_AZURE_OPENAI_API_KEY`) |
| `--azure-openai-endpoint URL` | — | Azure OpenAI resource URL (env: `LEADSMAN_CLI_AZURE_OPENAI_ENDPOINT`) |
| `--azure-openai-deployment NAME` | — | Azure OpenAI deployment name (env: `LEADSMAN_CLI_AZURE_OPENAI_DEPLOYMENT`) |

### Multi-cluster

| Flag | Default | Description |
|---|---|---|
| `--profile NAME` | — | Load `~/.leadsman-cli/profiles/<NAME>.env` on top of defaults (env: `LEADSMAN_CLI_PROFILE`) |
| `--context NAME` | — | Set active kubectl context at launch (env: `LEADSMAN_CLI_CONTEXT`) |

---

## Examples

### Interactive REPL

```bash
# Connect to local backend (default)
ld

# Connect to remote backend
ld --url https://leadsman-cli.example.com

# With API key
ld --url https://leadsman-cli.example.com --api-key my-secret-key

# Custom display names
ld --user-name Alice --agent-name KubeBot

# Skip the startup health check (faster start when server is known-good)
ld --no-health-check
```

### Backend selection

```bash
# Direct OpenAI — bypass the leadsman-cli server entirely
ld --backend openai --openai-api-key sk-...

# Azure OpenAI — supply key, endpoint, and deployment name
ld --backend azure \
   --azure-openai-api-key    "$AZ_KEY" \
   --azure-openai-endpoint   https://my-resource.openai.azure.com \
   --azure-openai-deployment gpt-4o
```

The selected backend is fixed for the lifetime of the REPL — re-launch to switch. `/state` shows the active backend; the plain-HTTP warning is suppressed for `openai`/`azure`.

### Multi-cluster

```bash
# Create a profile that bundles backend + keys + kubectl context
ld config profile new prod
# edit ~/.leadsman-cli/profiles/prod.env, then:
ld --profile prod

# Pick a kubectl context at launch or flip it live inside the REPL
ld --context prod-cluster
# …or inside the REPL:
/context staging-cluster
/context                       # clear
```

### Single-query mode

```bash
# Print response and exit
ld --query "show all pods in the default namespace"

# Pipe-friendly plain text
ld --query "list failing deployments" --output plain

# Combine with jq or other tools
ld --query "show pod names" --output plain | grep "crash"
```

### Session management

```bash
# List the 20 most recent sessions
ld --list

# Resume a session by ID (shown in --list output)
ld --session-id abc123

# Search across all past sessions
ld --search "deployment rollback"
ld --search "pods AND crash AND NOT staging"
```

### Debugging

```bash
# Log raw HTTP traffic to stderr + ~/.leadsman-cli/leadsman-cli.log
ld --debug

# Custom CA cert (corporate proxies, self-signed certs)
ld --url https://internal.example.com --ca-cert /etc/ssl/my-ca.pem
```

---

## Environment variables

All flags can be set via environment variables. See [Configuration](configuration.md) for the full list.

```bash
export LEADSMAN_CLI_URL=https://leadsman-cli.example.com
export LEADSMAN_CLI_API_KEY=my-key
ld
```

---

## Exit codes

`ld` is usable from scripts and CI, so every outcome is reported through the exit
status as well as on screen.

| Code | Meaning |
|---|---|
| `0` | Success — the server answered, or a mutation was correctly paused for human approval |
| `1` | The query did not get an answer: authentication failed, the server returned a non-200, the response was not valid JSON, or all retries were exhausted |
| `2` | Bad invocation — an unknown command, an invalid flag, or an invalid configuration value |
| `3` | `ld replay` only: the flight-recorder hash chain is broken |

```bash
# a one-shot query in a script
if ! ld -q "any pods crashlooping in prod?"; then
  echo "leadsman-cli could not answer — check the server and your API key" >&2
  exit 1
fi
```

!!! note "A one-shot query is `ld -q`"
    `ld "why is my pod crashlooping?"` does **not** ask a question — the first
    positional argument is read as a subcommand name, so it exits `2` with
    *"Unknown command"*. Use `ld -q "…"` (or `--query`) for a single question, or
    `ld` with no arguments for the interactive REPL.
