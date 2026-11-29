// Threat model: protects against network and database readers, not compromised runtimes or key stores.
import {
  CipherSuite,
  HkdfSha256,
} from "@hpke/core";
import { Chacha20Poly1305 } from "@hpke/chacha20poly1305";
import { DhkemX25519HkdfSha256 } from "@hpke/dhkem-x25519";
import {
  AEAD_REGISTRY,
  CHACHA20_POLY1305,
  HYBRID_X25519_ML_KEM_768,
  KEM_REGISTRY,
  SIGNER_REGISTRY,
} from "./registry.js";

export const ENVELOPE_VERSION = 2 as const;
export const LEGACY_ENVELOPE_VERSION = 1 as const;
export const HPKE_X25519_CHACHA20 = "HPKE-X25519-HKDF-SHA256-CHACHA20POLY1305";
export const AES_256_GCM_ENVELOPE = "AES-256-GCM-ENVELOPE";
export const ED25519 = "ED25519";
export const HYBRID_HPKE_X25519_CHACHA20 =
  "HPKE-X25519-ML-KEM-768-HKDF-SHA256-CHACHA20POLY1305";

export interface Envelope {
  v: 1 | 2;
  alg: string;
  kid: string;
  nonce: string;
  ct: string;
  wrapped_key?: WrappedKeyEnvelope;
}

export interface WrappedKeyEnvelope {
  v: 2;
  alg: string;
  kid: string;
  nonce: string;
  ct: string;
  payload_v?: 1;
}

export interface AlgorithmHandler {
  seal?: (
    kid: string,
    key: Uint8Array,
    plaintext: Uint8Array,
    aad: Uint8Array,
  ) => Promise<{ nonce: Uint8Array; ciphertext: Uint8Array }>;
  open?: (
    kid: string,
    key: Uint8Array,
    nonce: Uint8Array,
    ciphertext: Uint8Array,
    aad: Uint8Array,
  ) => Promise<Uint8Array>;
  sign?: (
    kid: string,
    key: Uint8Array,
    message: Uint8Array,
  ) => Promise<{ nonce: Uint8Array; signature: Uint8Array }>;
  verify?: (
    kid: string,
    key: Uint8Array,
    message: Uint8Array,
    signature: Uint8Array,
  ) => Promise<boolean>;
  sealV2?: (
    kid: string,
    key: Uint8Array,
    plaintext: Uint8Array,
    aad: Uint8Array,
  ) => Promise<{ nonce: Uint8Array; ciphertext: Uint8Array; wrappedKey?: WrappedKeyEnvelope }>;
  openV2?: (
    kid: string,
    key: Uint8Array,
    nonce: Uint8Array,
    ciphertext: Uint8Array,
    wrappedKey: WrappedKeyEnvelope | undefined,
    aad: Uint8Array,
  ) => Promise<Uint8Array>;
  signV2?: (
    kid: string,
    key: Uint8Array,
    message: Uint8Array,
  ) => Promise<{ nonce: Uint8Array; signature: Uint8Array }>;
  verifyV2?: (
    kid: string,
    key: Uint8Array,
    message: Uint8Array,
    signature: Uint8Array,
  ) => Promise<boolean>;
}

const envelopeFields = ["alg", "ct", "kid", "nonce", "v"];
const kidPattern = /^[A-Za-z0-9._-]{1,112}$/;
const wrapPrefixBytes = 1 + 12 + 48;
const hpkeEncBytes = 32;
const encoder = new TextEncoder();
const privateKeyPrefix = new Uint8Array([
  0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70,
  0x04, 0x22, 0x04, 0x20,
]);

function webCrypto(): Crypto {
  if (!globalThis.crypto?.subtle) {
    throw new Error("Web Crypto API is not available in this runtime.");
  }
  return globalThis.crypto;
}

function validateKid(kid: string): void {
  if (!kidPattern.test(kid)) {
    throw new Error("kid must be 1-112 ASCII letters, digits, '.', '_' or '-'.");
  }
}

function concat(...values: Uint8Array[]): Uint8Array {
  const result = new Uint8Array(values.reduce((length, value) => length + value.length, 0));
  let offset = 0;
  for (const value of values) {
    result.set(value, offset);
    offset += value.length;
  }
  return result;
}

function arrayBuffer(value: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(value.length);
  copy.set(value);
  return copy.buffer;
}

