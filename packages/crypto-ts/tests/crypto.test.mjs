// Threat model: verifies standard crypto vectors and API behavior; test keys are public fixtures only.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AES_256_GCM_ENVELOPE,
  ED25519,
  HPKE_X25519_CHACHA20,
  generateHpkeKeyPair,
  openEnvelope,
  seal,
  sign,
  verify,
} from "../dist/index.js";
import { Chacha20Poly1305 } from "@hpke/chacha20poly1305";
import { CipherSuite, HkdfSha256 } from "@hpke/core";
import { DhkemX25519HkdfSha256 } from "@hpke/dhkem-x25519";

function bytes(hex) {
  return Uint8Array.from(hex.match(/.{2}/g) ?? [], (byte) => Number.parseInt(byte, 16));
}

function hex(value) {
  return Array.from(value, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

test("RFC 9180 X25519/HKDF-SHA256/ChaCha20-Poly1305 known-answer vector", async () => {
  const suite = new CipherSuite({
    kem: new DhkemX25519HkdfSha256(),
    kdf: new HkdfSha256(),
    aead: new Chacha20Poly1305(),
  });
  const recipientKey = await suite.kem.deserializePrivateKey(
    bytes("8057991eef8f1f1af18f4a9491d16a1ce333f695d4db8e38da75975c4478e0fb"),
  );
  const recipient = await suite.createRecipientContext({
    recipientKey,
    enc: bytes("1afa08d3dec047a643885163f1180476fa7ddb54c6a8029ea33f95796bf2ac4a"),
    info: bytes("4f6465206f6e2061204772656369616e2055726e"),
  });
  const plaintext = await recipient.open(
    bytes(
      "1c5250d8034ec2b784ba2cfd69dbdb8af406cfe3ff938e131f0def8c8b60b4db21993c62ce81883d2dd1b51a28",
    ),
    bytes("436f756e742d30"),
  );
  assert.equal(hex(new Uint8Array(plaintext)), "4265617574792069732074727574682c20747275746820626561757479");
});

test("AES-256-GCM NIST known-answer vector", async () => {
  const key = await crypto.subtle.importKey("raw", new Uint8Array(32), "AES-GCM", false, [
    "encrypt",
  ]);
  const ciphertext = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv: new Uint8Array(12), tagLength: 128 },
    key,
    new Uint8Array(16),
  );
  assert.equal(
    hex(new Uint8Array(ciphertext)),
    "cea7403d4d606b6e074ec5d3baf39d18d0d1c8a799996bf0265b98b5d48ab919",
  );
});

test("Ed25519 RFC 8032 known-answer vector", async () => {
  const seed = bytes("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60");
  const prefix = bytes("302e020100300506032b657004220420");
  const privateKey = await crypto.subtle.importKey(
    "pkcs8",
    new Uint8Array([...prefix, ...seed]),
    { name: "Ed25519" },
    false,
    ["sign"],
  );
  const signature = await crypto.subtle.sign("Ed25519", privateKey, new Uint8Array());
  assert.equal(
    hex(new Uint8Array(signature)),
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155" +
      "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
  );
});

test("HPKE and database envelopes round-trip with caller AAD", async () => {
  const recipient = await generateHpkeKeyPair();
  const master = new Uint8Array(32).fill(7);
  const plaintext = new TextEncoder().encode("synthetic encrypted payload");
  const aad = new TextEncoder().encode("signals.payload");

  const hpkeEnvelope = await seal(
    HPKE_X25519_CHACHA20,
    "processing-v1",
    recipient.publicKey,
    plaintext,
    aad,
  );
  assert.deepEqual(Object.keys(hpkeEnvelope).sort(), ["alg", "ct", "kid", "nonce", "v"]);
  assert.equal(hpkeEnvelope.v, 1);
  assert.equal(hpkeEnvelope.alg, HPKE_X25519_CHACHA20);
  assert.equal(hpkeEnvelope.kid, "processing-v1");
  assert.equal(hpkeEnvelope.nonce, "");
  assert.deepEqual(
    await openEnvelope(hpkeEnvelope, { "processing-v1": recipient.privateKey }, aad),
    plaintext,
  );

  const fieldEnvelope = await seal(AES_256_GCM_ENVELOPE, "master-v1", master, plaintext, aad);
  assert.equal(fieldEnvelope.nonce.length, 16);
  assert.deepEqual(
    await openEnvelope(fieldEnvelope, { "master-v1": master }, aad),
    plaintext,
  );
  await assert.rejects(openEnvelope(fieldEnvelope, { "master-v1": master }));
});

test("master key rotation preserves old reads and uses the new key ID for writes", async () => {
  const oldKey = new Uint8Array(32).fill(1);
  const currentKey = new Uint8Array(32).fill(2);
  const oldEnvelope = await seal(AES_256_GCM_ENVELOPE, "master-2025", oldKey, new TextEncoder().encode("old"));
  const currentEnvelope = await seal(
    AES_256_GCM_ENVELOPE,
    "master-2026",
    currentKey,
    new TextEncoder().encode("new"),
  );
  const keyring = { "master-2025": oldKey, "master-2026": currentKey };
  assert.equal(new TextDecoder().decode(await openEnvelope(oldEnvelope, keyring)), "old");
  assert.equal(new TextDecoder().decode(await openEnvelope(currentEnvelope, keyring)), "new");
  await assert.rejects(
    openEnvelope(oldEnvelope, { "master-2026": currentKey }),
    /No decryption key/,
  );
});

test("Ed25519 signed envelopes bind their key ID and message", async () => {
  const seed = bytes("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60");
  const publicKey = bytes("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a");
  const message = new TextEncoder().encode("audit manifest");
  const signature = await sign("audit-2026", seed, message);
  assert.equal(signature.alg, ED25519);
  assert.equal(
    await verify(signature, { "audit-2026": publicKey }, message),
    true,
  );
  assert.equal(
    await verify(signature, { "audit-2026": publicKey }, new TextEncoder().encode("changed")),
    false,
  );
});
