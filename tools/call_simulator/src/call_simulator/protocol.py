import base64
import json
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def canonical_aad(fields):
    return json.dumps(
        {
            "v": fields["v"],
            "alg": fields["alg"],
            "kid": fields["kid"],
            "seq": fields["seq"],
            "ts": fields["ts"],
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def derive_call_key(master_key, kid, call_id):
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"kibichi-call-stream-v1",
        info=f"{kid}:{call_id}".encode("utf-8"),
    ).derive(master_key)


def encrypt_envelope(kid, key, call_id, seq, plaintext, wire_format="json"):
    fields = {
        "v": 1,
        "alg": "A256GCM",
        "kid": kid,
        "seq": seq,
        "ts": int(time.time()),
        "nonce": seq.to_bytes(12, "big"),
    }
    call_key = derive_call_key(key, kid, call_id)
    ciphertext = AESGCM(call_key).encrypt(
        fields["nonce"],
        plaintext,
        canonical_aad(fields),
    )
    if wire_format == "cbor":
        import cbor2

        return cbor2.dumps({**fields, "ct": ciphertext})
    if wire_format != "json":
        raise ValueError(f"Unsupported wire format: {wire_format}")

    encoded = {
        **fields,
        "nonce": base64.urlsafe_b64encode(fields["nonce"]).decode("ascii").rstrip("="),
        "ct": base64.urlsafe_b64encode(ciphertext).decode("ascii").rstrip("="),
    }
    return json.dumps(encoded, separators=(",", ":"))
