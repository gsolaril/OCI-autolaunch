"""
Application orchestrator.

Wires configuration loaders, validators, OCI clients, and services into
a single executable workflow.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

from loguru import logger
from oci.core import VirtualNetworkClient

from src.clients.factory import OciClientFactory
from src.config.auth_config import AuthConfig, AuthConfigLoader, EXPECTED_REGION
from src.config.instance_config import AppConfig, AppConfigLoader
from src.logging_setup import LoggingConfigurator
from src.services.image_resolver import UbuntuImageResolver
from src.services.instance_launcher import InstanceLaunchService
from src.services.instance_monitor import InstanceLifecycleMonitor
from src.services.subnet_resolver import SubnetByNameResolver
from src.validators.cost_safety import CostSafetyValidator


class OciRetryLauncherApp:
    """
    Top-level application controller for the Always Free retry launcher.

    Attributes:
        auth_ini_path: Path to OCI authentication INI file.
        config_json_path: Path to instance/retry JSON configuration.
        logging_configurator: Sets up loguru sinks before any work begins.
        cost_validator: Defence-in-depth Always Free limit checker.
    """

    def __init__(
        self,
        auth_ini_path: Path | None = None,
        config_json_path: Path | None = None,
    ) -> None:
        # Default paths assume files sit next to the entry script in project root.
        self.auth_ini_path: Path = auth_ini_path or Path("auth.ini")
        self.config_json_path: Path = config_json_path or Path("config.json")
        self.logging_configurator = LoggingConfigurator()
        self.cost_validator = CostSafetyValidator()

    def run(self) -> None:
        """
        Execute the full launch workflow.

        Steps mirror the specification in instructions.md:
        load config → validate → build clients → find image → launch → poll.
        """
        try:
            self.logging_configurator.configure()

            auth_config, app_config = self._load_and_validate_configs()
            self._log_startup_summary(auth_config, app_config)

            client_factory = OciClientFactory(auth_config)
            compute_client = client_factory.create_compute_client()
            network_client = client_factory.create_virtual_network_client()

            app_config = self._resolve_subnet_if_needed(
                app_config, network_client
            )

            image_resolver = UbuntuImageResolver(compute_client)
            image_id: str = image_resolver.resolve_image_id(app_config.instance)

            launch_service = InstanceLaunchService(compute_client, app_config)
            instance_id: str = launch_service.launch_with_retry(image_id)

            monitor = InstanceLifecycleMonitor(
                compute_client,
                network_client,
                app_config.instance,
            )
            monitor.wait_until_running(instance_id)

            sys.exit(0)

        except KeyboardInterrupt:
            logger.warning("User interrupted execution, exiting.")
            sys.exit(1)

        except (ValueError, FileNotFoundError, RuntimeError) as exc:
            logger.error("Startup or configuration error: {}", exc)
            sys.exit(1)

    def _load_and_validate_configs(self) -> tuple[AuthConfig, AppConfig]:
        """Load auth.ini and config.json, then run cost safety checks."""
        auth_loader = AuthConfigLoader(self.auth_ini_path)
        config_loader = AppConfigLoader(self.config_json_path)

        auth_config = auth_loader.load()
        app_config = config_loader.load()

        logger.info("Loaded auth.ini and config.json successfully.")

        self.cost_validator.validate(app_config)

        return auth_config, app_config

    def _resolve_subnet_if_needed(
        self, app_config: AppConfig, network_client: VirtualNetworkClient
    ) -> AppConfig:
        """
        Fill in subnet_ocid from subnet_name when no OCID was configured.

        Uses ListSubnets against OCI to find e.g. 'natisubnet' in the compartment.
        """
        instance = app_config.instance

        if instance.subnet_ocid:
            logger.debug(
                "Using configured subnet OCID: {}",
                instance.subnet_ocid,
            )
            return app_config

        if not instance.subnet_name:
            raise ValueError(
                "subnet_ocid is empty and no subnet_name was provided in config.json"
            )

        resolver = SubnetByNameResolver(network_client)
        subnet_ocid: str = resolver.resolve_subnet_ocid(
            compartment_id=instance.compartment_ocid,
            subnet_name=instance.subnet_name,
        )

        resolved_instance = replace(instance, subnet_ocid=subnet_ocid)
        return replace(app_config, instance=resolved_instance)

    def _log_startup_summary(
        self, auth_config: AuthConfig, app_config: AppConfig
    ) -> None:
        """Emit the Always Free configuration banner requested in the spec."""
        instance = app_config.instance
        region = auth_config.region or EXPECTED_REGION

        sets_label = ", ".join(
            f"({s.ocpus}/{s.memory_gbs}GB)" for s in instance.sets
        )
        logger.info(
            "Using Always Free configuration: shape={}, sets=[{}], region={}.",
            instance.shape,
            sets_label,
            region,
        )
