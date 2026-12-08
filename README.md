<p align="center">
  <img src="assets/leadsman-logo.svg" alt="Leadsman logo: a sounding lead on a marked line, inside a Kubernetes-style heptagon" width="152">
</p>

<h1 align="center">Leadsman</h1>

<p align="center">
  An AI site-reliability engineer for Kubernetes.<br>
  It diagnoses from the cluster's own evidence, and changes nothing without a human yes.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12+-3776AB?logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/kubernetes-kubectl%20%7C%20helm-326CE5?logo=kubernetes&logoColor=white" alt="Kubernetes">
  <img src="https://img.shields.io/badge/LangGraph-agents-1C3C3C?logo=langchain&logoColor=white" alt="LangGraph">
  <img src="https://img.shields.io/badge/FastAPI-SSE-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/playbooks-27-0D9488" alt="27 playbooks">
  <img src="https://img.shields.io/badge/status-alpha-F59E0B" alt="Status: alpha">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#an-incident-at-0214">Scenario</a>
  ·
  <a href="#architecture">Architecture</a>
  ·
  <a href="#safety-model">Safety</a>
  ·
  <a href="#autonomy-levels">Autonomy</a>
  ·
  <a href="#local-setup">Local setup</a>
  ·
  <a href="#benchmarks">Benchmarks</a>
</p>

<br>

A pod crashloops at 2 a.m. The answer is spread across `kubectl describe`,
events, logs, Prometheus and last week's rollout. Leadsman reads all of them,
names the root cause, and proposes a fix. Before anything touches the cluster,
the fix is dry-run on the server, shown to a person, and approved in the CLI,
the web console or Slack. If the resource is managed by Argo CD or Flux, the
fix becomes a pull request instead. After it runs, Leadsman checks that the
workload actually recovered.

> [!NOTE]
> Leadsman is **alpha**. The pieces below exist in the code, but the full stack
> has not yet been run end to end in this repository. Expect rough edges.

## An incident at 02:14

<p align="center">
  <img src="assets/scenario.svg" alt="Three panels. An alert fires: checkout is in CrashLoopBackOff. Leadsman reads pods, events, logs, metrics and rollout history, and finds a renamed config key. It proposes a patch, the on-call engineer approves it in Slack, the dry run passes, and the pods recover." width="900">
</p>