function base64UrlEncode(value: Uint8Array): string {
  let binary = "";
  for (let offset = 0; offset < value.length; offset += 0x8000) {
    binary += String.fromCharCode(...value.subarray(offset, offset + 0x8000));
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function base64UrlDecode(value: string): Uint8Array {
  if (!/^[A-Za-z0-9_-]*$/.test(value) || value.length % 4 === 1) {
    throw new Error("Envelope binary fields must be unpadded base64url strings.");
  }
  const standard = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(standard + "=".repeat((4 - (standard.length % 4)) % 4));
  const decoded = Uint8Array.from(binary, (char) => char.charCodeAt(0));
  if (base64UrlEncode(decoded) !== value) {
    throw new Error("Envelope binary field is not canonical base64url.");
  }
  return decoded;
}

function protectedHeader(
  alg: string,
  kid: string,
  version: 1 | 2 = LEGACY_ENVELOPE_VERSION,
): Uint8Array {
  return encoder.encode(JSON.stringify({ alg, kid, v: version }));
}

function envelopeAad(
  alg: string,
  kid: string,
  purpose: string,
  externalAad: Uint8Array,
  version: 1 | 2 = LEGACY_ENVELOPE_VERSION,
): Uint8Array {
  return concat(
    encoder.encode(`KIBICHI-CRYPTO-V${version}\0${purpose}\0`),
    protectedHeader(alg, kid, version),
    new Uint8Array([0]),
    externalAad,
  );
}

function hpkeInfo(kid: string): Uint8Array {
  return concat(encoder.encode("KIBICHI-HPKE-V1\0"), encoder.encode(kid));
}

function hpkeInfoV2(kid: string): Uint8Array {
  return concat(encoder.encode("KIBICHI-HPKE-V2\0"), encoder.encode(kid));
}

function hpkeSuite(): CipherSuite {
  return new CipherSuite({
    kem: new DhkemX25519HkdfSha256(),
    kdf: new HkdfSha256(),
    aead: new Chacha20Poly1305(),
  });
}

async function hpkeKeyPair(): Promise<{ privateKey: Uint8Array; publicKey: Uint8Array }> {
  const suite = hpkeSuite();
  const pair = await suite.kem.generateKeyPair();
  return {
    privateKey: new Uint8Array(await suite.kem.serializePrivateKey(pair.privateKey)),
    publicKey: new Uint8Array(await suite.kem.serializePublicKey(pair.publicKey)),
  };
}

async function hpkeSeal(
  kid: string,
  publicKey: Uint8Array,
  plaintext: Uint8Array,
  aad: Uint8Array,
): Promise<{ nonce: Uint8Array; ciphertext: Uint8Array }> {
  const suite = hpkeSuite();
  const recipientPublicKey = await suite.kem.deserializePublicKey(publicKey);
  const sender = await suite.createSenderContext({
    recipientPublicKey,
    info: hpkeInfo(kid),
  });
  const sealed = new Uint8Array(await sender.seal(plaintext, aad));
  return {
    nonce: new Uint8Array(),
    ciphertext: concat(new Uint8Array(sender.enc), sealed),
  };
}

async function hpkeOpen(
  kid: string,
  privateKey: Uint8Array,
  nonce: Uint8Array,
  ciphertext: Uint8Array,
  aad: Uint8Array,
): Promise<Uint8Array> {
  if (nonce.length !== 0 || ciphertext.length < hpkeEncBytes + 16) {
    throw new Error("Malformed HPKE envelope.");
  }
  const suite = hpkeSuite();
  const recipientKey = await suite.kem.deserializePrivateKey(privateKey);
  const recipient = await suite.createRecipientContext({
    recipientKey,
    enc: ciphertext.subarray(0, hpkeEncBytes),
    info: hpkeInfo(kid),
  });
  return new Uint8Array(await recipient.open(ciphertext.subarray(hpkeEncBytes), aad));
}

async function hpkeSealV2(
  kid: string,
  publicKey: Uint8Array,
  plaintext: Uint8Array,
  aad: Uint8Array,
): Promise<{ nonce: Uint8Array; ciphertext: Uint8Array }> {
  const suite = hpkeSuite();
  const recipientPublicKey = await suite.kem.deserializePublicKey(publicKey);
  const sender = await suite.createSenderContext({
    recipientPublicKey,
    info: hpkeInfoV2(kid),
  });
  const sealed = new Uint8Array(
    await sender.seal(
      plaintext,
      envelopeAad(HPKE_X25519_CHACHA20, kid, "payload", aad, ENVELOPE_VERSION),
    ),
  );
  return {
    nonce: new Uint8Array(),
    ciphertext: concat(new Uint8Array(sender.enc), sealed),
  };
}

async function hpkeOpenV2(
  kid: string,
  privateKey: Uint8Array,
  nonce: Uint8Array,
  ciphertext: Uint8Array,
  wrappedKey: WrappedKeyEnvelope | undefined,
  aad: Uint8Array,
): Promise<Uint8Array> {
  if (wrappedKey || nonce.length !== 0 || ciphertext.length < hpkeEncBytes + 16) {
    throw new Error("Malformed HPKE envelope.");
  }
  const suite = hpkeSuite();
  const recipientKey = await suite.kem.deserializePrivateKey(privateKey);
  const recipient = await suite.createRecipientContext({
    recipientKey,
    enc: ciphertext.subarray(0, hpkeEncBytes),
    info: hpkeInfoV2(kid),
  });
  return new Uint8Array(
    await recipient.open(
      ciphertext.subarray(hpkeEncBytes),
      envelopeAad(HPKE_X25519_CHACHA20, kid, "payload", aad, ENVELOPE_VERSION),
    ),
  );
}

function randomBytes(length: number): Uint8Array {
  return webCrypto().getRandomValues(new Uint8Array(length));
}

async function aesSeal(
  kid: string,
  masterKey: Uint8Array,
  plaintext: Uint8Array,
  aad: Uint8Array,
): Promise<{ nonce: Uint8Array; ciphertext: Uint8Array }> {
  if (masterKey.length !== 32) {
    throw new Error("AES-256-GCM master keys must be exactly 32 bytes.");
  }
  const crypto = webCrypto();
  const dataKey = randomBytes(32);
  const dataNonce = randomBytes(12);
  const wrapNonce = randomBytes(12);
  const wrappingKey = await crypto.subtle.importKey("raw", arrayBuffer(masterKey), "AES-GCM", false, [
    "encrypt",
  ]);
  const wrappedKey = new Uint8Array(
    await crypto.subtle.encrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(wrapNonce),
        additionalData: arrayBuffer(envelopeAad(AES_256_GCM_ENVELOPE, kid, "wrap", aad)),
        tagLength: 128,
      },
      wrappingKey,
      arrayBuffer(dataKey),
    ),
  );
  const recordKey = await crypto.subtle.importKey("raw", arrayBuffer(dataKey), "AES-GCM", false, [
    "encrypt",
  ]);
  const encrypted = new Uint8Array(
    await crypto.subtle.encrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(dataNonce),
        additionalData: arrayBuffer(envelopeAad(AES_256_GCM_ENVELOPE, kid, "data", aad)),
        tagLength: 128,
      },
      recordKey,
      arrayBuffer(plaintext),
    ),
  );
  return {
    nonce: dataNonce,
    ciphertext: concat(new Uint8Array([1]), wrapNonce, wrappedKey, encrypted),
  };
}

