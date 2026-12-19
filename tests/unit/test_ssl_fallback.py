"""TLS default context fallback for Python builds with an empty CA store."""

from __future__ import annotations

import os
import ssl

import pytest

from verification_gate import probe
from verification_gate.validators import release


@pytest.mark.parametrize("module", [probe, release])
def test_default_ssl_context_never_relaxes_verification(module) -> None:
    context = module._default_ssl_context()
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    if not context.get_ca_certs():
        # Only acceptable when neither the default store nor any known system
        # bundle exists on this machine.
        candidates = getattr(module, "_SYSTEM_CA_BUNDLES", ())
        assert not any(os.path.isfile(path) for path in candidates)


def test_both_modules_share_the_same_bundle_list() -> None:
    assert probe._SYSTEM_CA_BUNDLES == release._SYSTEM_CA_BUNDLES