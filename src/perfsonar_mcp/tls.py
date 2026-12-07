"""TLS settings shared by perfSONAR HTTP clients."""

import logging
import os
import ssl

logger = logging.getLogger(__name__)


def tls_verify() -> bool | ssl.SSLContext:
    """Return HTTPX certificate verification settings from the environment."""
    verify = os.getenv("PERFSONAR_TLS_VERIFY", "true").strip().lower()
    if verify in ("false", "0", "no", "off"):
        logger.warning("TLS certificate verification is disabled for perfSONAR HTTP clients")
        return False
    if verify not in ("true", "1", "yes", "on"):
        raise ValueError("PERFSONAR_TLS_VERIFY must be a boolean value")

    ca_bundle = os.getenv("PERFSONAR_CA_BUNDLE")
    if ca_bundle is not None:
        return ssl.create_default_context(cafile=ca_bundle)
    return True