async function aesOpen(
  kid: string,
  masterKey: Uint8Array,
  nonce: Uint8Array,
  ciphertext: Uint8Array,
  aad: Uint8Array,
): Promise<Uint8Array> {
  if (masterKey.length !== 32 || nonce.length !== 12) {
    throw new Error("Malformed AES-256-GCM envelope or master key.");
  }
  if (ciphertext.length < wrapPrefixBytes + 16 || ciphertext[0] !== 1) {
    throw new Error("Malformed AES-256-GCM envelope payload.");
  }
  const crypto = webCrypto();
  const wrapNonce = ciphertext.subarray(1, 13);
  const wrappedKey = ciphertext.subarray(13, wrapPrefixBytes);
  const encrypted = ciphertext.subarray(wrapPrefixBytes);
  const wrappingKey = await crypto.subtle.importKey("raw", arrayBuffer(masterKey), "AES-GCM", false, [
    "decrypt",
  ]);
  const dataKey = new Uint8Array(
    await crypto.subtle.decrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(wrapNonce),
        additionalData: arrayBuffer(envelopeAad(AES_256_GCM_ENVELOPE, kid, "wrap", aad)),
        tagLength: 128,
      },
      wrappingKey,
      arrayBuffer(wrappedKey),
    ),
  );
  if (dataKey.length !== 32) {
    throw new Error("Unwrapped record data key has an invalid size.");
  }
  const recordKey = await crypto.subtle.importKey("raw", arrayBuffer(dataKey), "AES-GCM", false, [
    "decrypt",
  ]);
  return new Uint8Array(
    await crypto.subtle.decrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(nonce),
        additionalData: arrayBuffer(envelopeAad(AES_256_GCM_ENVELOPE, kid, "data", aad)),
        tagLength: 128,
      },
      recordKey,
      arrayBuffer(encrypted),
    ),
  );
}

