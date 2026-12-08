# Re-export shim — real implementation is in leadsman_cli.core.config
from leadsman_cli.core.config import (  # noqa: F401
    CONFIG_DIR,
    LOG_FILE,
    Config,
    load_config,
    setup_logging,
    validate_config,
)
