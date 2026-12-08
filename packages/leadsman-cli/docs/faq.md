---
tags:
  - reference
---

# Frequently Asked Questions

---

## General

### What is leadsman-cli?

leadsman-cli is an AI-powered terminal client for Kubernetes. It lets you query, debug, and manage any Kubernetes cluster by typing in plain English — no kubectl syntax required. It connects to a leadsman-cli backend server that has access to your cluster.

### What does leadsman-cli do, exactly?

You ask a question in the terminal. leadsman-cli sends it to a leadsman-cli backend, which uses an AI model to run `kubectl` commands, read pod logs, inspect events, and assemble an expert-level answer. The response streams back to your terminal in real time.

### Is leadsman-cli a standalone tool or does it need a server?

leadsman-cli is a **client**. It requires a running **leadsman-cli backend server** that has Kubernetes API access. The client (`ld`) connects to that server over HTTP/SSE. The server is a separate component — see [Deployment & Hosting](deployment.md) for options.

### Does leadsman-cli ever touch my cluster directly?

No. The `ld` client only talks to the leadsman-cli HTTP/SSE API. All cluster operations happen on the backend server. The client never has `kubeconfig` or direct cluster access.

### What AI models does leadsman-cli support?

That depends on your backend. The client sends a `model` parameter (default: `leadsman-v2`) — the backend decides which model to use. You can override the model name with `--model` or `LEADSMAN_CLI_MODEL`.

---

## Installation

### What Python version is required?

Python **3.12 or later**. leadsman-cli uses `match`/`case` structural pattern matching, `tomllib`, and other 3.12+ features.

### Can I install leadsman-cli without polluting my system Python?

Yes — use [pipx](https://pipx.pypa.io):

```bash
pipx install leadsman-cli
```

This installs `ld` in an isolated virtualenv and puts it on your `PATH` automatically.

### How do I upgrade to the latest version?

=== "pip"
    ```bash
    pip install --upgrade leadsman-cli
    ```

=== "pipx"
    ```bash
    pipx upgrade leadsman-cli
    ```

=== "Homebrew"
    ```bash
    brew upgrade leadsman-cli
    ```

### Is there a Docker image I can use instead?

Yes — the Docker image bundles the full `ld` CLI plus a browser-based terminal:

```bash
docker run -p 3000:3000 \
  -e LEADSMAN_CLI_URL=https://leadsman-cli.example.com \
  -e LEADSMAN_CLI_API_KEY=your-key \
  ghcr.io/ahmad-bensalah/leadsman_cli:latest
```

Open `http://localhost:3000` for a browser REPL. See [Web UI](web-ui.md).

---

## Configuration

### Where does leadsman-cli store its data?

| Path | What's stored |
|------|---------------|
| `~/.leadsman-cli/.env` | Your config (you create this) |
| `~/.leadsman-cli/user-id` | Auto-generated persistent user ID |
| `~/.leadsman-cli/history.db` | SQLite session history |
| `~/.leadsman-cli/leadsman-cli.log` | Debug log (only in `--debug` mode) |

### How do I connect to multiple clusters?

Create a `.env` file per cluster directory:

```
~/clusters/
  prod/.env        → LEADSMAN_CLI_URL=https://leadsman-cli.prod.example.com
  staging/.env     → LEADSMAN_CLI_URL=https://leadsman-cli.staging.example.com
```

Run `ld` from each directory and it picks up the local `.env` automatically.

### Can I use leadsman-cli without an API key?

Yes, if your backend doesn't require authentication. Simply omit `LEADSMAN_CLI_API_KEY` and the `--api-key` flag.

### How do I set a default namespace?

Either:

1. Use `/ns <name>` inside the REPL to set it for that session.
2. Or set it in your `.env` — there's no static `LEADSMAN_CLI_NAMESPACE` variable, but you can use a startup alias: `alias ld='ld --query "/ns production"'` is not ideal; instead just use `/ns` at the start of each session.

---

## Usage

### Does leadsman-cli remember past conversations?

Yes. Every conversation is saved to a local SQLite database (`~/.leadsman-cli/history.db`). Nothing is stored on the server.

- List sessions (table, exits): `ld --list`
- Resume interactively: type `/sessions` (or `/resume`) in the REPL — arrow-key picker, Enter to resume in place, Esc to cancel; the stored transcript is replayed so you see the conversation before continuing
- Resume by ID from the shell: `ld --session-id <id>` — also replays the stored transcript on launch
- Search history: `ld --search "pod crash"` or `/search pod crash`

### Can I use leadsman-cli in scripts and CI?

Yes — use `--query` mode:

```bash
ld --query "list all failing pods" --output plain
```

`--output plain` disables Rich markdown rendering for clean stdout that pipes well. In `--query` mode, leadsman-cli prints the response and exits immediately.

### What file types can I attach with `@`?

`yaml`, `json`, `py`, `sh`, `go`, `tf`, `toml`, `js`, `ts`, `rs`, `java`, `xml`, `html`, `md`, `txt`, `log`, and others. The limit is **100 KB per file**.

### Is the conversation context sent to the server on every message?

Yes. leadsman-cli maintains a client-side message history and sends the full conversation on each request. This is how the AI understands follow-up questions. History is stored locally.

### Can I fork a conversation without losing the original?

Yes — use `/branch`. It creates a new independent session at the current message count. The original is never modified. List forks with `/branches`.

---

## Security & Privacy

### Are my cluster credentials stored anywhere by leadsman-cli?

No. The `ld` client stores nothing about your cluster. All cluster access happens on the backend server. The client only stores session message history, token counts, and user preferences in `~/.leadsman-cli/`.

### Can leadsman-cli execute destructive commands without my approval?

Only if the Human-in-the-Loop feature is disabled on the backend. When HITL is enabled, any destructive action (delete, scale, patch) is paused and shown to you — nothing runs until you type `/approve`.

### Is traffic between the client and backend encrypted?

Use `https://` in `LEADSMAN_CLI_URL` to enable TLS. For custom CA certificates (corporate proxies, self-signed certs), use `--ca-cert /path/to/ca.pem`.

---

## Troubleshooting

### leadsman-cli can't connect to my backend

Check your `LEADSMAN_CLI_URL` and that the backend is reachable:

```bash
curl -s $LEADSMAN_CLI_URL/health
```

See the full [Troubleshooting Guide](troubleshooting.md).

### The response cuts off mid-stream

This is usually a server-side timeout. Try:

```bash
LEADSMAN_CLI_TIMEOUT=300 ld
```

### I'm getting a 401 Unauthorized error

Your `LEADSMAN_CLI_API_KEY` is missing, wrong, or expired. See the [Troubleshooting Guide](troubleshooting.md#authentication-errors).