async function aesSealV2(
  kid: string,
  masterKey: Uint8Array,
  plaintext: Uint8Array,
  aad: Uint8Array,
): Promise<{ nonce: Uint8Array; ciphertext: Uint8Array; wrappedKey: WrappedKeyEnvelope }> {
  if (masterKey.length !== 32) {
    throw new Error("AES-256-GCM master keys must be exactly 32 bytes.");
  }
  const crypto = webCrypto();
  const dataKey = randomBytes(32);
  const dataNonce = randomBytes(12);
  const wrapNonce = randomBytes(12);
  const wrappingKey = await crypto.subtle.importKey("raw", arrayBuffer(masterKey), "AES-GCM", false, [
    "encrypt",
  ]);
  const wrappedKey = new Uint8Array(
    await crypto.subtle.encrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(wrapNonce),
        additionalData: arrayBuffer(
          envelopeAad(AES_256_GCM_ENVELOPE, kid, "wrap", aad, ENVELOPE_VERSION),
        ),
        tagLength: 128,
      },
      wrappingKey,
      arrayBuffer(dataKey),
    ),
  );
  const recordKey = await crypto.subtle.importKey("raw", arrayBuffer(dataKey), "AES-GCM", false, [
    "encrypt",
  ]);
  const ciphertext = new Uint8Array(
    await crypto.subtle.encrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(dataNonce),
        additionalData: arrayBuffer(
          envelopeAad(AES_256_GCM_ENVELOPE, kid, "data", aad, ENVELOPE_VERSION),
        ),
        tagLength: 128,
      },
      recordKey,
      arrayBuffer(plaintext),
    ),
  );
  return {
    nonce: dataNonce,
    ciphertext,
    wrappedKey: {
      v: ENVELOPE_VERSION,
      alg: "AES-256-GCM-KEY-WRAP",
      kid,
      nonce: base64UrlEncode(wrapNonce),
      ct: base64UrlEncode(wrappedKey),
    },
  };
}

async function aesOpenV2(
  kid: string,
  masterKey: Uint8Array,
  nonce: Uint8Array,
  ciphertext: Uint8Array,
  wrappedKey: WrappedKeyEnvelope | undefined,
  aad: Uint8Array,
): Promise<Uint8Array> {
  if (!wrappedKey || wrappedKey.v !== ENVELOPE_VERSION ||
      wrappedKey.alg !== "AES-256-GCM-KEY-WRAP") {
    throw new Error("Malformed AES-256-GCM v2 wrapped key.");
  }
  if (masterKey.length !== 32 || nonce.length !== 12) {
    throw new Error("Malformed AES-256-GCM envelope or master key.");
  }
  const wrapNonce = base64UrlDecode(wrappedKey.nonce);
  const encryptedDataKey = base64UrlDecode(wrappedKey.ct);
  if (wrapNonce.length !== 12 || encryptedDataKey.length < 16) {
    throw new Error("Malformed wrapped key.");
  }
  const crypto = webCrypto();
  const wrappingKey = await crypto.subtle.importKey("raw", arrayBuffer(masterKey), "AES-GCM", false, [
    "decrypt",
  ]);
  const dataKey = new Uint8Array(
    await crypto.subtle.decrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(wrapNonce),
        additionalData: arrayBuffer(
          envelopeAad(AES_256_GCM_ENVELOPE, wrappedKey.kid, "wrap", aad, ENVELOPE_VERSION),
        ),
        tagLength: 128,
      },
      wrappingKey,
      arrayBuffer(encryptedDataKey),
    ),
  );
  if (dataKey.length !== 32) {
    throw new Error("Unwrapped record data key has an invalid size.");
  }
  const recordKey = await crypto.subtle.importKey("raw", arrayBuffer(dataKey), "AES-GCM", false, [
    "decrypt",
  ]);
  return new Uint8Array(
    await crypto.subtle.decrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(nonce),
        additionalData: arrayBuffer(
          envelopeAad(
            AES_256_GCM_ENVELOPE,
            kid,
            "data",
            aad,
            wrappedKey.payload_v === LEGACY_ENVELOPE_VERSION
              ? LEGACY_ENVELOPE_VERSION
              : ENVELOPE_VERSION,
          ),
        ),
        tagLength: 128,
      },
      recordKey,
      arrayBuffer(ciphertext),
    ),
  );
}

async function importEdPrivateKey(seed: Uint8Array): Promise<CryptoKey> {
  if (seed.length !== 32) {
    throw new Error("Ed25519 private keys must be 32-byte seeds.");
  }
  return webCrypto().subtle.importKey(
    "pkcs8",
    arrayBuffer(concat(privateKeyPrefix, seed)),
    { name: "Ed25519" },
    false,
    ["sign"],
  );
}

async function ed25519Sign(
  kid: string,
  seed: Uint8Array,
  message: Uint8Array,
): Promise<{ nonce: Uint8Array; signature: Uint8Array }> {
  const key = await importEdPrivateKey(seed);
  const signature = new Uint8Array(
    await webCrypto().subtle.sign(
      "Ed25519",
      key,
      arrayBuffer(concat(
        encoder.encode("KIBICHI-SIGNATURE-V1\0"),
        protectedHeader(ED25519, kid),
        new Uint8Array([0]),
        message,
      )),
    ),
  );
  return { nonce: new Uint8Array(), signature };
}

