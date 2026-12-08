# Leadsman 🚢

**AI-Powered Kubernetes SRE with Proven Safe Diagnostics**

Leadsman is an intelligent Kubernetes management system that uses AI to automatically diagnose and fix cluster issues with human-in-the-loop approval, GitOps PR routing, and verified recovery.

---

## 🌟 Features

- **🤖 Autonomous Diagnosis**: AI-powered root cause analysis of cluster issues
- **✅ Safe Mutations**: Human-in-the-loop approval with server-side dry-run verification
- **🔄 GitOps Integration**: Automatic PR creation for Argo CD/Flux managed resources
- **📊 Slack Notifications**: Interactive approval workflows via Slack
- **🔐 RBAC Enforcement**: Role-based access control (readonly, operator, admin)
- **🛡️ Prompt Injection Defense**: Treats cluster telemetry as untrusted data
- **📈 Benchmarkable**: Reproducible Kind scenarios for testing

---

## 🚀 Quick Start

### Installation

```bash
# Install using uv (recommended)
pip install uv
uv pip install leadsman-cli

# Or using pip
pip install leadsman-cli
```

### Run Leadsman

```bash
# Start the server
leadsman serve

# Or use the CLI
leadsman chat "Why are my pods crashing?"
```

---

## 📦 Architecture

```
Leadsman/
├── packages/
│   ├── leadsman-server/    # FastAPI backend + AI agents
│   ├── leadsman-protocol/  # Shared event protocol
│   ├── leadsman-cli/        # Terminal client (leadsman command)
│   └── leadsman-web/        # Web dashboard
├── benchmarks/              # Reproducible Kind scenarios
├── scripts/                 # Development scripts
└── tests/                   # Test suite
```

---

## 🔧 Configuration

Create `.env` file or set environment variables:

```bash
# LLM Provider
LLM_PROVIDER=openai
OPENAI_API_KEY=your-key-here

# Optional: GitOps PR Routing
GITOPS_PR_ENABLED=true
GITOPS_TOKEN=your-github-token

# Optional: Slack Approvals
SLACK_BOT_TOKEN=xoxb-your-token
SLACK_SIGNING_SECRET=your-secret
```

---

## 🎯 Usage Examples

### Diagnose Cluster Issues

```bash
leadsman chat "My deployment is crashlooping"
```

### Auto-Investigation with Alertmanager

Configure Alertmanager webhook:

```yaml
receivers:
  - name: 'leadsman'
    webhook_configs:
      - url: 'http://leadsman:8000/api/v1/alerts/alertmanager'
```

### Slack Interactive Approvals

1. Create Slack app with Bot Token
2. Set `SLACK_BOT_TOKEN` and `SLACK_SIGNING_SECRET`
3. Configure Interactive Components endpoint
4. Map Slack users to roles in `SLACK_RBAC_MAPPING`

---

## 🧪 Development

```bash
# Clone repo
git clone https://github.com/ahmad-bensalah/Leadsman.git
cd Leadsman

# Install dependencies
uv sync

# Run tests
uv run pytest tests/

# Run lint
uv run ruff check packages/

# Run benchmark
uv run python scripts/run_benchmark.py --dry-run
```

---

## 📊 Benchmarks

Leadsman includes reproducible Kind fault scenarios:

- **ImagePullBackOff**: Bad image tags
- **OOMKilled**: Memory limit misconfigurations
- **CrashLoopBackOff**: Broken commands
- **Service Selector Mismatch**: Networking issues
- **GitOps Conflicts**: Argo CD/Flux managed resources

```bash
# Run all scenarios
uv run python scripts/run_benchmark.py

# Run specific scenario
uv run python scripts/run_benchmark.py --scenario oomkill
```

---

## 🛠️ Tech Stack

- **Backend**: FastAPI, LangGraph, LangChain
- **AI**: OpenAI, Azure OpenAI, Anthropic (or local models via Ollama)
- **Database**: PostgreSQL (or SQLite for local development)
- **Kubernetes**: kubectl, Helm
- **Observability**: Prometheus, Loki, Langfuse

---

## 🤝 Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) first.

---

## 📄 License

MIT License - see [LICENSE](LICENSE) file for details.

---

## 🙏 Credits

Built with ❤️ by [Ahmad Bensalah](https://github.com/ahmad-bensalah)

---

## 📧 Contact

- **GitHub**: [@ahmad-bensalah](https://github.com/ahmad-bensalah)
- **Project**: [Leadsman](https://github.com/ahmad-bensalah/Leadsman)

---

**⚠️ Important**: Leadsman is designed for incident response in production clusters. Always review and test changes in a non-production environment first.
