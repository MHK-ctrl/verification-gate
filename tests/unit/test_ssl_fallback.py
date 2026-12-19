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

@pytest.mark.parametrize("module", [probe, release])
def test_non_empty_default_context_returned_without_fallback(module, monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeContext:
        def get_ca_certs(self):
            return [{"subject": "fake"}]

    sentinel = FakeContext()
    calls = {"count": 0}

    def fake_create_default_context(*args, **kwargs):
        calls["count"] += 1
        return sentinel

    monkeypatch.setattr(module.ssl, "create_default_context", fake_create_default_context)
    result = module._default_ssl_context()
    assert result is sentinel
    assert calls["count"] == 1


@pytest.mark.parametrize("module", [probe, release])
def test_missing_candidate_is_skipped(module, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    real_create = ssl.create_default_context

    def empty_default(*args, **kwargs):
        if kwargs.get("cafile"):
            return real_create(*args, **kwargs)
        return real_create()

    monkeypatch.setattr(module.ssl, "create_default_context", empty_default)
    monkeypatch.setattr(module, "_SYSTEM_CA_BUNDLES", (str(tmp_path / "missing.pem"), "/etc/ssl/cert.pem"))
    context = module._default_ssl_context()
    if os.path.isfile("/etc/ssl/cert.pem"):
        assert context.get_ca_certs()
    assert context.verify_mode == ssl.CERT_REQUIRED