async function ed25519Verify(
  kid: string,
  publicKey: Uint8Array,
  message: Uint8Array,
  signature: Uint8Array,
): Promise<boolean> {
  if (publicKey.length !== 32 || signature.length !== 64) {
    return false;
  }
  try {
    const key = await webCrypto().subtle.importKey(
      "raw",
      arrayBuffer(publicKey),
      { name: "Ed25519" },
      false,
      ["verify"],
    );
    return await webCrypto().subtle.verify(
      "Ed25519",
      key,
      arrayBuffer(signature),
      arrayBuffer(concat(
        encoder.encode("KIBICHI-SIGNATURE-V1\0"),
        protectedHeader(ED25519, kid),
        new Uint8Array([0]),
        message,
      )),
    );
  } catch {
    return false;
  }
}

async function ed25519SignV2(
  kid: string,
  seed: Uint8Array,
  message: Uint8Array,
): Promise<{ nonce: Uint8Array; signature: Uint8Array }> {
  const key = await importEdPrivateKey(seed);
  const signature = new Uint8Array(
    await webCrypto().subtle.sign(
      "Ed25519",
      key,
      arrayBuffer(concat(
        encoder.encode("KIBICHI-SIGNATURE-V2\0"),
        protectedHeader(ED25519, kid, ENVELOPE_VERSION),
        new Uint8Array([0]),
        message,
      )),
    ),
  );
  return { nonce: new Uint8Array(), signature };
}

async function ed25519VerifyV2(
  kid: string,
  publicKey: Uint8Array,
  message: Uint8Array,
  signature: Uint8Array,
): Promise<boolean> {
  if (publicKey.length !== 32 || signature.length !== 64) {
    return false;
  }
  try {
    const key = await webCrypto().subtle.importKey(
      "raw",
      arrayBuffer(publicKey),
      { name: "Ed25519" },
      false,
      ["verify"],
    );
    return await webCrypto().subtle.verify(
      "Ed25519",
      key,
      arrayBuffer(signature),
      arrayBuffer(concat(
        encoder.encode("KIBICHI-SIGNATURE-V2\0"),
        protectedHeader(ED25519, kid, ENVELOPE_VERSION),
        new Uint8Array([0]),
        message,
      )),
    );
  } catch {
    return false;
  }
}

export const algorithmRegistry = new Map<string, AlgorithmHandler>([
  [
    HPKE_X25519_CHACHA20,
    {
      seal: hpkeSeal,
      open: hpkeOpen,
      sealV2: hpkeSealV2,
      openV2: hpkeOpenV2,
    },
  ],
  [
    AES_256_GCM_ENVELOPE,
    {
      seal: aesSeal,
      open: aesOpen,
      sealV2: aesSealV2,
      openV2: aesOpenV2,
    },
  ],
  [
    ED25519,
    {
      sign: ed25519Sign,
      verify: ed25519Verify,
      signV2: ed25519SignV2,
      verifyV2: ed25519VerifyV2,
    },
  ],
]);

export function registerAlgorithm(
  name: string,
  handler: AlgorithmHandler,
  replace = false,
): void {
  validateKid(name);
  if (algorithmRegistry.has(name) && !replace) {
    throw new Error(`Algorithm ${name} is already registered.`);
  }
  algorithmRegistry.set(name, handler);
}

export async function seal(
  alg: string,
  kid: string,
  key: Uint8Array,
  plaintext: Uint8Array,
  aad = new Uint8Array(),
): Promise<Envelope> {
  validateKid(kid);
  if (alg === HYBRID_HPKE_X25519_CHACHA20) {
    const kem = KEM_REGISTRY.get(HYBRID_X25519_ML_KEM_768);
    const aead = AEAD_REGISTRY.get(CHACHA20_POLY1305);
    if (!kem || !aead) {
      throw new Error(`Algorithm ${alg} is disabled or unavailable.`);
    }
    const { encapsulation, sharedSecret } = await kem.encapsulate(key);
    const { nonce, ciphertext } = await aead.encrypt(
      sharedSecret,
      plaintext,
      envelopeAad(alg, kid, "payload", aad, ENVELOPE_VERSION),
    );
    const size = new Uint8Array(4);
    new DataView(size.buffer).setUint32(0, encapsulation.length);
    return {
      v: ENVELOPE_VERSION,
      alg,
      kid,
      nonce: base64UrlEncode(nonce),
      ct: base64UrlEncode(concat(size, encapsulation, ciphertext)),
    };
  }
  const handler = algorithmRegistry.get(alg);
  if (!handler?.sealV2) {
    throw new Error(`Algorithm ${alg} cannot encrypt.`);
  }
  const { nonce, ciphertext, wrappedKey } = await handler.sealV2(kid, key, plaintext, aad);
  const envelope: Envelope = {
    v: ENVELOPE_VERSION,
    alg,
    kid,
    nonce: base64UrlEncode(nonce),
    ct: base64UrlEncode(ciphertext),
  };
  if (wrappedKey) {
    envelope.wrapped_key = wrappedKey;
  }
  return envelope;
}

