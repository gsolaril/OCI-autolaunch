"""
Abstract base for configuration loaders.

Provides a shared contract so auth and instance config loaders can be
treated polymorphically by the application orchestrator.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Generic, TypeVar

# Generic type variable for the dataclass each concrete loader returns.
T = TypeVar("T")


class BaseConfigLoader(ABC, Generic[T]):
    """
    Base class for file-based configuration loaders.

    Attributes:
        config_path: Filesystem path to the configuration file being loaded.
    """

    def __init__(self, config_path: Path) -> None:
        self.config_path: Path = config_path

    @abstractmethod
    def load(self) -> T:
        """Read, parse, and validate configuration from disk."""
        ...

    def _ensure_file_exists(self) -> None:
        """Raise FileNotFoundError when the config file is missing."""
        if not self.config_path.is_file():
            raise FileNotFoundError(
                f"Configuration file not found: {self.config_path}"
            )
