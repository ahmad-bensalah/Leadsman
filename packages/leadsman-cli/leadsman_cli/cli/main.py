#!/usr/bin/env python3
"""
leadsman-cli — interactive terminal interface for the leadsman-cli API.

Usage:
  ld                          # interactive REPL
  ld --query "get all pods"   # single query and exit
  ld --url https://leadsman.example.com   # your server (default: http://localhost:8000)
  ld --backend openai         # talk directly to OpenAI (bypass leadsman-cli server)
  ld --backend azure          # talk directly to Azure OpenAI
  ld --profile prod           # load ~/.leadsman-cli/profiles/prod.env on top of defaults
  ld --context prod-cluster   # kubectl context prepended to every query
  ld help                     # list all `ld <command>` subcommands
  ld config show              # list effective config keys with their source
  ld config set KEY=VAL       # persist a value to ~/.leadsman-cli/.env
  ld config reset [KEY]       # remove KEY (or wipe ~/.leadsman-cli/.env when no KEY)
  ld config profile list      # list profiles in ~/.leadsman-cli/profiles/
  ld config profile new NAME  # create a new profile template
  ld findings                 # detector findings (zero-token detection feed)
  ld digest                   # what the watchtower did while you were away
  ld replay <session-id>      # replay a recorded session (flight recorder)
  ld postmortem <session-id>  # grounded incident postmortem for a session
  ld detector new "..."       # author a natural-language detector
  ld preference               # view/set remembered user preferences
  ld v5-status                # v5 trust-plane status (flags, kill switch, spend cap)
  ld completion bash          # print a shell completion script (bash|zsh|fish)
  ld --no-stream              # disable streaming
  ld --user-id myuser         # set persistent user ID
  ld --no-banner              # suppress logo (screen recording)
  ld --api-key <key>          # authenticate with an API key
  ld --ca-cert /path/cert.pem # custom CA cert for TLS
  ld --output plain           # plain text output (no markdown)
  ld --debug                  # show raw HTTP requests/responses
  ld --version                # print version and exit
  ld --user-name Alice        # your display name in the prompt (default: You)
  ld --agent-name MyBot       # assistant name in saved conversations (default: leadsman-cli)
  ld --list                   # list recent sessions and exit
  ld --search "pod crash"     # full-text search across session history and exit
  ld --session-id <id>        # resume a previous session by ID (replays stored transcript)
  ld --model gpt-4o           # override model name sent in requests
  ld --no-health-check        # skip startup health check (useful for web/scripted contexts)

Environment variables:
  LEADSMAN_CLI_URL=http://...                 # set API URL
  LEADSMAN_CLI_API_KEY=...                    # set API key (required when server auth is enabled)
  LEADSMAN_CLI_MODEL=leadsman-v2         # model name sent in requests
  LEADSMAN_CLI_SKIP_HEALTH_CHECK=true         # skip startup health check
  LEADSMAN_CLI_BACKEND=leadsman-cli|openai|azure    # select backend
  LEADSMAN_CLI_OPENAI_API_KEY=sk-...          # used when backend=openai
  LEADSMAN_CLI_AZURE_OPENAI_API_KEY=...       # used when backend=azure
  LEADSMAN_CLI_AZURE_OPENAI_ENDPOINT=https://my-resource.openai.azure.com
  LEADSMAN_CLI_AZURE_OPENAI_DEPLOYMENT=my-deployment
  LEADSMAN_CLI_CONTEXT=prod-cluster           # initial kubectl context
  LEADSMAN_CLI_PROFILE=prod                   # load ~/.leadsman-cli/profiles/prod.env
  LEADSMAN_CLI_PLUGIN_DIR=~/.leadsman-cli/plugins   # override plugin directory

Config (~/.leadsman-cli/.env or ./.env):
  LEADSMAN_CLI_URL=http://localhost:8000
  LEADSMAN_CLI_API_KEY=                  # required only when server auth is enabled
  LEADSMAN_CLI_MODEL=leadsman-v2
  LEADSMAN_CLI_TIMEOUT=120
  LEADSMAN_CLI_STREAM=true
  LEADSMAN_CLI_OUTPUT=rich               # rich | plain
  LEADSMAN_CLI_LOG_LEVEL=INFO            # DEBUG | INFO | WARNING | ERROR
  LEADSMAN_CLI_USER_NAME=You
  LEADSMAN_CLI_AGENT_NAME=leadsman-cli
  LEADSMAN_CLI_COST_PER_1K_PROMPT=0.003      # override cost rate for /tokens
  LEADSMAN_CLI_COST_PER_1K_COMPLETION=0.006  # override cost rate for /tokens
  LEADSMAN_CLI_LOGO=Leadsman            # custom banner logo (use \\n for newlines)
  LEADSMAN_CLI_TAGLINE=© 2025 Acme Corp     # custom tagline / copyright line

In-REPL commands:
  /new                    — start a new conversation (new conversation ID)
  /id                     — show current conversation ID
  /state                  — show current session state in one line
  /clear                  — clear the terminal screen
  /save [file]            — save conversation to markdown file
  /ns <name>              — set active namespace (/ns with no arg clears it)
  /context <n>            — set kubectl context (/context with no arg lists/clears)
  /profile                — list profiles
  /profile new <n>        — create a profile .env from template
  /profile show <n>       — print a profile's contents
  /profile delete <n>     — delete a profile file
  /profile <n>            — show restart command to activate profile <n>
  /config                 — show effective config with each value's source
  /config set KEY=VAL     — persist KEY=VAL to ~/.leadsman-cli/.env
  /config reset [KEY]     — remove KEY (or wipe the whole file when no KEY)
  /plugins                — list loaded plugin commands
  /sessions               — interactive picker: ↑/↓ + Enter to resume a past session
  /resume                 — alias for /sessions
  /list                   — print recent sessions as a table (no picker)
  /forget                 — delete current session from local history
  /tokens                 — show token counts and estimated cost for this session
  /cost                   — alias for /tokens
  /search <q>             — full-text search across all past sessions
  /branch                 — fork this conversation at the current point
  /branches               — list all forks of this session
  /title <text>           — rename the current session
  /config set url=<URL>   — change the backend URL (saves to ~/.leadsman-cli/.env)
  /version                — print the installed leadsman-cli version
  /approve                — approve a pending HITL action
  /deny                   — deny a pending HITL action
  /help [topic]           — help overview, or drill into a topic (e.g. /help sessions)
  /quit                   — exit

Keyboard shortcuts:
  Enter          — send message
  Alt+Enter      — insert newline (for multi-line messages)
  Esc → Enter    — insert newline (universal fallback)
  Tab            — auto-complete slash commands, /context, /profile, /ns, and /save paths
                   (suggestions also pop up as you type "/")

Attaching files:
  @file.yaml                 — embed a file's contents in your message
  @~/path/to/file.json       — home-relative paths supported
  @"path/with spaces.txt"    — quote paths that contain spaces
  what is wrong? @pod.yaml   — use anywhere in a message; multiple files per message ok
  Supported: yaml, json, py, sh, go, tf, toml, js, ts, txt, log, and more (100 KB limit)
"""