export async function sealForPurpose(
  purpose: string,
  kid: string,
  key: Uint8Array,
  plaintext: Uint8Array,
  policy: { purposes: Record<string, { envelope_alg: string }> },
  aad = new Uint8Array(),
): Promise<Envelope> {
  const purposePolicy = policy.purposes[purpose];
  if (!purposePolicy?.envelope_alg) {
    throw new Error(`Crypto policy has no active envelope algorithm for ${purpose}.`);
  }
  return seal(purposePolicy.envelope_alg, kid, key, plaintext, aad);
}

function parseEnvelope(value: unknown): {
  envelope: Envelope;
  version: 1 | 2;
  nonce: Uint8Array;
  ciphertext: Uint8Array;
  wrappedKey?: WrappedKeyEnvelope;
} {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error("Envelope must be an object.");
  }
  const envelope = value as Record<string, unknown>;
  const keys = Object.keys(envelope).sort();
  const version = envelope.v;
  const expected = [...envelopeFields];
  if (version === ENVELOPE_VERSION && "wrapped_key" in envelope) {
    expected.push("wrapped_key");
  }
  expected.sort();
  if (keys.length !== expected.length || keys.some((key, index) => key !== expected[index])) {
    throw new Error("Envelope fields do not match its version.");
  }
  if (version !== ENVELOPE_VERSION && version !== LEGACY_ENVELOPE_VERSION) {
    throw new Error("Unsupported envelope version.");
  }
  if (
    typeof envelope.alg !== "string" ||
    typeof envelope.kid !== "string" ||
    typeof envelope.nonce !== "string" ||
    typeof envelope.ct !== "string"
  ) {
    throw new Error("Envelope fields have invalid types.");
  }
  let wrappedKey: WrappedKeyEnvelope | undefined;
  if ("wrapped_key" in envelope) {
    const rawWrappedKey = envelope.wrapped_key;
    if (
      typeof rawWrappedKey !== "object" ||
      rawWrappedKey === null ||
      Array.isArray(rawWrappedKey)
    ) {
      throw new Error("wrapped_key must be an object.");
    }
    const candidate = rawWrappedKey as Record<string, unknown>;
    const wrappedFields = Object.keys(candidate).sort();
    if (
      !["alg,ct,kid,nonce,v", "alg,ct,kid,nonce,payload_v,v"].includes(
        wrappedFields.join(","),
      ) ||
      candidate.v !== ENVELOPE_VERSION ||
      typeof candidate.alg !== "string" ||
      typeof candidate.kid !== "string" ||
      typeof candidate.nonce !== "string" ||
      typeof candidate.ct !== "string"
    ) {
      throw new Error("wrapped_key fields are invalid.");
    }
    validateKid(candidate.kid);
    if (candidate.alg !== "AES-256-GCM-KEY-WRAP") {
      throw new Error("Unsupported wrapped-key algorithm.");
    }
    if (
      candidate.payload_v !== undefined &&
      candidate.payload_v !== LEGACY_ENVELOPE_VERSION
    ) {
      throw new Error("Unsupported payload encryption version.");
    }
    wrappedKey = {
      v: ENVELOPE_VERSION,
      alg: candidate.alg,
      kid: candidate.kid,
      nonce: candidate.nonce,
      ct: candidate.ct,
      ...(candidate.payload_v === LEGACY_ENVELOPE_VERSION ? { payload_v: 1 } : {}),
    };
  }
  validateKid(envelope.kid);
  return {
    envelope: {
      v: version,
      alg: envelope.alg,
      kid: envelope.kid,
      nonce: envelope.nonce,
      ct: envelope.ct,
    },
    version,
    nonce: base64UrlDecode(envelope.nonce),
    ciphertext: base64UrlDecode(envelope.ct),
    ...(wrappedKey === undefined ? {} : { wrappedKey }),
  };
}

