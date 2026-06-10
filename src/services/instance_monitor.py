"""
Post-launch instance lifecycle monitoring.

Polls GetInstance until RUNNING and resolves VNIC IP addresses.
"""

from __future__ import annotations

import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

from loguru import logger
from oci.core import ComputeClient, VirtualNetworkClient
from oci.core.models import Instance

from src.config.instance_config import InstanceSettings

# Seconds between GetInstance polls while waiting for RUNNING.
POLL_INTERVAL_SECONDS: int = 15

# Lifecycle states that indicate an unrecoverable provisioning failure.
TERMINAL_FAILURE_STATES: frozenset[str] = frozenset({"TERMINATED", "FAILED"})


@dataclass(frozen=True)
class InstanceNetworkInfo:
    """
    Network addressing for the instance primary VNIC.

    Attributes:
        public_ip: Internet-routable IPv4 if assign_public_ip was true; else None.
        private_ip: RFC1918 address on the subnet VCN.
    """

    public_ip: str | None
    private_ip: str


class BaseInstanceMonitor(ABC):
    """Contract for post-launch status polling."""

    @abstractmethod
    def wait_until_running(self, instance_id: str) -> InstanceNetworkInfo:
        """Block until the instance is RUNNING and return its network info."""
        ...


class InstanceLifecycleMonitor(BaseInstanceMonitor):
    """
    Polls instance state and fetches VNIC IPs after successful provisioning.

    Attributes:
        compute_client: Used for GetInstance and ListVnicAttachments.
        network_client: Used for GetVnic (IP address lookup).
        instance_settings: Compartment/subnet context from config.json.
        last_known_state: Previous lifecycle_state for transition logging.
    """

    def __init__(
        self,
        compute_client: ComputeClient,
        network_client: VirtualNetworkClient,
        instance_settings: InstanceSettings,
    ) -> None:
        self.compute_client: ComputeClient = compute_client
        self.network_client: VirtualNetworkClient = network_client
        self.instance_settings: InstanceSettings = instance_settings
        self.last_known_state: str | None = None

    def wait_until_running(self, instance_id: str) -> InstanceNetworkInfo:
        """
        Poll GetInstance until RUNNING or a terminal failure state.

        GetInstance — OCI Core API returning current lifecycle_state
        (PROVISIONING, RUNNING, STOPPING, etc.).
        """
        while True:
            # GetInstance request — asks OCI backoffice for live instance status.
            response = self.compute_client.get_instance(instance_id)
            instance: Instance = response.data
            # lifecycle_state — OCI provisioning phase of the VM.
            state: str = instance.lifecycle_state

            if state != self.last_known_state:
                if self.last_known_state is not None:
                    logger.info(
                        "Instance state transitioned: {} → {}.",
                        self.last_known_state,
                        state,
                    )
                else:
                    logger.info("Instance {} is in state {}…", instance_id, state)
                self.last_known_state = state

            if state == "RUNNING":
                network_info = self._resolve_network_info(instance_id)
                public_label = network_info.public_ip or "none"
                logger.info(
                    "Instance is RUNNING with public IP {}. Stopping retry script.",
                    public_label,
                )
                logger.info("Private IP: {}", network_info.private_ip)
                return network_info

            if state in TERMINAL_FAILURE_STATES:
                logger.error(
                    "Instance {} entered terminal state {}.",
                    instance_id,
                    state,
                )
                sys.exit(1)

            time.sleep(POLL_INTERVAL_SECONDS)

    def _resolve_network_info(self, instance_id: str) -> InstanceNetworkInfo:
        """
        Look up the primary VNIC and read its IP addresses.

        ListVnicAttachments — links an instance OCID to its VNIC OCID(s).
        GetVnic — returns public_ip and private_ip for that virtual NIC.
        """
        compartment_id: str = self.instance_settings.compartment_ocid

        logger.debug(
            "Calling ListVnicAttachments: compartment_id={}, instance_id={}",
            compartment_id,
            instance_id,
        )

        attachments = self.compute_client.list_vnic_attachments(
            compartment_id=compartment_id,
            instance_id=instance_id,
        ).data

        if not attachments:
            logger.error("No VNIC attachments found for instance {}.", instance_id)
            sys.exit(1)

        # vnic_id — OCID of the virtual network interface card on the subnet.
        vnic_id: str = attachments[0].vnic_id

        logger.debug("Calling GetVnic: vnic_id={}", vnic_id)
        vnic = self.network_client.get_vnic(vnic_id).data

        return InstanceNetworkInfo(
            public_ip=vnic.public_ip,
            private_ip=vnic.private_ip,
        )