import argparse
import os
import sys
import uuid
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from urllib.parse import urlparse

from leadsman_cli.cli import subcommands as _subcommands
from leadsman_cli.cli.renderer import (
    _print_sessions_table,
    console,
    format_search_results,
    print_store_failure,
    set_custom_logo,
    set_custom_tagline,
    set_output_plain,
)
from leadsman_cli.cli.repl import ReplConfig, run_repl
from leadsman_cli.cli.store import list_sessions as _list_sessions
from leadsman_cli.cli.store import search_sessions as _search_sessions
from leadsman_cli.core.backends import BackendSpec, resolve_backend
from leadsman_cli.core.config import DEFAULT_URL, load_config, setup_logging
from leadsman_cli.core.session import load_or_create_user_id as _load_or_create_user_id
from leadsman_cli.core.transport import set_debug
from leadsman_cli.invocation import as_invoked, command_name
from leadsman_cli.transport import non_stream_query, stream_query

try:
    __version__ = _pkg_version("leadsman-cli")
except PackageNotFoundError:
    __version__ = "unknown"


def _peek_flag(argv: list[str], flag: str) -> str | None:
    """Find ``--flag value`` or ``--flag=value`` in argv without consuming it.

    Used for options that must be resolved before argparse (e.g. --profile,
    which changes how load_config() reads .env files).
    """
    for i, arg in enumerate(argv):
        if arg == flag and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith(f"{flag}="):
            return arg[len(flag) + 1:]
    return None


