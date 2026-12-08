# Configuration

leadsman-cli loads configuration from `.env` files and environment variables. CLI flags override everything.

## Priority order

```
CLI flag  >  shell env var  >  ./.env  >  ~/.leadsman-cli/.env  >  built-in default
```

---

## .env file locations

| Location | Priority | Use case |
|---|---|---|
| `~/.leadsman-cli/.env` | lower | Persistent user-level defaults across all clusters |
| `./.env` (current directory) | higher | Per-project or per-cluster overrides |

Shell-exported variables always win over `.env` files. You can mix both — common settings in `~/.leadsman-cli/.env`, cluster-specific overrides in `./.env`.

---

## All variables

```bash
# ── Connection ────────────────────────────────────────────────────────────────
LEADSMAN_CLI_URL=http://localhost:8000        # leadsman-cli API base URL
LEADSMAN_CLI_API_KEY=                         # Bearer token (required when server auth is enabled)
LEADSMAN_CLI_MODEL=leadsman-v2           # Model name sent in requests

# ── Timeouts (seconds) ────────────────────────────────────────────────────────
LEADSMAN_CLI_TIMEOUT=120                      # Per-query HTTP timeout
LEADSMAN_CLI_HEALTH_TIMEOUT=5                 # Health-check HTTP timeout
LEADSMAN_CLI_NAMESPACE_TIMEOUT=3             # Namespace fetch timeout
LEADSMAN_CLI_STARTUP_RETRY_TIMEOUT=300       # How long to retry on startup before giving up
LEADSMAN_CLI_STARTUP_RETRY_INTERVAL=5        # Seconds between startup retries

# ── Output ────────────────────────────────────────────────────────────────────
LEADSMAN_CLI_STREAM=true                      # Enable/disable streaming responses
LEADSMAN_CLI_OUTPUT=rich                      # rich | plain
LEADSMAN_CLI_LOG_LEVEL=INFO                   # DEBUG | INFO | WARNING | ERROR
LEADSMAN_CLI_SKIP_HEALTH_CHECK=false          # Skip startup health-check loop

# ── Display names ─────────────────────────────────────────────────────────────
LEADSMAN_CLI_USER_NAME=You                    # Your display name in the prompt
LEADSMAN_CLI_AGENT_NAME=leadsman-cli               # Assistant name in saved conversations

# ── Custom branding ───────────────────────────────────────────────────────────
LEADSMAN_CLI_LOGO=Leadsman               # Custom ASCII banner logo (\\n for newlines)
LEADSMAN_CLI_TAGLINE=© 2025 Acme Corp        # Custom tagline / copyright line

# ── Token cost overrides ──────────────────────────────────────────────────────
LEADSMAN_CLI_COST_PER_1K_PROMPT=0.003        # Override prompt token cost rate
LEADSMAN_CLI_COST_PER_1K_COMPLETION=0.006    # Override completion token cost rate

# ── Backend selection ─────────────────────────────────────────────────────────
LEADSMAN_CLI_BACKEND=leadsman-cli                  # leadsman-cli | openai | azure
LEADSMAN_CLI_OPENAI_API_KEY=                 # used when backend=openai
LEADSMAN_CLI_OPENAI_ENDPOINT=https://api.openai.com
LEADSMAN_CLI_OPENAI_MODEL=gpt-4o-mini
LEADSMAN_CLI_AZURE_OPENAI_API_KEY=           # used when backend=azure
LEADSMAN_CLI_AZURE_OPENAI_ENDPOINT=https://my-resource.openai.azure.com
LEADSMAN_CLI_AZURE_OPENAI_DEPLOYMENT=        # deployment name, NOT model name
LEADSMAN_CLI_AZURE_OPENAI_API_VERSION=2024-06-01

# ── Multi-cluster ─────────────────────────────────────────────────────────────
LEADSMAN_CLI_CONTEXT=                        # initial kubectl context (also set live via /context)
LEADSMAN_CLI_PROFILE=                        # load ~/.leadsman-cli/profiles/<name>.env on top of defaults
LEADSMAN_CLI_PLUGIN_DIR=                     # override plugin directory (default ~/.leadsman-cli/plugins/)
```

---

## Quick setup

### Minimal (user-level)

```bash
mkdir -p ~/.leadsman-cli
cat > ~/.leadsman-cli/.env <<'EOF'
LEADSMAN_CLI_URL=https://leadsman-cli.example.com
LEADSMAN_CLI_API_KEY=your-api-key
EOF
```

### Per-cluster override

Create `.env` in your cluster's working directory:

```bash
# .env
LEADSMAN_CLI_URL=https://leadsman-cli.prod.example.com
LEADSMAN_CLI_API_KEY=prod-key
LEADSMAN_CLI_USER_NAME=alice
LEADSMAN_CLI_MODEL=leadsman-v2
```

Run `ld` from that directory — it picks up the overrides automatically.

### Multiple clusters

