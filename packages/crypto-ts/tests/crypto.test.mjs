// Threat model: verifies standard crypto vectors and API behavior; test keys are public fixtures only.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import {
  AES_256_GCM_ENVELOPE,
  decodeBase64Url,
  ED25519,
  encodeBase64Url,
  HPKE_X25519_CHACHA20,
  HYBRID_HPKE_X25519_CHACHA20,
  generateHpkeKeyPair,
  openEnvelope,
  rewrapDataKey,
  seal,
  sealForPurpose,
  sign,
  verify,
} from "../dist/index.js";
import {
  HYBRID_ED25519_ML_DSA_65,
  HYBRID_X25519_ML_KEM_768,
  HASH_REGISTRY,
  KEM_REGISTRY,
  SHA_256,
  SIGNER_REGISTRY,
  enableHybridAlgorithms,
} from "../dist/registry.js";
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

test("SHA-256 registry matches the NIST known-answer vector", async () => {
  const digest = await HASH_REGISTRY.get(SHA_256).digest(
    new TextEncoder().encode("abc"),
  );
  assert.equal(
    hex(digest),
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
  );
});

test("ML-KEM-768 and ML-DSA-65 match deterministic regression vectors", async () => {
  const [{ ml_kem768 }, { ml_dsa65 }] = await Promise.all([
    import("@noble/post-quantum/ml-kem.js"),
    import("@noble/post-quantum/ml-dsa.js"),
  ]);
  const digest = (value) => createHash("sha256").update(value).digest("hex");
  const kemSeed = Uint8Array.from({ length: ml_kem768.lengths.seed }, (_, index) => index);
  const kemKeys = ml_kem768.keygen(kemSeed);
  const msgRand = Uint8Array.from(
    { length: ml_kem768.lengths.msgRand },
    (_, index) => index + 1,
  );
  const encapsulated = ml_kem768.encapsulate(kemKeys.publicKey, msgRand);
  assert.equal(
    digest(kemKeys.publicKey),
    "0b7934c83125c788995e2ba6bd761e33046b3e40571be53e023309a29f398cc9",
  );
  assert.equal(
    digest(encapsulated.cipherText),
    "c07570f53789890c0971be1b6dad6d7854b56450d1a6efd4b1a2563191207668",
  );
  assert.equal(
    digest(encapsulated.sharedSecret),
    "fe8742424255c807a029059721073c4100d3e1f2d2ab4e281eace02eda203cfe",
  );

  const dsaSeed = Uint8Array.from(
    { length: ml_dsa65.lengths.seed },
    (_, index) => 255 - index,
  );
  const dsaKeys = ml_dsa65.keygen(dsaSeed);
  const message = new TextEncoder().encode("Kibichi PQ deterministic vector");
  const signature = ml_dsa65.sign(message, dsaKeys.secretKey, { extraEntropy: false });
  assert.equal(
    digest(dsaKeys.publicKey),
    "7c86aaf483ee7a8739bf10d7d0e5e129236aadc20d2fd7551f5eaaeda5745bd5",
  );
  assert.equal(
    digest(signature),
    "3496f4f30cdfbd69bccfe443698ed70f69c122bf05d6d9652c1fd09824606cfd",
  );
  assert.equal(ml_dsa65.verify(signature, message, dsaKeys.publicKey), true);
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
  assert.equal(hpkeEnvelope.v, 2);
  assert.equal(hpkeEnvelope.alg, HPKE_X25519_CHACHA20);
  assert.equal(hpkeEnvelope.kid, "processing-v1");
  assert.equal(hpkeEnvelope.nonce, "");
  assert.deepEqual(
    await openEnvelope(hpkeEnvelope, { "processing-v1": recipient.privateKey }, aad),
    plaintext,
  );

  const fieldEnvelope = await seal(AES_256_GCM_ENVELOPE, "master-v1", master, plaintext, aad);
  assert.equal(fieldEnvelope.v, 2);
  assert.equal(fieldEnvelope.wrapped_key.v, 2);
  assert.equal(fieldEnvelope.wrapped_key.alg, "AES-256-GCM-KEY-WRAP");
  assert.equal(fieldEnvelope.wrapped_key.kid, "master-v1");
  assert.equal(fieldEnvelope.nonce.length, 16);
  assert.deepEqual(
    await openEnvelope(fieldEnvelope, { "master-v1": master }, aad),
    plaintext,
  );
  await assert.rejects(openEnvelope(fieldEnvelope, { "master-v1": master }));
});