# ── Single-query mode ─────────────────────────────────────────────────────────

def run_single_query(
    url: str,
    query: str,
    stream: bool,
    user_id: str | None = None,
    api_key: str | None = None,
    ca_cert: str | None = None,
    timeout: float = 120.0,
    model: str = "leadsman-v2",
    *,
    chat_path: str = "/v1/chat/completions",
    auth_scheme: str = "bearer",
    auto_approve: bool = False,
    agent_name: str = "leadsman-cli",
) -> bool:
    """Run one non-interactive query.

    Returns ``True`` when the server actually answered (or paused for HITL
    approval), ``False`` when it did not. Both transports signal every failure
    path — 401, non-200, invalid JSON, retries exhausted, **and a stream that
    died mid-turn** — by returning empty text, so an empty answer is the uniform
    "this did not work" signal. That last one was the exception until 2026-08-19:
    a crashed stream delivers its reason as ordinary content, so it arrived here
    as a non-empty answer and this returned ``True``. The
    caller turns that into a non-zero exit status: ``ld -q`` is used in scripts
    and CI, where a failure that exits 0 is indistinguishable from an answer.
    """
    conversation_id = str(uuid.uuid4())
    if user_id is None:
        user_id = _load_or_create_user_id()
    messages = [{"role": "user", "content": query}]

    if stream:
        text, hitl_pending, _action_id, _usage = stream_query(
            url, messages, conversation_id, user_id,
            api_key=api_key, ca_cert=ca_cert, timeout=timeout, model=model,
            chat_path=chat_path, auth_scheme=auth_scheme, auto_approve=auto_approve,
            agent_name=agent_name)
    else:
        text, hitl_pending, _action_id, _usage = non_stream_query(
            url, messages, conversation_id, user_id,
            api_key=api_key, ca_cert=ca_cert, timeout=timeout, model=model,
            chat_path=chat_path, auth_scheme=auth_scheme, agent_name=agent_name)

    return bool(text) or hitl_pending


# ── Entry point ───────────────────────────────────────────────────────────────

def _print_commands() -> None:
    """Print the ``ld <command>`` listing (for ``ld help`` / ``ld commands``)."""
    console.print(as_invoked(
        "[bold]leadsman-cli commands[/bold]  —  run [cyan]ld <command> -h[/cyan] for details\n"
    ))
    for name, desc in _subcommands.describe():
        console.print(f"  [cyan]{name:<11}[/cyan] {desc}")
    console.print(as_invoked(
        "\nRun [cyan]ld[/cyan] with no command for the interactive REPL, "
        "or [cyan]ld -q \"...\"[/cyan] for a one-shot query."
    ))


def _unknown_command(name: str) -> None:
    """Friendly 'unknown command' message with a 'did you mean' suggestion."""
    console.print(f"[red]Unknown command:[/red] [bold]{name}[/bold]")
    matches = _subcommands.suggest(name)
    if matches:
        hint = matches[0] if len(matches) == 1 else ", ".join(matches)
        console.print(f"Did you mean: [cyan]{hint}[/cyan]?")
    console.print(
        f"Run [cyan]{command_name()} help[/cyan] for the command list, or "
        f'[cyan]{command_name()} -q "{name}"[/cyan] to ask a question.'
    )