```
~/clusters/
  prod/.env        → LEADSMAN_CLI_URL=https://leadsman-cli.prod.example.com
  staging/.env     → LEADSMAN_CLI_URL=https://leadsman-cli.staging.example.com
  dev/.env         → LEADSMAN_CLI_URL=http://localhost:8000
```

---

## Custom branding

Operators can replace the startup banner and tagline:

```bash
# .env
LEADSMAN_CLI_LOGO=Leadsman\nPowered by AI
LEADSMAN_CLI_TAGLINE=© 2025 Acme Corp — Internal Use Only
```

Use `\n` for line breaks in the logo. Set `LEADSMAN_CLI_LOGO=` (empty) to suppress the logo entirely.

---

## Files written by leadsman-cli

| Path | Description |
|---|---|
| `~/.leadsman-cli/.env` | User config (you create this) |
| `~/.leadsman-cli/profiles/<name>.env` | Named profile fragments — see [Profiles per cluster](#profiles-per-cluster) |
| `~/.leadsman-cli/plugins/*.py` | User-authored slash commands — see [Plugins](#plugins) |
| `~/.leadsman-cli/user-id` | Auto-generated persistent user ID (`0600` permissions) |
| `~/.leadsman-cli/history.db` | SQLite session history database |
| `~/.leadsman-cli/leadsman-cli.log` | Rotating log (5 MB × 3 files, written in `--debug` mode) |

---

## Backend selection

leadsman-cli can talk to three backends with a single CLI — pick one per launch:

| Backend | What it hits | Auth header |
|---|---|---|
| `leadsman-cli` *(default)* | Your leadsman-cli API server, `/v1/chat/completions` | `Authorization: Bearer` (optional) |
| `openai` | `https://api.openai.com/v1/chat/completions` | `Authorization: Bearer` |
| `azure` | `https://<resource>.openai.azure.com/openai/deployments/<deployment>/chat/completions?api-version=...` | `api-key: <key>` |

```bash
# Direct OpenAI
ld --backend openai --openai-api-key sk-...

# Azure OpenAI
ld --backend azure \
   --azure-openai-api-key    ... \
   --azure-openai-endpoint   https://my-resource.openai.azure.com \
   --azure-openai-deployment gpt-4o
```

Validation catches missing keys up front:

- `backend=openai` requires `LEADSMAN_CLI_OPENAI_API_KEY`
- `backend=azure` requires `LEADSMAN_CLI_AZURE_OPENAI_API_KEY`, `_ENDPOINT`, and `_DEPLOYMENT`

The backend is fixed for the lifetime of one REPL. `/state` shows the active backend label; the plain-HTTP warning is suppressed for `openai` / `azure`; and `/healthz` is skipped for non-`leadsman-cli` backends (which don't expose one).

---

## Profiles per cluster

Profiles are `.env` fragments that bundle a full environment (backend + keys + kubectl context + custom branding) into one file. They live in `~/.leadsman-cli/profiles/<name>.env` and are loaded between `~/.leadsman-cli/.env` and `./.env` when selected.

```bash
# Create a profile from a commented template
ld config profile new prod

# Edit ~/.leadsman-cli/profiles/prod.env, e.g.:
#   LEADSMAN_CLI_URL=https://leadsman-cli.prod.example.com
#   LEADSMAN_CLI_API_KEY=prod-key
#   LEADSMAN_CLI_CONTEXT=prod-cluster
#   LEADSMAN_CLI_USER_NAME=alice

# Launch with the profile
ld --profile prod
LEADSMAN_CLI_PROFILE=prod ld           # equivalent

# Manage profiles
ld config profile list
ld config profile show prod
ld config profile delete staging
```

Precedence (high → low, highest wins):

```
CLI flag  >  shell env  >  ./.env  >  ~/.leadsman-cli/profiles/<name>.env  >  ~/.leadsman-cli/.env  >  default
```

`/profile` inside the REPL lists profiles and marks the active one; `/profile <name>` prints the restart command (switching profiles mid-session is not supported).

---

## Plugins

Drop a `.py` file into `~/.leadsman-cli/plugins/` (or the directory named by `LEADSMAN_CLI_PLUGIN_DIR`) and call `register()` to add your own slash commands:

```python
# ~/.leadsman-cli/plugins/hello.py
from leadsman_cli.plugins import register

@register("/hello", help="Say hello and show config")
def hello(ctx):
    ctx.print(f"hi {ctx.cfg.user_name} — backend={ctx.cfg.backend_label}")
    ctx.print(f"args passed: {ctx.args!r}")
```

The `ctx` object exposes:

- `args` — everything the user typed after the command (string)
- `state` — the live `SessionState` (conversation id, messages, namespace, current context, HITL flag)
- `cfg` — the current `ReplConfig` (display names, backend info, URL, …)
- `print(text)` — convenience for writing to the Rich console
- `console` — the raw Rich console for advanced rendering

Plugins run in-process with full Python access — **only install plugins you trust**. Import failures are logged and the REPL continues to start. `/plugins` lists what's loaded; plugin commands dispatch before the unknown-command typo-catcher, so they always win.
