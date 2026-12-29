#!/usr/bin/env python3
"""Run the read-only local LiteLLM Proxy diagnostic."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from xgpt_os.providers.litellm_diagnostics import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
