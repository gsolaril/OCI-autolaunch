"""
Pre-flight validators that block accidental paid-tier usage.

Runs before any billable OCI API calls (LaunchInstance) are issued.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from loguru import logger

from src.config.instance_config import (
    ALLOWED_SHAPE,
    MAX_FREE_MEMORY_GBS,
    MAX_FREE_OCPUS,
    AppConfig,
)


class BaseValidator(ABC):
    """Common interface for startup validation steps."""

    @abstractmethod
    def validate(self, config: AppConfig) -> None:
        """Raise ValueError when validation fails."""
        ...


class CostSafetyValidator(BaseValidator):
    """
    Ensures instance settings stay within Always Free Ampere A1 limits.

    This is a defence-in-depth check in addition to AppConfigLoader validation.
    """

    def validate(self, config: AppConfig) -> None:
        instance = config.instance

        if instance.shape != ALLOWED_SHAPE:
            logger.error(
                "Refusing to run: unsupported shape '{}'. Only '{}' is allowed.",
                instance.shape,
                ALLOWED_SHAPE,
            )
            raise ValueError(f"Unsupported shape: {instance.shape}")

        for shape_set in instance.sets:
            if shape_set.ocpus > MAX_FREE_OCPUS:
                logger.error(
                    "Refusing to run: ocpus={} exceeds Always Free limit of {}.",
                    shape_set.ocpus,
                    MAX_FREE_OCPUS,
                )
                raise ValueError(
                    f"ocpus {shape_set.ocpus} exceeds Always Free limit"
                )

            if shape_set.memory_gbs > MAX_FREE_MEMORY_GBS:
                logger.error(
                    "Refusing to run: memory_gbs={} exceeds Always Free limit of {}.",
                    shape_set.memory_gbs,
                    MAX_FREE_MEMORY_GBS,
                )
                raise ValueError(
                    f"memory_gbs {shape_set.memory_gbs} exceeds Always Free limit"
                )

        sets_label = ", ".join(
            f"{s.ocpus}/{s.memory_gbs}GB" for s in instance.sets
        )
        logger.debug(
            "CostSafetyValidator passed for shape={}, sets=[{}].",
            instance.shape,
            sets_label,
        )