export async function openEnvelope(
  value: unknown,
  keys: Readonly<Record<string, Uint8Array>>,
  aad = new Uint8Array(),
): Promise<Uint8Array> {
  const { envelope, version, nonce, ciphertext, wrappedKey } = parseEnvelope(value);
  const keyId = version === ENVELOPE_VERSION && wrappedKey ? wrappedKey.kid : envelope.kid;
  const key = keys[keyId];
  if (!key) {
    throw new Error(`No decryption key is registered for kid ${keyId}.`);
  }
  if (envelope.alg === HYBRID_HPKE_X25519_CHACHA20) {
    if (version !== ENVELOPE_VERSION || wrappedKey || ciphertext.length < 4) {
      throw new Error("Malformed hybrid HPKE envelope.");
    }
    const kem = KEM_REGISTRY.get(HYBRID_X25519_ML_KEM_768);
    const aead = AEAD_REGISTRY.get(CHACHA20_POLY1305);
    if (!kem || !aead) {
      throw new Error(`Algorithm ${envelope.alg} is disabled or unavailable.`);
    }
    const encapsulationLength = new DataView(
      ciphertext.buffer,
      ciphertext.byteOffset,
      ciphertext.byteLength,
    ).getUint32(0);
    if (
      encapsulationLength === 0 ||
      ciphertext.length < 4 + encapsulationLength + 16
    ) {
      throw new Error("Malformed hybrid HPKE encapsulation.");
    }
    const sharedSecret = await kem.decapsulate(
      key,
      ciphertext.subarray(4, 4 + encapsulationLength),
    );
    return aead.decrypt(
      sharedSecret,
      nonce,
      ciphertext.subarray(4 + encapsulationLength),
      envelopeAad(
        envelope.alg,
        envelope.kid,
        "payload",
        aad,
        ENVELOPE_VERSION,
      ),
    );
  }
  const handler = algorithmRegistry.get(envelope.alg);
  if (!handler?.open) {
    throw new Error(`Algorithm ${envelope.alg} cannot decrypt.`);
  }
  if (version === ENVELOPE_VERSION) {
    if (!handler.openV2) {
      throw new Error(`Algorithm ${envelope.alg} cannot decrypt v2 envelopes.`);
    }
    return handler.openV2(envelope.kid, key, nonce, ciphertext, wrappedKey, aad);
  }
  if (!handler.open) {
    throw new Error(`Algorithm ${envelope.alg} cannot decrypt legacy envelopes.`);
  }
  return handler.open(envelope.kid, key, nonce, ciphertext, aad);
}

export async function rewrapDataKey(
  value: unknown,
  oldKey: Uint8Array,
  newKid: string,
  newKey: Uint8Array,
  aad = new Uint8Array(),
): Promise<Envelope> {
  const { envelope, version, nonce, ciphertext, wrappedKey } = parseEnvelope(value);
  if (envelope.alg !== AES_256_GCM_ENVELOPE) {
    throw new Error("Only AES-256-GCM envelopes can be rewrapped without payload decryption.");
  }
  validateKid(newKid);
  if (oldKey.length !== 32 || newKey.length !== 32) {
    throw new Error("AES-256-GCM master keys must be exactly 32 bytes.");
  }
  const crypto = webCrypto();
  let oldKid: string;
  let wrapNonce: Uint8Array;
  let encryptedDataKey: Uint8Array;
  let encryptedPayload: Uint8Array;
  let payloadVersion: 1 | 2;
  if (version === LEGACY_ENVELOPE_VERSION) {
    const wrapPrefixLength = 1 + 12 + 32 + 16;
    if (
      ciphertext.length < wrapPrefixLength + 16 ||
      ciphertext[0] !== LEGACY_ENVELOPE_VERSION
    ) {
      throw new Error("Malformed legacy AES-256-GCM envelope.");
    }
    oldKid = envelope.kid;
    wrapNonce = ciphertext.slice(1, 13);
    encryptedDataKey = ciphertext.slice(13, wrapPrefixLength);
    encryptedPayload = ciphertext.slice(wrapPrefixLength);
    payloadVersion = LEGACY_ENVELOPE_VERSION;
  } else {
    if (!wrappedKey) {
      throw new Error("AES-256-GCM v2 envelope is missing wrapped_key metadata.");
    }
    oldKid = wrappedKey.kid;
    wrapNonce = base64UrlDecode(wrappedKey.nonce);
    encryptedDataKey = base64UrlDecode(wrappedKey.ct);
    encryptedPayload = ciphertext;
    payloadVersion = wrappedKey.payload_v ?? ENVELOPE_VERSION;
    if (wrapNonce.length !== 12 || encryptedDataKey.length < 16) {
      throw new Error("Malformed wrapped key.");
    }
  }
  const oldMasterKey = await crypto.subtle.importKey("raw", arrayBuffer(oldKey), "AES-GCM", false, [
    "decrypt",
  ]);
  const dataKey = new Uint8Array(
    await crypto.subtle.decrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(wrapNonce),
        additionalData: arrayBuffer(
          envelopeAad(
            AES_256_GCM_ENVELOPE,
            oldKid,
            "wrap",
            aad,
            version,
          ),
        ),
        tagLength: 128,
      },
      oldMasterKey,
      arrayBuffer(encryptedDataKey),
    ),
  );
  if (dataKey.length !== 32) {
    throw new Error("Unwrapped record data key has an invalid size.");
  }
  const nextNonce = crypto.getRandomValues(new Uint8Array(12));
  const nextMasterKey = await crypto.subtle.importKey("raw", arrayBuffer(newKey), "AES-GCM", false, [
    "encrypt",
  ]);
  const nextCiphertext = new Uint8Array(
    await crypto.subtle.encrypt(
      {
        name: "AES-GCM",
        iv: arrayBuffer(nextNonce),
        additionalData: arrayBuffer(
          envelopeAad(AES_256_GCM_ENVELOPE, newKid, "wrap", aad, ENVELOPE_VERSION),
        ),
        tagLength: 128,
      },
      nextMasterKey,
      arrayBuffer(dataKey),
    ),
  );
  const nextWrappedKey: WrappedKeyEnvelope = {
    v: ENVELOPE_VERSION,
    alg: "AES-256-GCM-KEY-WRAP",
    kid: newKid,
    nonce: base64UrlEncode(nextNonce),
    ct: base64UrlEncode(nextCiphertext),
    ...(payloadVersion === LEGACY_ENVELOPE_VERSION ? { payload_v: 1 } : {}),
  };
  return {
    ...envelope,
    v: ENVELOPE_VERSION,
    nonce: base64UrlEncode(nonce),
    ct: base64UrlEncode(encryptedPayload),
    wrapped_key: nextWrappedKey,
  };
}

