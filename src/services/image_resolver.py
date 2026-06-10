"""
Ubuntu 24.04 image discovery for Ampere A1 shapes.

Queries OCI's image catalogue and selects the newest compatible image.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from loguru import logger
from oci.core import ComputeClient
from oci.core.models import Image

from src.config.instance_config import ALLOWED_SHAPE, InstanceSettings


class BaseImageResolver(ABC):
    """Contract for pluggable OS image lookup strategies."""

    @abstractmethod
    def resolve_image_id(self, instance_settings: InstanceSettings) -> str:
        """Return the OCID of the boot image to use for LaunchInstance."""
        ...


class UbuntuImageResolver(BaseImageResolver):
    """
    Finds the latest Canonical Ubuntu 24.04 image for VM.Standard.A1.Flex.

    Attributes:
        compute_client: OCI ComputeClient used to call ListImages and
                        ListImageShapeCompatibilityEntries APIs.
        target_shape: Shape we must verify compatibility against (A1 Flex).
    """

    OS_NAME: str = "Canonical Ubuntu"
    OS_VERSION_FRAGMENT: str = "24.04"

    def __init__(self, compute_client: ComputeClient) -> None:
        self.compute_client: ComputeClient = compute_client
        # target_shape — flex shape identifier checked via compatibility API.
        self.target_shape: str = ALLOWED_SHAPE

    def resolve_image_id(self, instance_settings: InstanceSettings) -> str:
        """
        Discover and return the newest Ubuntu 24.04 image OCID.

        Uses ListImages against the compartment to fetch marketplace/platform
        images, then ListImageShapeCompatibilityEntries to confirm the image
        can boot on Ampere A1.
        """
        # compartment_id — scopes the image search to images visible in your tenancy.
        compartment_id: str = instance_settings.compartment_ocid

        logger.debug(
            "Calling ListImages: compartment_id={}, os={}, version~={}",
            compartment_id,
            self.OS_NAME,
            self.OS_VERSION_FRAGMENT,
        )

        # ListImages — OCI Core API that returns bootable OS images in a compartment.
        list_response = self.compute_client.list_images(
            compartment_id=compartment_id,
            operating_system=self.OS_NAME,
            sort_by="TIMECREATED",
            sort_order="DESC",
        )

        # Filter client-side because OCI may return multiple 24.04 variants (LTS, minimal…).
        candidates: list[Image] = [
            image
            for image in list_response.data
            if image.operating_system_version
            and self.OS_VERSION_FRAGMENT in image.operating_system_version
        ]

        logger.debug(
            "ListImages returned {} Ubuntu {} candidate(s).",
            len(candidates),
            self.OS_VERSION_FRAGMENT,
        )

        for image in candidates:
            if self._is_compatible_with_shape(image.id):
                created: datetime | None = image.time_created
                created_label = created.isoformat() if created else "unknown"
                logger.info(
                    "Selected Ubuntu 24.04 image: {} (created {})",
                    image.id,
                    created_label,
                )
                return image.id

        logger.error(
            "No Ubuntu {} image compatible with shape {} found in compartment {}.",
            self.OS_VERSION_FRAGMENT,
            self.target_shape,
            compartment_id,
        )
        raise RuntimeError(
            f"No compatible Ubuntu {self.OS_VERSION_FRAGMENT} image found"
        )

    def _is_compatible_with_shape(self, image_id: str) -> bool:
        """
        Check whether an image can launch on the target shape.

        ListImageShapeCompatibilityEntries — OCI API returning which shapes
        support a given image (ARM vs x86 images differ).
        """
        logger.debug(
            "Calling ListImageShapeCompatibilityEntries: image_id={}, target_shape={}",
            image_id,
            self.target_shape,
        )

        compatibility = self.compute_client.list_image_shape_compatibility_entries(
            image_id=image_id,
        )

        # Match the entry for VM.Standard.A1.Flex among all compatible shapes.
        return any(
            entry.shape == self.target_shape for entry in compatibility.data
        )
