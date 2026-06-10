"""
Instance launch service with out-of-capacity retry logic.

Wraps OCI's LaunchInstance API and retries only when Ampere capacity is full.
"""

from __future__ import annotations

import sys
import time
from abc import ABC, abstractmethod

from loguru import logger
from oci.core import ComputeClient
from oci.core.models import (
    CreateVnicDetails,
    InstanceSourceViaImageDetails,
    LaunchInstanceDetails,
    LaunchInstanceShapeConfigDetails,
)
from oci.exceptions import ServiceError

from src.config.instance_config import AppConfig, ShapeSet

# OCI capacity error phrases — Dubai/AD-1 may return different wording.
OUT_OF_CAPACITY_MARKERS: tuple[str, ...] = (
    "Out of capacity for shape VM.Standard.A1.Flex",
    "Out of host capacity",
    "out of capacity",
)


class BaseLaunchService(ABC):
    """Contract for instance creation services."""

    @abstractmethod
    def launch_with_retry(self, image_id: str) -> str:
        """Launch an instance and return its instance OCID."""
        ...


class InstanceLaunchService(BaseLaunchService):
    """
    Builds LaunchInstanceDetails and retries on capacity errors.

    Attributes:
        compute_client: Client for the LaunchInstance API.
        app_config: Validated instance + retry settings from config.json.
        attempt: Current retry counter (incremented each launch try).
    """

    def __init__(
        self,
        compute_client: ComputeClient,
        app_config: AppConfig,
    ) -> None:
        self.compute_client: ComputeClient = compute_client
        self.app_config: AppConfig = app_config
        self.attempt: int = 0
        self.set_index: int = 0

    def launch_with_retry(self, image_id: str) -> str:
        """
        Repeatedly call LaunchInstance until success or a fatal error.

        LaunchInstance — OCI Core API that provisions a new compute VM from
        an image, shape, subnet, and metadata (SSH keys).
        """
        instance_settings = self.app_config.instance
        retry_settings = self.app_config.retry
        shape_sets = instance_settings.sets

        while True:
            current_set = shape_sets[self.set_index]
            launch_details: LaunchInstanceDetails = self._build_launch_details(
                image_id, current_set
            )

            self.attempt += 1
            attempt_label: str = retry_settings.attempts_label(self.attempt)

            logger.info(
                "Attempt {}: launching instance '{}' in AD '{}' "
                "with {} OCPUs, {} GB RAM…",
                attempt_label,
                instance_settings.display_name,
                instance_settings.availability_domain,
                current_set.ocpus,
                current_set.memory_gbs,
            )

            try:
                # LaunchInstance request — sent to OCI control plane / backoffice.
                response = self.compute_client.launch_instance(launch_details)
                # instance_id — unique OCID assigned to the newly created VM.
                instance_id: str = response.data.id

                logger.info("Instance created successfully: {}", instance_id)
                return instance_id

            except ServiceError as exc:
                if self._is_out_of_capacity_error(exc.message):
                    self._handle_out_of_capacity(exc, retry_settings)
                    continue

                if exc.status == 429:
                    self._sleep_before_next_try(
                        retry_settings,
                        reason=f"OCI rate limit (429): {exc.message}",
                    )
                    continue

                # Non-capacity ServiceError — auth, quota, invalid subnet, etc.
                logger.error(
                    "OCI ServiceError (status={}, opc-request-id={}): {}",
                    exc.status,
                    exc.headers.get("opc-request-id", "n/a"),
                    exc.message,
                )
                sys.exit(1)

            except Exception as exc:
                logger.error("Unexpected error during LaunchInstance: {}", exc)
                sys.exit(1)

    def _build_launch_details(
        self, image_id: str, shape_set: ShapeSet
    ) -> LaunchInstanceDetails:
        """
        Assemble the LaunchInstanceDetails object from config.

        Each nested object maps to a field OCI expects when creating a VM.
        """
        settings = self.app_config.instance

        # shape_config — OCPU and memory sizing for flexible shapes like A1.Flex.
        shape_config = LaunchInstanceShapeConfigDetails(
            ocpus=float(shape_set.ocpus),
            memory_in_gbs=float(shape_set.memory_gbs),
        )

        # source_details — boot volume created from the selected platform image.
        source_details = InstanceSourceViaImageDetails(image_id=image_id)

        # create_vnic_details — primary virtual NIC attached at launch time.
        create_vnic_details = CreateVnicDetails(
            subnet_id=settings.subnet_ocid,
            assign_public_ip=settings.assign_public_ip,
        )

        # metadata — cloud-init key/value pairs; ssh_authorized_keys enables SSH login.
        metadata: dict[str, str] = {
            "ssh_authorized_keys": settings.ssh_public_key,
        }

        return LaunchInstanceDetails(
            compartment_id=settings.compartment_ocid,
            availability_domain=settings.availability_domain,
            display_name=settings.display_name,
            shape=settings.shape,
            shape_config=shape_config,
            source_details=source_details,
            create_vnic_details=create_vnic_details,
            metadata=metadata,
        )

    def _advance_set(self) -> None:
        """Move to the next OCPU/RAM pair, wrapping back to the first."""
        shape_sets = self.app_config.instance.sets
        self.set_index = (self.set_index + 1) % len(shape_sets)

    def _sleep_before_next_try(self, retry_settings, reason: str) -> None:
        shape_sets = self.app_config.instance.sets
        next_index = (self.set_index + 1) % len(shape_sets)
        next_set = shape_sets[next_index]
        pause: float = retry_settings.sample_interval_seconds()
        logger.warning(
            "{}. Sleeping {:.1f} seconds before next attempt "
            "(mean={}s, range_width={}s), then trying {} OCPUs / {} GB RAM…",
            reason,
            pause,
            retry_settings.interval_seconds,
            retry_settings.interval_range_width,
            next_set.ocpus,
            next_set.memory_gbs,
        )
        time.sleep(pause)
        self._advance_set()

    def _handle_out_of_capacity(self, exc: ServiceError, retry_settings) -> None:
        """Log, sleep, and optionally exit when Ampere AD capacity is exhausted."""
        logger.warning(
            "Out of capacity for Ampere A1 in AD. Full message: {}",
            exc.message,
        )

        if (
            not retry_settings.is_infinite
            and self.attempt >= retry_settings.max_attempts
        ):
            logger.error("Max attempts reached, still out of capacity.")
            sys.exit(1)

        self._sleep_before_next_try(retry_settings, reason="Out of capacity")

    @staticmethod
    def _is_out_of_capacity_error(message: str | None) -> bool:
        """True when OCI rejected the launch because Ampere/host capacity is full."""
        msg = (message or "").lower()
        return any(marker.lower() in msg for marker in OUT_OF_CAPACITY_MARKERS)
