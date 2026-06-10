"""
Loguru configuration for the OCI retry launcher.

Centralises logging so every module shares the same stdout + daily file sinks
under ./logs/.
"""

from __future__ import annotations

import sys
from pathlib import Path

from loguru import logger


class LoggingConfigurator:
    """
    Configures loguru sinks for the application.

    Attributes:
        logs_dir: Directory where daily UTC log files are written.
    """

    def __init__(self, logs_dir: Path | None = None) -> None:
        self.logs_dir: Path = logs_dir or Path("logs")

    def configure(self) -> None:
        """Remove default handler and attach stdout + daily file sinks."""
        logger.remove()

        self.logs_dir.mkdir(parents=True, exist_ok=True)

        # One file per UTC day; loguru opens a new path when the date token changes.
        log_filename: str = str(self.logs_dir / "{time:YYYYMMDD!UTC}.log")

        args: dict = {
            "backtrace": False,
            "level": "DEBUG",
            "colorize": True,
            "serialize": False,
        }
        loc_format: str = "{module}.{function} @ {name} L{line}"

        log_format_stdout: str = (
            "<level>{time:HH:mm:ss.SSS!UTC} | %s</level>" % loc_format
        )
        logger.add(
            sys.stdout,
            format=f"[{log_format_stdout}] {{message}}",
            **args,
        )

        log_format_file: str = (
            "{time:YYYY-MM-DD HH:mm:ss.SSS!UTC} | %s | {level}" % loc_format
        )
        logger.add(
            log_filename,
            format=f"[{log_format_file}] {{message}}",
            backtrace=False,
            level="DEBUG",
            colorize=False,
            serialize=False,
        )
