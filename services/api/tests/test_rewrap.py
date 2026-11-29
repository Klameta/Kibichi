import base64

from kibichi_crypto import AES_256_GCM_ENVELOPE, ALGORITHM_REGISTRY, open_envelope

from tools.rewrap_keys import _rewrap_document


def test_rewrap_document_upgrades_legacy_data_key_without_rewriting_payload():
    old_key = bytes([1]) * 32
    active_key = bytes([2]) * 32
    legacy_handler = ALGORITHM_REGISTRY[AES_256_GCM_ENVELOPE]
    nonce, ciphertext = legacy_handler.seal(
        "master-old", old_key, b"legacy payload", b""
    )
    legacy = {
        "v": 1,
        "alg": AES_256_GCM_ENVELOPE,
        "kid": "master-old",
        "nonce": base64.urlsafe_b64encode(nonce).decode("ascii").rstrip("="),
        "ct": base64.urlsafe_b64encode(ciphertext).decode("ascii").rstrip("="),
    }

    updated, changed = _rewrap_document(
        {"payload": legacy},
        {"master-old": old_key, "master-current": active_key},
        "master-current",
        b"",
    )
    updated_again, changed_again = _rewrap_document(
        updated,
        {"master-old": old_key, "master-current": active_key},
        "master-current",
        b"",
    )

    assert changed == 1
    assert changed_again == 0
    assert updated_again == updated
    assert (
        open_envelope(
            updated["payload"],
            {"master-current": active_key},
        )
        == b"legacy payload"
    )
