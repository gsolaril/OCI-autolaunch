"""
Instance and retry configuration loader.

Reads config.json and validates Always Free Ampere A1 constraints before
any OCI API calls are made.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from src.config.base_loader import BaseConfigLoader

# Only shape supported by this project (Always Free Ampere A1 flex instance).
ALLOWED_SHAPE: str = "VM.Standard.A1.Flex"
MAX_FREE_OCPUS: int = 4
MAX_FREE_MEMORY_GBS: int = 24


@dataclass(frozen=True)
class ShapeSet:
    """One OCPU/RAM sizing pair tried during capacity retries."""

    ocpus: int
    memory_gbs: int


@dataclass(frozen=True)
class InstanceSettings:
    """
    Compute instance parameters sent to OCI's LaunchInstance API.

    Attributes:
        compartment_ocid: OCID of the compartment that owns (and bills) the instance.
        subnet_ocid: OCID of the VCN subnet where the instance's primary VNIC attaches.
                     Leave empty (or TODO placeholder) to resolve via subnet_name.
        subnet_name: Display name of an existing VCN subnet in the OCI Console
                     (e.g. natisubnet). Used when subnet_ocid is not set directly.
        availability_domain: Physical AD within the region (e.g. ME-DUBAI-1-AD-1).
        display_name: Human-readable instance name shown in the OCI Console.
        shape: Compute shape identifier (must be VM.Standard.A1.Flex).
        sets: Ordered OCPU/RAM pairs cycled through on each retry attempt.
        assign_public_ip: Whether the primary VNIC receives a public IPv4 address.
        ssh_public_key_path: Filesystem path to the SSH public key injected at boot.
        ssh_public_key: Raw public key contents placed in instance metadata.
    """

    compartment_ocid: str
    subnet_ocid: str
    subnet_name: str | None
    availability_domain: str
    display_name: str
    shape: str
    sets: tuple[ShapeSet, ...]
    assign_public_ip: bool
    ssh_public_key_path: Path
    ssh_public_key: str


@dataclass(frozen=True)
class RetrySettings:
    """
    Retry loop tuning for out-of-capacity errors.

    Attributes:
        interval_seconds: Mean sleep duration between launch attempts (seconds).
        interval_range_width: Total width of a uniform jitter range centred on
                              interval_seconds. Pause is drawn uniformly from
                              [mean - width/2, mean + width/2]. Use 0 for a fixed delay.
        max_attempts: 0 = retry forever; >0 = give up after N attempts.
    """

    interval_seconds: int
    interval_range_width: int
    max_attempts: int

    @property
    def is_infinite(self) -> bool:
        """True when the launcher should never stop retrying on capacity errors."""
        return self.max_attempts == 0

    def attempts_label(self, current: int) -> str:
        """Format attempt counter for logs, e.g. '3/inf' or '3/10'."""
        limit = "inf" if self.is_infinite else str(self.max_attempts)
        return f"{current}/{limit}"

    def sample_interval_seconds(self) -> float:
        """
        Draw the next pause duration from a uniform distribution.

        With mean=60 and range_width=20, pauses are uniform on [50, 70].
        """
        if self.interval_range_width <= 0:
            return float(self.interval_seconds)

        half_width: float = self.interval_range_width / 2.0
        low: float = max(1.0, self.interval_seconds - half_width)
        high: float = self.interval_seconds + half_width

        if low >= high:
            return float(self.interval_seconds)

        return random.uniform(low, high)


@dataclass(frozen=True)
class AppConfig:
    """Combined runtime configuration for instance creation and retries."""

    instance: InstanceSettings
    retry: RetrySettings


class AppConfigLoader(BaseConfigLoader[AppConfig]):
    """Loads and validates config.json."""

    REQUIRED_INSTANCE_KEYS = (
        "compartment_ocid",
        "availability_domain",
        "display_name",
        "shape",
        "assign_public_ip",
        "ssh_public_key_path",
    )
    REQUIRED_RETRY_KEYS = ("interval_seconds", "max_attempts")

    def load(self) -> AppConfig:
        self._ensure_file_exists()

        try:
            raw: dict = json.loads(self.config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"config.json is not valid JSON: {exc}") from exc

        if "instance" not in raw or "retry" not in raw:
            raise ValueError("config.json must contain 'instance' and 'retry' sections")

        instance_raw: dict = raw["instance"]
        retry_raw: dict = raw["retry"]

        self._validate_required_keys(instance_raw, self.REQUIRED_INSTANCE_KEYS, "instance")
        self._validate_required_keys(retry_raw, self.REQUIRED_RETRY_KEYS, "retry")
        self._validate_subnet_reference(instance_raw)

        instance = self._parse_instance(instance_raw)
        retry = self._parse_retry(retry_raw)

        sets_label = ", ".join(
            f"({s.ocpus}/{s.memory_gbs}GB)" for s in instance.sets
        )
        logger.info(
            "Cost safety checks: shape={}, sets=[{}] – "
            "within Always Free limits (Ampere A1).",
            instance.shape,
            sets_label,
        )

        return AppConfig(instance=instance, retry=retry)

    def _validate_required_keys(
        self, section: dict, required: tuple[str, ...], section_name: str
    ) -> None:
        missing = [key for key in required if key not in section]
        if missing:
            raise ValueError(
                f"Missing required keys in config.json '{section_name}': "
                f"{', '.join(missing)}"
            )

    @staticmethod
    def _is_subnet_ocid_placeholder(value: str) -> bool:
        """True when subnet_ocid is empty or still a TODO placeholder."""
        stripped = value.strip()
        return not stripped or stripped.upper().startswith("TODO")

    def _validate_subnet_reference(self, data: dict) -> None:
        """Require a usable subnet_ocid or a subnet_name for API lookup."""
        subnet_ocid = str(data.get("subnet_ocid", ""))
        subnet_name = str(data.get("subnet_name", "")).strip()

        has_ocid = not self._is_subnet_ocid_placeholder(subnet_ocid)
        has_name = bool(subnet_name)

        if not has_ocid and not has_name:
            raise ValueError(
                "config.json must provide a non-empty subnet_ocid or subnet_name "
                "(e.g. 'natisubnet')"
            )

    def _parse_shape_sets(self, data: dict) -> tuple[ShapeSet, ...]:
        raw_sets = data.get("sets")
        if raw_sets is None:
            if "ocpus" in data and "memory_gbs" in data:
                raw_sets = [{"ocpus": data["ocpus"], "memory_gbs": data["memory_gbs"]}]
            else:
                raise ValueError(
                    "instance must provide a non-empty 'sets' array "
                    "(or legacy 'ocpus' and 'memory_gbs' pair)"
                )

        if not isinstance(raw_sets, list) or not raw_sets:
            raise ValueError("instance.sets must be a non-empty array")

        sets: list[ShapeSet] = []
        for index, entry in enumerate(raw_sets):
            if not isinstance(entry, dict):
                raise ValueError(
                    f"instance.sets[{index}] must be an object with "
                    "'ocpus' and 'memory_gbs'"
                )
            if "ocpus" not in entry or "memory_gbs" not in entry:
                raise ValueError(
                    f"instance.sets[{index}] must contain 'ocpus' and 'memory_gbs'"
                )

            ocpus = int(entry["ocpus"])
            memory_gbs = int(entry["memory_gbs"])

            if ocpus <= 0:
                raise ValueError(
                    f"instance.sets[{index}].ocpus must be positive, got {ocpus}"
                )
            if memory_gbs <= 0:
                raise ValueError(
                    f"instance.sets[{index}].memory_gbs must be positive, "
                    f"got {memory_gbs}"
                )
            if ocpus > MAX_FREE_OCPUS:
                raise ValueError(
                    f"instance.sets[{index}].ocpus must be <= {MAX_FREE_OCPUS} "
                    f"for Always Free, got {ocpus}"
                )
            if memory_gbs > MAX_FREE_MEMORY_GBS:
                raise ValueError(
                    f"instance.sets[{index}].memory_gbs must be <= "
                    f"{MAX_FREE_MEMORY_GBS} for Always Free, got {memory_gbs}"
                )

            sets.append(ShapeSet(ocpus=ocpus, memory_gbs=memory_gbs))

        return tuple(sets)

    def _parse_instance(self, data: dict) -> InstanceSettings:
        shape: str = str(data["shape"])
        sets = self._parse_shape_sets(data)

        if shape != ALLOWED_SHAPE:
            raise ValueError(
                f"shape must be exactly '{ALLOWED_SHAPE}', got '{shape}'"
            )

        ssh_path = Path(data["ssh_public_key_path"]).expanduser()
        if not ssh_path.is_file():
            raise FileNotFoundError(
                f"SSH public key not found or not readable: {ssh_path}"
            )

        ssh_key: str = ssh_path.read_text(encoding="utf-8").strip()
        if not ssh_key:
            raise ValueError(f"SSH public key file is empty: {ssh_path}")

        raw_subnet_ocid = str(data.get("subnet_ocid", ""))
        raw_subnet_name = str(data.get("subnet_name", "")).strip()

        return InstanceSettings(
            compartment_ocid=str(data["compartment_ocid"]),
            subnet_ocid=(
                raw_subnet_ocid.strip()
                if not self._is_subnet_ocid_placeholder(raw_subnet_ocid)
                else ""
            ),
            subnet_name=raw_subnet_name or None,
            availability_domain=str(data["availability_domain"]),
            display_name=str(data["display_name"]),
            shape=shape,
            sets=sets,
            assign_public_ip=bool(data["assign_public_ip"]),
            ssh_public_key_path=ssh_path,
            ssh_public_key=ssh_key,
        )

    def _parse_retry(self, data: dict) -> RetrySettings:
        interval_seconds: int = int(data["interval_seconds"])
        interval_range_width: int = int(data.get("interval_range_width", 0))
        max_attempts: int = int(data["max_attempts"])

        if interval_seconds <= 0:
            raise ValueError("retry.interval_seconds must be a positive integer")
        if interval_range_width < 0:
            raise ValueError("retry.interval_range_width must be >= 0")
        if interval_range_width / 2.0 >= interval_seconds:
            raise ValueError(
                "retry.interval_range_width is too large: mean minus half-width "
                "must stay at least 1 second"
            )
        if max_attempts < 0:
            raise ValueError("retry.max_attempts must be >= 0")

        if interval_range_width > 0:
            low = interval_seconds - interval_range_width / 2.0
            high = interval_seconds + interval_range_width / 2.0
            logger.info(
                "Retry pause jitter enabled: mean={}s, range_width={}s "
                "(uniform on [{:.1f}, {:.1f}]).",
                interval_seconds,
                interval_range_width,
                low,
                high,
            )

        return RetrySettings(
            interval_seconds=interval_seconds,
            interval_range_width=interval_range_width,
            max_attempts=max_attempts,
        )
