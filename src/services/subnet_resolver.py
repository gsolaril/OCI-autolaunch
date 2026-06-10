"""
VCN subnet discovery by display name.

Resolves a human-readable subnet name (e.g. natisubnet) to its OCID so
LaunchInstance can attach the instance primary VNIC to the correct network.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from loguru import logger
from oci.core import VirtualNetworkClient
from oci.core.models import Subnet


class BaseSubnetResolver(ABC):
    """Contract for subnet OCID lookup strategies."""

    @abstractmethod
    def resolve_subnet_ocid(
        self, compartment_id: str, subnet_name: str
    ) -> str:
        """Return the OCID of the subnet matching subnet_name."""
        ...


class SubnetByNameResolver(BaseSubnetResolver):
    """
    Finds a subnet OCID by its display name within a compartment.

    Attributes:
        network_client: VirtualNetworkClient for the ListSubnets API.
    """

    def __init__(self, network_client: VirtualNetworkClient) -> None:
        self.network_client: VirtualNetworkClient = network_client

    def resolve_subnet_ocid(
        self, compartment_id: str, subnet_name: str
    ) -> str:
        """
        Call ListSubnets and match on display_name.

        ListSubnets — OCI Networking API that returns subnet metadata in a
        compartment; we filter by display_name (the OCI Console label).

        compartment_id — scopes the search to subnets owned by that compartment.
        subnet_name — display_name to match exactly (case-sensitive in OCI).
        """
        logger.debug(
            "Calling ListSubnets: compartment_id={}, looking for display_name='{}'",
            compartment_id,
            subnet_name,
        )

        # ListSubnets request — queries Oracle's VCN service for subnet metadata.
        response = self.network_client.list_subnets(
            compartment_id=compartment_id,
            display_name=subnet_name,
        )

        subnets: list[Subnet] = response.data

        if not subnets:
            logger.error(
                "No subnet named '{}' found in compartment {}.",
                subnet_name,
                compartment_id,
            )
            raise RuntimeError(
                f"Subnet '{subnet_name}' not found in compartment {compartment_id}"
            )

        if len(subnets) > 1:
            logger.warning(
                "Multiple subnets named '{}' found; using the first match: {}",
                subnet_name,
                subnets[0].id,
            )

        # subnet_ocid — unique identifier passed to CreateVnicDetails at launch.
        subnet_ocid: str = subnets[0].id

        logger.info(
            "Resolved subnet '{}' to OCID: {}",
            subnet_name,
            subnet_ocid,
        )
        return subnet_ocid
