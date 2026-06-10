# Requirements:
#   pip install -r requirements.txt
#
# Or manually:
#   pip install oci loguru
"""
OCI Always Free Ampere A1 retry launcher — entry point.

Purpose
-------
Automatically create an Always Free VM.Standard.A1.Flex instance in Oracle Cloud
Infrastructure, retrying when OCI reports "Out of capacity" until an instance
is provisioned and reaches the RUNNING state.

Configuration files
-------------------
auth.ini    — OCI authentication (tenancy, user, API key, region).
config.json — Instance shape, subnet, compartment, and retry settings.

How to run
----------
    python main.py

Ensure auth.ini and config.json are filled in (replace TODO placeholders)
and that dependencies from requirements.txt are installed before running.
"""

from src.app import OciRetryLauncherApp

if __name__ == "__main__":
    OciRetryLauncherApp().run()
