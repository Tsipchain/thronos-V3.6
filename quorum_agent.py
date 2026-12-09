"""Deprecated autonomous mempool signer, intentionally disabled.

Quorum signing requires an independently administered signer and reviewed
consensus policy. This module has no network client and never reads or writes a
private-key file. Importing it is inert; invoking ``main_loop`` fails closed.
"""

AUTO_MEMPOOL_SIGNING_ENABLED = False


def load_or_create_key():
    raise RuntimeError("automatic quorum key loading and mempool signing are disabled")


def main_loop():
    raise RuntimeError("automatic quorum mempool signing is disabled pending independent review")


if __name__ == "__main__":
    print("Quorum automatic signing is disabled; no network or key operation performed.")
