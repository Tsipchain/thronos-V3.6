"""Restricted BTC payout-service contract.

The Earn web process imports only the accounting-side protocol.  It does not
contain Bitcoin RPC credentials, private keys, a hot wallet, or a broadcast
implementation.  A separately deployed signer service must implement this
contract behind an authenticated, operator-authorized boundary and return an
audited authorization reference.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class PayoutServiceDisabled(RuntimeError):
    """Raised until the restricted payout service is approved and configured."""


@dataclass(frozen=True)
class PayoutAuthorization:
    cashout_id: str
    authorization_ref: str
    approved_by: str
    approved_at: int


class RestrictedBtcPayoutService(Protocol):
    """Out-of-process signer/broadcaster boundary.

    Implementations must verify the exact cashout id, destination and satoshi
    amount, require explicit operator authorization, and write their own audit
    record.  The observer and Earn web API must never implement these methods.
    """

    def authorize(self, *, cashout_id: str, btc_address: str, amount_sat: int) -> PayoutAuthorization:
        ...

    def broadcast(self, *, authorization: PayoutAuthorization) -> str:
        ...


class DisabledBtcPayoutService:
    """Safe default adapter: every payout operation fails closed."""

    def authorize(self, *, cashout_id: str, btc_address: str, amount_sat: int) -> PayoutAuthorization:
        raise PayoutServiceDisabled("btc_payout_service_disabled")

    def broadcast(self, *, authorization: PayoutAuthorization) -> str:
        raise PayoutServiceDisabled("btc_payout_service_disabled")