The scenario is illustrative. The five [benchmark scenarios](#benchmarks)
reproduce this kind of fault on a local Kind cluster.

## Architecture

```mermaid
flowchart LR
    cli["leadsman CLI<br/>terminal REPL"] --> api
    web["Web console<br/>React + Vite"] --> api
    slack["Slack<br/>approve / deny"] --> api
    am["Alertmanager<br/>webhook"] --> api

    api["FastAPI server<br/>SSE event stream"] --> agent["LangGraph agent<br/>coordinator + subagents"]
    agent --> pb["27 playbooks"]
    agent --> tools["Tools<br/>kubectl · helm · PromQL · LogQL"]
    tools --> guard{{"Safety gates<br/>RBAC · dry-run · HITL"}}
    guard --> k8s[("Kubernetes")]
    guard --> git["GitOps PR<br/>Argo CD / Flux"]
    agent <--> mem[("PostgreSQL<br/>memory · audit chain")]
    watch["Sensorium<br/>watchers + detectors"] --> agent
    k8s -.-> watch

    classDef entry fill:#dbeafe,stroke:#2563eb,color:#1b1b1b
    classDef core fill:#e0e7ff,stroke:#4338ca,color:#1b1b1b
    classDef safe fill:#fde68a,stroke:#d97706,color:#1b1b1b
    classDef store fill:#99f6e4,stroke:#0d9488,color:#1b1b1b
    class cli,web,slack,am entry
    class api,agent,pb,tools,watch core
    class guard safe
    class k8s,mem,git store
```

Questions come in from four places. People type into the terminal client or
the web console. Alertmanager posts firing alerts to
`/v1/alerts/alertmanager`. Slack button presses arrive at
`/v1/integrations/slack/actions`. Every answer streams back over SSE as typed
events, defined once in [`leadsman-protocol`](packages/leadsman-protocol/).

A coordinator plans the investigation and hands narrow questions to
subagents. When a fault matches one of the 27 playbooks (CrashLoopBackOff,
OOMKilled, pending PVC, expired TLS certificate, blocking NetworkPolicy and
others), the agent follows its checklist instead of guessing. The sensorium
watches the cluster in the background, so detectors can open an
investigation before anyone asks.

## Safety model

An agent that can run `kubectl` needs limits in code, not in the prompt.

1. **Roles.** Every API key maps to `readonly`, `operator` or `admin`. A
   `readonly` key has its writes rejected before the agent sees them.
2. **Blocked scope.** `KUBECTL_BLOCKED_NAMESPACES` and
   `KUBECTL_BLOCKED_RESOURCES` are off limits to writes for every role.
   `KUBECTL_ALLOWED_CONTEXTS` pins which clusters it may touch.
3. **Dry-run first.** A mutation is sent with server-side `--dry-run` and the
   diff is shown before approval.
4. **Human in the loop.** `operator` and `admin` writes stop at an approval
   prompt. Nothing runs until a person approves it.
5. **GitOps aware.** If Argo CD or Flux owns the object, a live edit would be
   reverted. Leadsman opens a pull request against `GITOPS_REPO_URL` instead.
6. **Verified recovery.** After a fix, it polls the workload for
   `APPROVAL_VERIFY_RECOVERY_SECONDS` and reports whether it recovered.
7. **Untrusted telemetry.** Logs, events and annotations are treated as data.
   Text inside them that looks like an instruction is not followed.
8. **Audit chain.** Actions are written to a hash-chained log in PostgreSQL,
   which can be exported and verified offline.

## Autonomy levels

How far Leadsman goes on its own is set per namespace.

| Level | Name | What it does |
|---|---|---|
| `A0` | Observe | Detectors fire and findings are logged. No investigation. |
| `A1` | Investigate | A firing detector opens an investigation and publishes a report. No changes. |
| `A2` | Propose | The investigation may propose a fix. Running it needs approval. |
| `A3` | Auto-fix | Runs without approval, only for allowlisted playbook and namespace pairs. Always verified after. |

```bash
AUTONOMY_LEVEL=A1
AUTONOMY_NAMESPACE_LEVELS="prod=A0,dev=A2"
AUTONOMY_A3_ALLOWLIST="CrashLoopBackOff/dev,ImagePullBackOff/staging"
```

Blocked namespaces are pinned to `A0`. Cluster-scoped objects such as Nodes
are capped at `A1`, so they are never changed unattended.

## Local setup

You need Python 3.12+ with [uv](https://docs.astral.sh/uv/), a kubeconfig,
and an LLM key (OpenAI, Azure OpenAI, Anthropic, Qwen) or a local model.

```bash
git clone https://github.com/ahmad-bensalah/Leadsman.git
cd Leadsman
uv sync
uv run leadsman init     # setup wizard: LLM, database, cluster
uv run leadsman serve    # API on http://localhost:8000
```

No cluster yet? Create a two-node Kind cluster:

```bash
uv run leadsman kind-setup
```

<details>
<summary>Run with Docker Compose</summary>

```bash
cp .env.example .env
docker compose up -d                          # server + PostgreSQL
docker compose --profile monitoring up -d     # + Prometheus, Grafana, Loki
docker compose --profile tracing up -d        # + Langfuse
```

| Service | URL |
|---|---|
| Leadsman API | http://localhost:8000 (`/healthz`) |
| Prometheus | http://localhost:9090 |
| Loki | http://localhost:3100 |
| Langfuse | http://localhost:3001 |

</details>

<details>
<summary>Deploy with Helm</summary>

The chart is in [`deploy/helm/`](deploy/helm/). It ships example values for
Kind, AKS, EKS, GKE, Alibaba Cloud, Hetzner and plain VMs, plus Grafana
dashboards, a ServiceMonitor and a NetworkPolicy.

```bash
helm install leadsman deploy/helm/leadsman -f deploy/helm/leadsman/values-kind.yaml
```

</details>

<details>
<summary>Connect Alertmanager and Slack</summary>

Alertmanager:

```yaml
receivers:
  - name: leadsman
    webhook_configs:
      - url: http://leadsman:8000/v1/alerts/alertmanager
```

Slack:

1. Create a Slack app with a bot token.
2. Set `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET` and `SLACK_APPROVAL_CHANNEL`.
3. Point Interactive Components at `/v1/integrations/slack/actions`.
4. Map Slack users to roles with `SLACK_RBAC_MAPPING`.

</details>

## Server commands

| Command | Does |
|---|---|
| `leadsman init` | Interactive setup wizard |
| `leadsman serve` | Start the API server |
| `leadsman status` | Show configuration and connectivity |
| `leadsman set KEY=VALUE` | Change one config value |
| `leadsman db-init` | Create the database schema |
| `leadsman kind-setup` | Create a local Kind cluster |
| `leadsman chain-export` / `chain-verify-export` | Archive and verify the audit chain |
| `leadsman service` | Run the server as a background service |

Inside the terminal client, `/approve` and `/deny` answer a pending change,
`/ns` switches namespace, `/cost` shows token spend and `/help` lists the rest.

## Configuration

The variables you are most likely to change:

| Variable | Purpose |
|---|---|
| `LLM_PROVIDER` | `openai`, `azure`, `anthropic` or `local`. Qwen runs through `openai` with `OPENAI_BASE_URL`. |
| `OPENAI_API_KEY`, `AZURE_OPENAI_*` | Model credentials |
| `DATABASE_URL` or `POSTGRES_*` | PostgreSQL. Set `USE_SQLITE=true` for quick local runs. |
| `KUBECONFIG_PATH`, `KUBECTL_ALLOWED_CONTEXTS` | Which cluster, and which contexts are allowed |
| `KUBECTL_BLOCKED_NAMESPACES` | Namespaces no role may write to |
| `PROMETHEUS_URL`, `LOKI_URL` | Metrics and logs for the investigation |
| `GITOPS_PR_ENABLED`, `GITOPS_REPO_URL`, `GITOPS_TOKEN` | PR routing for GitOps-managed objects |
| `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET` | Slack approvals |
| `AUTONOMY_LEVEL` | Default autonomy, `A0` to `A3` |

**Never commit `.env`.**

## Benchmarks

Five faults you can inject into a Kind cluster and reset afterwards:

| Scenario | Fault |
|---|---|
| `imagepullbackoff` | A bad image tag |
| `oomkill` | A memory limit below what the app needs |
| `crashloop` | A broken container command |
| `service_selector` | A Service whose selector matches no pods |
| `gitops_conflict` | A fix on an object owned by Argo CD or Flux |

```bash
uv run python scripts/run_benchmark.py --dry-run
uv run python scripts/run_benchmark.py --scenario oomkill
```

## Verification

```bash
uv run pytest tests/
uv run ruff check packages/
```

## Layout

| Path | Contents |
|---|---|
| [`packages/leadsman-server/`](packages/leadsman-server/) | FastAPI app, LangGraph agent, playbooks, tools, memory, detectors |
| [`packages/leadsman-cli/`](packages/leadsman-cli/) | Terminal client and its docs |
| [`packages/leadsman-protocol/`](packages/leadsman-protocol/) | Typed SSE event format shared by server and clients |
| [`packages/leadsman-web/`](packages/leadsman-web/) | Web console in React and Vite |
| [`deploy/`](deploy/) | Helm charts, Kind configs, Compose monitoring |
| [`benchmarks/`](benchmarks/) | Fault injection and reset scripts |
| [`scripts/`](scripts/) | Setup, probes, demo recording, doc checks |
| [`tests/`](tests/) | Unit and integration tests |

## Built with

Python 3.12, FastAPI, LangGraph, LangChain, PostgreSQL, kubectl, Helm,
Prometheus, Loki, Grafana, Langfuse, React, Vite, Docker Compose and Kind.

## Limits

- Not yet run end to end in this repository. See the note at the top.
- About 880 tests fail and 950 error, mostly from two code bugs carried over
  from upstream (`admit()` signature, missing `_positional_tokens`) and test
  paths from the old multi-version layout.
- Investigations need an LLM. Diagnosis quality depends on the model.
- `A3` auto-fix is only as safe as its allowlist. Keep production at `A0`
  to `A2`.
- The Compose stack is for local use. It has default passwords and no TLS.

## Credits

Leadsman is built on [KubeIntellect](LICENSE) by Mohsen Seyedkazemi Ardebili,
under the MIT license. Maintained by
[Ahmad Bensalah](https://github.com/ahmad-bensalah).

## License

[MIT](LICENSE).