test("legacy AES envelope remains readable", async () => {
  const master = new Uint8Array(32).fill(3);
  const dataKey = new Uint8Array(32).fill(4);
  const wrapNonce = new Uint8Array(12).fill(5);
  const dataNonce = new Uint8Array(12).fill(6);
  const plaintext = new TextEncoder().encode("legacy data");
  const header = new TextEncoder().encode(
    JSON.stringify({ alg: AES_256_GCM_ENVELOPE, kid: "legacy-v1", v: 1 }),
  );
  const aad = new TextEncoder().encode("signals.payload");
  const legacyAad = (purpose) =>
    new Uint8Array([
      ...new TextEncoder().encode(`KIBICHI-CRYPTO-V1\0${purpose}\0`),
      ...header,
      0,
      ...aad,
    ]);
  const masterCryptoKey = await crypto.subtle.importKey("raw", master, "AES-GCM", false, ["encrypt"]);
  const wrapped = new Uint8Array(
    await crypto.subtle.encrypt(
      { name: "AES-GCM", iv: wrapNonce, additionalData: legacyAad("wrap") },
      masterCryptoKey,
      dataKey,
    ),
  );
  const dataCryptoKey = await crypto.subtle.importKey("raw", dataKey, "AES-GCM", false, ["encrypt"]);
  const encrypted = new Uint8Array(
    await crypto.subtle.encrypt(
      { name: "AES-GCM", iv: dataNonce, additionalData: legacyAad("data") },
      dataCryptoKey,
      plaintext,
    ),
  );
  const legacy = {
    v: 1,
    alg: AES_256_GCM_ENVELOPE,
    kid: "legacy-v1",
    nonce: encodeBase64Url(dataNonce),
    ct: encodeBase64Url(new Uint8Array([1, ...wrapNonce, ...wrapped, ...encrypted])),
  };
  assert.deepEqual(
    await openEnvelope(legacy, { "legacy-v1": master }, aad),
    plaintext,
  );
  const nextMaster = new Uint8Array(32).fill(9);
  const upgraded = await rewrapDataKey(legacy, master, "legacy-v2", nextMaster, aad);
  assert.equal(upgraded.v, 2);
  assert.equal(upgraded.wrapped_key.payload_v, 1);
  assert.deepEqual(
    decodeBase64Url(upgraded.ct),
    decodeBase64Url(legacy.ct).slice(61),
  );
  assert.deepEqual(
    await openEnvelope(upgraded, { "legacy-v2": nextMaster }, aad),
    plaintext,
  );
});

test("wrapped data key rewrap leaves ciphertext and payload nonce unchanged", async () => {
  const oldKey = new Uint8Array(32).fill(1);
  const newKey = new Uint8Array(32).fill(2);
  const envelope = await seal(
    AES_256_GCM_ENVELOPE,
    "master-old",
    oldKey,
    new TextEncoder().encode("payload"),
  );
  const updated = await rewrapDataKey(envelope, oldKey, "master-new", newKey);
  assert.equal(updated.ct, envelope.ct);
  assert.equal(updated.nonce, envelope.nonce);
  assert.equal(updated.wrapped_key.kid, "master-new");
  assert.deepEqual(
    await openEnvelope(updated, { "master-new": newKey }),
    new TextEncoder().encode("payload"),
  );
});

test("policy algorithm swap preserves old reads and uses the new active algorithm", async () => {
  const policy = {
    purposes: {
      data_at_rest: { envelope_alg: AES_256_GCM_ENVELOPE },
    },
  };
  const oldMasterKey = new Uint8Array(32).fill(8);
  const oldEnvelope = await sealForPurpose(
    "data_at_rest",
    "master-old",
    oldMasterKey,
    new TextEncoder().encode("old data"),
    policy,
  );
  const recipient = await generateHpkeKeyPair();
  policy.purposes.data_at_rest.envelope_alg = HPKE_X25519_CHACHA20;
  const newEnvelope = await sealForPurpose(
    "data_at_rest",
    "transport-current",
    recipient.publicKey,
    new TextEncoder().encode("new data"),
    policy,
  );

  assert.equal(oldEnvelope.alg, AES_256_GCM_ENVELOPE);
  assert.equal(newEnvelope.alg, HPKE_X25519_CHACHA20);
  assert.deepEqual(
    await openEnvelope(oldEnvelope, { "master-old": oldMasterKey }),
    new TextEncoder().encode("old data"),
  );
  assert.deepEqual(
    await openEnvelope(newEnvelope, { "transport-current": recipient.privateKey }),
    new TextEncoder().encode("new data"),
  );
});

test("unknown algorithms fail closed", async () => {
  await assert.rejects(
    seal("UNKNOWN-ALG", "test-kid", new Uint8Array(32), new Uint8Array()),
    /cannot encrypt/,
  );
  assert.equal(
    await verify(
      { v: 2, alg: "UNKNOWN-ALG", kid: "test-kid", nonce: "", ct: "" },
      { "test-kid": new Uint8Array() },
      new Uint8Array(),
    ),
    false,
  );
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

test("hybrid algorithms stay disabled until explicitly enabled", async () => {
  assert.equal(KEM_REGISTRY.has(HYBRID_X25519_ML_KEM_768), false);
  assert.equal(SIGNER_REGISTRY.has(HYBRID_ED25519_ML_DSA_65), false);
  await enableHybridAlgorithms();

  const kem = KEM_REGISTRY.get(HYBRID_X25519_ML_KEM_768);
  const kemKeys = await kem.generateKeypair();
  const encapsulated = await kem.encapsulate(kemKeys.publicKey);
  assert.deepEqual(
    await kem.decapsulate(kemKeys.privateKey, encapsulated.encapsulation),
    encapsulated.sharedSecret,
  );
  assert.ok(kemKeys.publicKey.length > 1184);
  assert.ok(encapsulated.encapsulation.length > 1088);
  const hybridEnvelope = await seal(
    HYBRID_HPKE_X25519_CHACHA20,
    "hybrid-test",
    kemKeys.publicKey,
    new TextEncoder().encode("hybrid payload"),
  );
  assert.deepEqual(
    await openEnvelope(hybridEnvelope, { "hybrid-test": kemKeys.privateKey }),
    new TextEncoder().encode("hybrid payload"),
  );

  const signer = SIGNER_REGISTRY.get(HYBRID_ED25519_ML_DSA_65);
  const signingKeys = await signer.generateKeypair();
  const message = new TextEncoder().encode("hybrid signature regression");
  const signature = await signer.sign(signingKeys.privateKey, message);
  assert.ok(signature.length > 3309);
  assert.equal(await signer.verify(signingKeys.publicKey, message, signature), true);
  assert.equal(await signer.verify(signingKeys.publicKey, new Uint8Array(), signature), false);
});
