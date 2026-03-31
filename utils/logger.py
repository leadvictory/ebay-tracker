"""Logging setup for eBay Purchase Tracker."""
import logging
import sys
from pathlib import Path

import config

LOG_DIR = config.LOGS_DIR
LOG_FILE = LOG_DIR / "ebay_tracker.log"
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def get_logger(name: str, level: int = logging.INFO) -> logging.Logger:
    """Return a logger that writes to console and log file."""
    log = logging.getLogger(name)
    if log.handlers:
        return log
    log.setLevel(level)
    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    # Console
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(formatter)
    log.addHandler(ch)
    # File
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setFormatter(formatter)
    log.addHandler(fh)
    return log
