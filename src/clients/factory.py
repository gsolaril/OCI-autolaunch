"""
Factory for OCI SDK service clients.

Wraps client construction so the rest of the application depends on a single
place for authentication and regional endpoint configuration.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import oci
from oci.core import ComputeClient, VirtualNetworkClient

from src.config.auth_config import AuthConfig


class BaseOciClientFactory(ABC):
    """Abstract factory contract for OCI service clients."""

    @abstractmethod
    def create_compute_client(self) -> ComputeClient:
        """Return a ComputeClient bound to the configured region."""
        ...

    @abstractmethod
    def create_virtual_network_client(self) -> VirtualNetworkClient:
        """Return a VirtualNetworkClient bound to the configured region."""
        ...


class OciClientFactory(BaseOciClientFactory):
    """
    Creates authenticated OCI SDK clients from AuthConfig.

    Attributes:
        auth_config: Validated authentication and region settings.
        _oci_config: SDK config dict (tenancy, user, key_file, region…).
    """

    def __init__(self, auth_config: AuthConfig) -> None:
        self.auth_config: AuthConfig = auth_config
        # Shared dict reused by every client — avoids re-reading keys from disk.
        self._oci_config: dict[str, Any] = auth_config.oci_config

    def create_compute_client(self) -> ComputeClient:
        """
        Build a ComputeClient.

        ComputeClient talks to OCI Core Services for instances, images,
        shapes, and VNIC attachments.
        """
        return ComputeClient(self._oci_config)

    def create_virtual_network_client(self) -> VirtualNetworkClient:
        """
        Build a VirtualNetworkClient.

        VirtualNetworkClient resolves VNIC details (public/private IPs) after
        an instance is running.
        """
        return VirtualNetworkClient(self._oci_config)
