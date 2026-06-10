"""
Authentication configuration loader for the OCI Python SDK.

Reads auth.ini and produces either a dict compatible with OCI clients or
delegates to the standard ~/.oci/config file when configured.
"""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import oci
from loguru import logger

from src.config.base_loader import BaseConfigLoader

# Expected home region for Always Free Ampere A1 workloads in this project.
EXPECTED_REGION: str = "me-dubai-1"


@dataclass(frozen=True)
class AuthConfig:
    """
    Immutable OCI SDK authentication settings.

    Attributes:
        oci_config: Dict passed to OCI client constructors (tenancy, user, keys…).
        region: OCI region identifier, e.g. me-dubai-1 (where API calls are routed).
        loaded_from_file: True when settings came from ~/.oci/config instead of ini.
    """

    oci_config: dict[str, Any]
    region: str
    loaded_from_file: bool


class AuthConfigLoader(BaseConfigLoader[AuthConfig]):
    """Loads and validates OCI authentication settings from auth.ini."""

    SECTION_NAME: str = "oci"

    def load(self) -> AuthConfig:
        self._ensure_file_exists()

        parser = configparser.ConfigParser()
        parser.read(self.config_path)

        if self.SECTION_NAME not in parser:
            raise ValueError(f"Missing [{self.SECTION_NAME}] section in auth.ini")

        section = parser[self.SECTION_NAME]

        # When true, ignore inline keys and reuse Oracle's standard CLI config file.
        use_oci_config_file: bool = section.getboolean(
            "use_oci_config_file", fallback=False
        )

        if use_oci_config_file:
            oci_config = self._load_from_oci_config_file(section)
        else:
            oci_config = self._build_config_from_ini(section)

        # region — geographic OCI endpoint; determines which data centre serves API calls.
        region: str = oci_config.get("region", "").strip()
        if region != EXPECTED_REGION:
            logger.warning(
                "Region is '{}' (expected '{}'). Always Free Ampere assumptions "
                "may not apply in this region.",
                region,
                EXPECTED_REGION,
            )

        return AuthConfig(
            oci_config=oci_config,
            region=region,
            loaded_from_file=use_oci_config_file,
        )

    def _load_from_oci_config_file(self, section: configparser.SectionProxy) -> dict:
        """
        Load credentials via oci.config.from_file().

        oci_config_profile — named profile inside ~/.oci/config (usually DEFAULT).
        oci_config_path — path to Oracle's standard multi-profile config file.
        """
        profile: str = section.get("oci_config_profile", fallback="DEFAULT")
        config_path: str = os.path.expanduser(
            section.get("oci_config_path", fallback="~/.oci/config")
        )

        logger.debug(
            "Loading OCI config from file: path={}, profile={}",
            config_path,
            profile,
        )
        return oci.config.from_file(config_path, profile)

    def _build_config_from_ini(
        self, section: configparser.SectionProxy
    ) -> dict[str, Any]:
        """
        Manually assemble the SDK config dict from auth.ini fields.

        tenancy_ocid — OCID of your root tenancy (billing/account container).
        user_ocid — OCID of the IAM user making API calls.
        fingerprint — MD5 fingerprint of the uploaded API public key.
        private_key_path — local path to the PEM private key matching that fingerprint.
        private_key_passphrase — optional decryption password for encrypted keys.
        region — target OCI region for all subsequent API requests.
        """
        required_keys = (
            "tenancy_ocid",
            "user_ocid",
            "fingerprint",
            "private_key_path",
            "region",
        )
        missing = [key for key in required_keys if not section.get(key, "").strip()]
        if missing:
            raise ValueError(
                f"Missing required auth.ini keys when use_oci_config_file=false: "
                f"{', '.join(missing)}"
            )

        private_key_path: str = os.path.expanduser(
            section.get("private_key_path", "").strip()
        )

        oci_config: dict[str, Any] = {
            "tenancy": section.get("tenancy_ocid", "").strip(),
            "user": section.get("user_ocid", "").strip(),
            "fingerprint": section.get("fingerprint", "").strip(),
            "key_file": private_key_path,
            "region": section.get("region", "").strip(),
        }

        passphrase: str = section.get("private_key_passphrase", "").strip()
        if passphrase:
            oci_config["pass_phrase"] = passphrase

        return oci_config
