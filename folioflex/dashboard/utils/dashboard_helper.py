"""
Utilities for app.

Provides functions for common used functions in app.
"""

import datetime

from folioflex.utils import custom_logger

logger = custom_logger.setup_logging(__name__)


def unix_time_millis(dt):
    """Convert unix timestamp to seconds."""
    epoch = datetime.datetime.utcfromtimestamp(0)
    return (dt - epoch).total_seconds()
