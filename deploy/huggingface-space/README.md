---
title: Leadsman
emoji: ☸️
colorFrom: indigo
colorTo: blue
sdk: gradio
sdk_version: 6.33.0
app_file: app.py
pinned: true
license: mit
short_description: Replay synthetic Kubernetes incidents from an AI SRE
models: []
datasets:
  - mskazemi/leadsman-synthetic-incidents
tags:
  - kubernetes
  - devops
  - sre
  - agents
  - langgraph
  - observability
  - aiops
  - multi-agent
---

# ☸️ Leadsman — Human-governed AI SRE for Kubernetes

[Leadsman](https://github.com/ahmad-bensalah/Leadsman) answers questions about a Kubernetes
cluster by querying **kubectl**, **Prometheus** (PromQL) and **Loki** (LogQL). Changes to the
cluster wait for your approval unless you turn on auto-approval, and role-based access control
limits what a key may do. **You host it yourself.**

## What this Space is

An **incident replay**. It walks through 24 synthetic incidents from the
[`leadsman-synthetic-incidents`](https://huggingface.co/datasets/mskazemi/leadsman-synthetic-incidents)
dataset: the question, the read-only evidence, the diagnosis and the proposed fix.

The incidents are hand-templated. Nothing here runs against a cluster, asks a model or collects
what you type, and a replay is not a sample of the product's answers. For a recording of a real
`ld` session, see [leadsman.com/demo](https://leadsman.com/demo).

## Run it on your own cluster

You need Python 3.12 or later and an OpenAI or Azure OpenAI API key.

```bash
pip install leadsman
leadsman init      # setup wizard
leadsman serve     # API server on :8000
```

Then, in a second terminal:

```bash
ld -q "why is my api-server pod crashlooping?"
```

Container, Docker Compose and Helm instructions are in the
[quick start](https://github.com/ahmad-bensalah/Leadsman#quick-start).

## Links

- **Website** — <https://leadsman.com/>
- **Source** — <https://github.com/ahmad-bensalah/Leadsman>
- **PyPI** — [`leadsman`](https://pypi.org/project/leadsman/) · [`leadsman-cli`](https://pypi.org/project/leadsman-cli/)
- **Dataset** — [`leadsman-synthetic-incidents`](https://huggingface.co/datasets/mskazemi/leadsman-synthetic-incidents) (MIT)
- **Paper** — [*Journal of Grid Computing*, 10.1007/s10723-026-09837-6](https://doi.org/10.1007/s10723-026-09837-6)
  · [arXiv:2509.02449](https://arxiv.org/abs/2509.02449)

Created and maintained by **[Mohsen Seyedkazemi Ardebili](https://github.com/MSKazemi)**.

## Citation

```bibtex
@article{seyedkazemiardebili2026leadsman,
  title     = {Leadsman: A Modular LLM-Orchestrated Agent Framework for
               End-to-End Kubernetes Management},
  author    = {Seyedkazemi Ardebili, Mohsen and Bartolini, Andrea},
  journal   = {Journal of Grid Computing},
  publisher = {Springer},
  volume    = {24},
  number    = {3},
  year      = {2026},
  doi       = {10.1007/s10723-026-09837-6},
  issn      = {1572-9184}
}
```
