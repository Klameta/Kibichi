// Threat model: protects against network and database readers, not compromised runtimes or key stores.
import {
  CipherSuite,
  HkdfSha256,
} from "@hpke/core";
import { Chacha20Poly1305 } from "@hpke/chacha20poly1305";
import { DhkemX25519HkdfSha256 } from "@hpke/dhkem-x25519";

export const ENVELOPE_VERSION = 1 as const;
export const HPKE_X25519_CHACHA20 = "HPKE-X25519-HKDF-SHA256-CHACHA20POLY1305";
export const AES_256_GCM_ENVELOPE = "AES-256-GCM-ENVELOPE";
export const ED25519 = "ED25519";

export interface Envelope {
  v: 1;
  alg: string;
  kid: string;
  nonce: string;
  ct: string;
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

function protectedHeader(alg: string, kid: string): Uint8Array {
  return encoder.encode(JSON.stringify({ alg, kid, v: ENVELOPE_VERSION }));
}

function envelopeAad(
  alg: string,
  kid: string,
  purpose: string,
  externalAad: Uint8Array,
): Uint8Array {
  return concat(
    encoder.encode(`KIBICHI-CRYPTO-V1\0${purpose}\0`),
    protectedHeader(alg, kid),
    new Uint8Array([0]),
    externalAad,
  );
}

function hpkeInfo(kid: string): Uint8Array {
  return concat(encoder.encode("KIBICHI-HPKE-V1\0"), encoder.encode(kid));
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

export const algorithmRegistry = new Map<string, AlgorithmHandler>([
  [
    HPKE_X25519_CHACHA20,
    {
      seal: hpkeSeal,
      open: hpkeOpen,
    },
  ],
  [
    AES_256_GCM_ENVELOPE,
    {
      seal: aesSeal,
      open: aesOpen,
    },
  ],
  [
    ED25519,
    {
      sign: ed25519Sign,
      verify: ed25519Verify,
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
  const handler = algorithmRegistry.get(alg);
  if (!handler?.seal) {
    throw new Error(`Algorithm ${alg} cannot encrypt.`);
  }
  const { nonce, ciphertext } = await handler.seal(kid, key, plaintext, aad);
  return {
    v: ENVELOPE_VERSION,
    alg,
    kid,
    nonce: base64UrlEncode(nonce),
    ct: base64UrlEncode(ciphertext),
  };
}

function parseEnvelope(value: unknown): {
  envelope: Envelope;
  nonce: Uint8Array;
  ciphertext: Uint8Array;
} {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error("Envelope must be an object.");
  }
  const envelope = value as Record<string, unknown>;
  const keys = Object.keys(envelope).sort();
  if (
    keys.length !== envelopeFields.length ||
    keys.some((key, index) => key !== envelopeFields[index])
  ) {
    throw new Error("Envelope must contain exactly v, alg, kid, nonce and ct.");
  }
  if (envelope.v !== ENVELOPE_VERSION) {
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
  validateKid(envelope.kid);
  return {
    envelope: {
      v: ENVELOPE_VERSION,
      alg: envelope.alg,
      kid: envelope.kid,
      nonce: envelope.nonce,
      ct: envelope.ct,
    },
    nonce: base64UrlDecode(envelope.nonce),
    ciphertext: base64UrlDecode(envelope.ct),
  };
}

export async function openEnvelope(
  value: unknown,
  keys: Readonly<Record<string, Uint8Array>>,
  aad = new Uint8Array(),
): Promise<Uint8Array> {
  const { envelope, nonce, ciphertext } = parseEnvelope(value);
  const handler = algorithmRegistry.get(envelope.alg);
  if (!handler?.open) {
    throw new Error(`Algorithm ${envelope.alg} cannot decrypt.`);
  }
  const key = keys[envelope.kid];
  if (!key) {
    throw new Error(`No decryption key is registered for kid ${envelope.kid}.`);
  }
  return handler.open(envelope.kid, key, nonce, ciphertext, aad);
}

export async function sign(
  kid: string,
  privateKey: Uint8Array,
  message: Uint8Array,
): Promise<Envelope> {
  validateKid(kid);
  const handler = algorithmRegistry.get(ED25519);
  if (!handler?.sign) {
    throw new Error("ED25519 signing is unavailable.");
  }
  const { nonce, signature } = await handler.sign(kid, privateKey, message);
  return {
    v: ENVELOPE_VERSION,
    alg: ED25519,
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
    const { envelope, nonce, ciphertext } = parseEnvelope(value);
    if (envelope.alg !== ED25519 || nonce.length !== 0) {
      return false;
    }
    const handler = algorithmRegistry.get(ED25519);
    const key = publicKeys[envelope.kid];
    return Boolean(handler?.verify && key && (await handler.verify(
      envelope.kid,
      key,
      message,
      ciphertext,
    )));
  } catch {
    return false;
  }
}

export { hpkeKeyPair as generateHpkeKeyPair };
export { base64UrlDecode as decodeBase64Url, base64UrlEncode as encodeBase64Url };
