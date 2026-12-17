import hashlib

import pytest

from services import m2_private_admission_transport as transport
from services.settlement_intent_m1 import M1Error


def test_private_link_requires_exact_role_mapping(monkeypatch):
    link = {"server_ip": "192.0.2.1", "client_ip": "192.0.2.2"}
    pin = hashlib.sha256(transport._canonical(link)).hexdigest()
    monkeypatch.setattr(transport, "PAIR_A_LINK_SHA256", pin)
    assert transport.validate_pair_a(link) == ("192.0.2.1", "192.0.2.2")
    for changed in (
        {"server_ip": "192.0.2.2", "client_ip": "192.0.2.1"},
        {"server_ip": "192.0.2.1", "client_ip": "192.0.2.3"},
        {**link, "extra": "value"},
        {"server_ip": None, "client_ip": "192.0.2.2"},
    ):
        with pytest.raises(M1Error, match="M2_PRIVATE_PAIR_A_CONFIG_INVALID"):
            transport.validate_pair_a(changed)
