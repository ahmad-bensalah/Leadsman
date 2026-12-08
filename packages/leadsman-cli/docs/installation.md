# Installation

Requires **Python 3.12+**.

---

## pip (recommended)

```bash
pip install leadsman-cli
```

Installs the `ld` command globally. Use a virtual environment or `pipx` to keep it isolated:

```bash
pipx install leadsman-cli
```

---

## Snap (Linux)

```bash
sudo snap install leadsman
sudo snap connect leadsman:dot-kube    # read ~/.kube (kubeconfig)
sudo snap connect leadsman:dot-leadsman-cli  # read/write ~/.leadsman-cli (config, sessions)
sudo snap alias leadsman.kq ld         # optional: the short command name
```

Bundles its own Python, so it does not need one on the host. The two `snap connect`
steps are required and are not auto-connected: the snap runs under **strict**
confinement, and snapd's `home` interface deliberately excludes top-level
dot-directories — which is where both `~/.kube` and `~/.leadsman-cli` live. Verify with
`snap connections leadsman`.

---

## Homebrew

```bash
brew tap MSKazemi/leadsman-cli
brew install leadsman-cli
```

On Homebrew 6.0+, `brew tap` may refuse this tap as untrusted (tap trust, added
6.0.0). Run `brew trust --formula MSKazemi/leadsman-cli/leadsman-cli` and retry — confirmed
working against a real install ([#113](https://github.com/ahmad-bensalah/Leadsman/issues/113)).

---

## From source

```bash
git clone https://github.com/ahmad-bensalah/Leadsman.git
cd leadsman/v4/packages/leadsman-cli
pip install -e .
```

Install with dev dependencies:

```bash
pip install -e ".[dev]"
```

---

## Docker (web terminal)

The Docker image bundles the full `ld` CLI and a browser-based terminal (Next.js + xterm.js). No local Python or Node.js install needed.

```bash
docker pull ghcr.io/ahmad-bensalah/leadsman_cli:latest

docker run -p 3000:3000 \
  -e LEADSMAN_CLI_URL=https://leadsman-cli.example.com \
  -e LEADSMAN_CLI_API_KEY=your-key \
  ghcr.io/ahmad-bensalah/leadsman_cli:latest
```

Open `http://localhost:3000` to get a full `ld` terminal in the browser.

See [Web UI](web-ui.md) for the complete Docker setup guide.

---

## Verify

```bash
ld --version
```

---

## Dependencies

leadsman-cli installs only lightweight, pure-Python dependencies:

| Package | Purpose |
|---|---|
| `httpx` | HTTP client (streaming SSE, TLS, proxy support) |
| `rich` | Terminal rendering (markdown, syntax highlighting, tables) |
| `prompt_toolkit` | REPL input (Tab completion, history, multi-line) |
| `pygments` | Syntax highlighting for code blocks |
| `pydantic` | Event model validation |
