"""Hosted public entrypoint.

The published DemoSat sandbox loads this module. It turns sandbox mode on
before the FastAPI app is imported, so a hosted process cannot open a
private project store or call outbound connectors. Local `python -m verireq`
does not import this module.
"""
from __future__ import annotations

import os

os.environ["VERIREQ_SANDBOX"] = "1"

from .app import app

__all__ = ["app"]