export async function sign(
  kid: string,
  privateKey: Uint8Array,
  message: Uint8Array,
  alg = ED25519,
): Promise<Envelope> {
  validateKid(kid);
  const handler = algorithmRegistry.get(alg);
  let nonce: Uint8Array;
  let signature: Uint8Array;
  if (handler?.signV2) {
    ({ nonce, signature } = await handler.signV2(kid, privateKey, message));
  } else {
    const signer = SIGNER_REGISTRY.get(alg);
    if (!signer) {
      throw new Error(`Algorithm ${alg} cannot sign.`);
    }
    const signedMessage = concat(
      encoder.encode("KIBICHI-SIGNATURE-V2\0"),
      protectedHeader(alg, kid, ENVELOPE_VERSION),
      new Uint8Array([0]),
      message,
    );
    nonce = new Uint8Array();
    signature = await signer.sign(privateKey, signedMessage);
  }
  return {
    v: ENVELOPE_VERSION,
    alg,
    kid,
    nonce: base64UrlEncode(nonce),
    ct: base64UrlEncode(signature),
  };
}

export async function verify(
  value: unknown,
  publicKeys: Readonly<Record<string, Uint8Array>>,
  message: Uint8Array,
): Promise<boolean> {
  try {
    const { envelope, version, nonce, ciphertext, wrappedKey } = parseEnvelope(value);
    if (nonce.length !== 0 || wrappedKey) {
      return false;
    }
    const handler = algorithmRegistry.get(envelope.alg);
    const key = publicKeys[envelope.kid];
    if (!handler || !key) {
      return false;
    }
    const verifier = version === LEGACY_ENVELOPE_VERSION ? handler.verify : handler.verifyV2;
    if (verifier) {
      return verifier(envelope.kid, key, message, ciphertext);
    }
    if (version !== ENVELOPE_VERSION) {
      return false;
    }
    const signer = SIGNER_REGISTRY.get(envelope.alg);
    if (!signer) {
      return false;
    }
    return signer.verify(
      key,
      concat(
        encoder.encode("KIBICHI-SIGNATURE-V2\0"),
        protectedHeader(envelope.alg, envelope.kid, ENVELOPE_VERSION),
        new Uint8Array([0]),
        message,
      ),
      ciphertext,
    );
  } catch {
    return false;
  }
}

export function encodeSignatureHeader(envelope: Envelope): string {
  if (envelope.v !== ENVELOPE_VERSION || envelope.nonce !== "") {
    throw new Error("Only v2 detached signature envelopes can be encoded for HTTP headers.");
  }
  return base64UrlEncode(encoder.encode(JSON.stringify(envelope)));
}

export { hpkeKeyPair as generateHpkeKeyPair };
export { base64UrlDecode as decodeBase64Url, base64UrlEncode as encodeBase64Url };
export * from "./registry.js";