def main() -> None:
    # Subcommands (`ld config ...`, `ld findings ...`, ...) are dispatched from a
    # central registry before argparse, so we don't thread every flag through the
    # subcommand parsers. The registry also feeds `ld --help` and `ld help`.
    argv = sys.argv[1:]
    if argv and not argv[0].startswith("-"):
        first = argv[0]
        runner = _subcommands.get_runner(first)
        if runner is not None:
            sys.exit(runner(argv[1:]))
        if _subcommands.is_help_alias(first):
            _print_commands()
            sys.exit(0)
        # A bare non-flag token is neither a query (use -q or the REPL) nor a
        # known command — guide the user instead of dumping raw argparse usage.
        _unknown_command(first)
        sys.exit(2)

    # --profile must be applied before load_config() so the profile's .env
    # contributes to defaults. Detect it early.
    _peek_profile = _peek_flag(sys.argv[1:], "--profile")
    if _peek_profile:
        import os as _os
        _os.environ["LEADSMAN_CLI_PROFILE"] = _peek_profile

    # Load config file first so CLI args can override it
    cfg = load_config()

    parser = argparse.ArgumentParser(
        prog=command_name(),
        description=as_invoked(
            "leadsman-cli — chat with your Kubernetes cluster.\n\n"
            "Commands (run `ld <command> -h` for details):\n"
            f"{_subcommands.help_block()}\n\n"
            "With no command, ld opens the interactive REPL; the options below "
            "apply to the REPL and to `-q` one-shot queries."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=as_invoked(__doc__ or ""),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"leadsman-cli {__version__}",
    )
    parser.add_argument(
        "--url",
        default=cfg.url,
        help=(
            "leadsman-cli API base URL "
            f"(env: LEADSMAN_CLI_URL, config: url, default: {DEFAULT_URL})"
        ),
    )
    parser.add_argument(
        "--query", "-q",
        default=None,
        help="Run a single query and exit (non-interactive mode)",
    )
    parser.add_argument(
        "--no-stream",
        action="store_true",
        default=not cfg.stream,
        help="Disable streaming — wait for full response",
    )
    parser.add_argument(
        "--conversation-id",
        default=None,
        help="Resume an existing conversation by ID",
    )
    parser.add_argument(
        "--session-id",
        default=None,
        metavar="ID",
        help=(
            "Resume a previous session by ID (loads history from local store "
            "and replays the transcript in the terminal)"
        ),
    )
    parser.add_argument(
        "--list",
        action="store_true",
        default=False,
        help="List recent sessions and exit (no server connection needed)",
    )
    parser.add_argument(
        "--search",
        default=None,
        metavar="QUERY",
        help="Full-text search across session history and exit (no server connection needed)",
    )
    parser.add_argument(
        "--user-id",
        default=None,
        metavar="ID",
        help=(
            "User ID to send with requests (persisted to ~/.leadsman-cli/user-id). "
            "Reads from ~/.leadsman-cli/user-id if not supplied."
        ),
    )
    parser.add_argument(
        "--no-banner", "--quiet",
        dest="quiet",
        action="store_true",
        default=False,
        help="Suppress logo and header panel (useful for screen recordings)",
    )
    parser.add_argument(
        "--api-key",
        default=cfg.api_key,
        metavar="KEY",
        help="API key for authentication (env: LEADSMAN_CLI_API_KEY, config: api_key)",
    )
    parser.add_argument(
        "--ca-cert",
        default=None,
        metavar="PATH",
        help="Path to custom CA certificate bundle for TLS verification",
    )
    parser.add_argument(
        "--output",
        choices=["rich", "plain"],
        default=cfg.output,
        help="Output format: 'rich' (default, markdown rendering) or 'plain' (raw text)",
    )
    parser.add_argument(
        "--user-name",
        default=cfg.user_name,
        metavar="NAME",
        help=(
            "Display name for you in the prompt and saved conversations "
            "(env: LEADSMAN_CLI_USER_NAME, config: user_name, default: You)"
        ),
    )
    parser.add_argument(
        "--agent-name",
        default=cfg.agent_name,
        metavar="NAME",
        help=(
            "Display name for the assistant in saved conversations "
            "(env: LEADSMAN_CLI_AGENT_NAME, config: agent_name, default: leadsman-cli)"
        ),
    )
    parser.add_argument(
        "--model",
        default=cfg.model,
        help=(
            "Model name to send in requests "
            "(env: LEADSMAN_CLI_MODEL, config: model, default: leadsman-v2)"
        ),
    )
    parser.add_argument(
        "--no-health-check",
        dest="skip_health_check",
        action="store_true",
        default=cfg.skip_health_check,
        help=(
            "Skip the startup health check and retry loop — go straight to the prompt. "
            "(env: LEADSMAN_CLI_SKIP_HEALTH_CHECK)"
        ),
    )
    parser.add_argument(
        "--debug", "--verbose",
        dest="debug",
        action="store_true",
        default=False,
        help=(
            "Enable debug mode: log raw HTTP requests/responses to stderr "
            "and ~/.leadsman-cli/leadsman-cli.log"
        ),
    )
    parser.add_argument(
        "--backend",
        choices=["leadsman-cli", "openai", "azure"],
        default=cfg.backend,
        help=(
            "Select the backend: 'leadsman-cli' (default, uses --url), "
            "'openai' (direct OpenAI), or 'azure' (Azure OpenAI). "
            "(env: LEADSMAN_CLI_BACKEND)"
        ),
    )
    parser.add_argument(
        "--openai-api-key",
        default=cfg.openai_api_key,
        metavar="KEY",
        help="OpenAI API key (env: LEADSMAN_CLI_OPENAI_API_KEY). Used when --backend=openai.",
    )
    parser.add_argument(
        "--openai-endpoint",
        default=cfg.openai_endpoint,
        metavar="URL",
        help=(
            "OpenAI-compatible endpoint (env: LEADSMAN_CLI_OPENAI_ENDPOINT, "
            "default: https://api.openai.com). Used when --backend=openai."
        ),
    )
    parser.add_argument(
        "--azure-openai-api-key",
        default=cfg.azure_openai_api_key,
        metavar="KEY",
        help="Azure OpenAI key (env: LEADSMAN_CLI_AZURE_OPENAI_API_KEY).",
    )
    parser.add_argument(
        "--azure-openai-endpoint",
        default=cfg.azure_openai_endpoint,
        metavar="URL",
        help=(
            "Azure OpenAI resource endpoint, e.g. https://my-res.openai.azure.com "
            "(env: LEADSMAN_CLI_AZURE_OPENAI_ENDPOINT)."
        ),
    )
    parser.add_argument(
        "--azure-openai-deployment",
        default=cfg.azure_openai_deployment,
        metavar="NAME",
        help=(
            "Azure OpenAI deployment name — NOT the model name "
            "(env: LEADSMAN_CLI_AZURE_OPENAI_DEPLOYMENT)."
        ),
    )
    parser.add_argument(
        "--profile",
        default=None,
        metavar="NAME",
        help=(
            "Load ~/.leadsman-cli/profiles/<NAME>.env on top of the normal config "
            f"(env: LEADSMAN_CLI_PROFILE). Use '{command_name()} config profile list' "
            "to see available profiles."
        ),
    )
    parser.add_argument(
        "--context",
        default=cfg.kube_context,
        metavar="NAME",
        help=(
            "kubectl context to target — prepended to every query as "
            "[context: kube_context=...] (env: LEADSMAN_CLI_CONTEXT)."
        ),
    )
    parser.add_argument(
        "--auto-approve",
        dest="auto_approve",
        action="store_true",
        default=False,
        help=(
            "Skip HITL approval prompts — all destructive operations are executed "
            "automatically without asking for confirmation. Use for testing only."
        ),
    )

    args = parser.parse_args()

    # ── Logging ───────────────────────────────────────────────────────────────
    setup_logging(log_level=cfg.log_level, debug=args.debug)
    if args.debug:
        set_debug(True)

    stream = not args.no_stream
    user_id = _load_or_create_user_id(args.user_id)

    if args.output == "plain":
        set_output_plain(True)

    # Apply banner customisation from config
    set_custom_logo(cfg.logo)
    set_custom_tagline(cfg.tagline)

    # Fold CLI args back into cfg so resolve_backend() sees everything
    cfg.url                     = args.url
    cfg.api_key                 = args.api_key
    cfg.model                   = args.model
    cfg.backend                 = args.backend
    cfg.openai_api_key          = args.openai_api_key
    cfg.openai_endpoint         = args.openai_endpoint
    cfg.azure_openai_api_key    = args.azure_openai_api_key
    cfg.azure_openai_endpoint   = args.azure_openai_endpoint
    cfg.azure_openai_deployment = args.azure_openai_deployment
    cfg.kube_context            = args.context

    backend: BackendSpec = resolve_backend(cfg)

    # Warn on plain-HTTP connections to non-local hosts (only for leadsman-cli backend;
    # OpenAI/Azure are https and the user owns the endpoint choice).
    if backend.kind == "leadsman-cli":
        parsed_url = urlparse(backend.url)
        if parsed_url.scheme == "http":
            host = parsed_url.hostname or ""
            if host not in ("localhost", "127.0.0.1", "::1", ""):
                console.print(
                    f"[yellow]Warning:[/yellow] connecting over plain HTTP to "
                    f"[bold]{backend.url}[/bold] — consider using HTTPS in production."
                )

    if args.list:
        _print_sessions_table(_list_sessions(20))
        return

    if args.search:
        results = _search_sessions(args.search, limit=20)
        if results:
            format_search_results(results)
        elif not print_store_failure():
            console.print(f"[dim]No sessions matched '{args.search}'.[/dim]")
        return

    # For non-leadsman-cli backends, there's no /healthz endpoint — skip by default
    skip_health = args.skip_health_check or backend.health_path is None

    if args.query:
        answered = run_single_query(
            backend.url, args.query, stream,
            user_id=user_id, api_key=backend.api_key, ca_cert=args.ca_cert,
            timeout=cfg.timeout, model=backend.model,
            chat_path=backend.chat_path, auth_scheme=backend.auth_scheme,
            auto_approve=args.auto_approve, agent_name=args.agent_name,
        )
        if not answered:
            sys.exit(1)
    else:
        run_repl(ReplConfig(
            url=backend.url,
            stream=stream,
            initial_conversation_id=args.conversation_id,
            initial_session_id=args.session_id,
            user_id=user_id,
            quiet=args.quiet,
            api_key=backend.api_key,
            ca_cert=args.ca_cert,
            query_timeout=cfg.timeout,
            health_timeout=cfg.health_timeout,
            namespace_timeout=cfg.namespace_timeout,
            startup_retry_timeout=cfg.startup_retry_timeout,
            startup_retry_interval=cfg.startup_retry_interval,
            skip_health_check=skip_health,
            user_name=args.user_name,
            agent_name=args.agent_name,
            model=backend.model,
            cost_prompt_override=cfg.cost_per_1k_prompt,
            cost_completion_override=cfg.cost_per_1k_completion,
            chat_path=backend.chat_path,
            auth_scheme=backend.auth_scheme,
            health_path=backend.health_path,
            backend_label=backend.label,
            kube_context=args.context,
            profile=os.environ.get("LEADSMAN_CLI_PROFILE"),
            auto_approve=args.auto_approve,
        ))


if __name__ == "__main__":
    main()
