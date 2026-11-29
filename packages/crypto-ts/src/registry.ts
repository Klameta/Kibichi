import { CipherSuite, HkdfSha256 } from "@hpke/core";
import { DhkemX25519HkdfSha256 } from "@hpke/dhkem-x25519";
import { Chacha20Poly1305 } from "@hpke/chacha20poly1305";

export const HPKE_X25519_KEM = "DHKEM-X25519-HKDF-SHA256";
export const AES_256_GCM = "AES-256-GCM";
export const CHACHA20_POLY1305 = "CHACHA20-POLY1305";
export const ED25519_SIGNER = "ED25519";
export const SHA_256 = "SHA-256";
export const ML_KEM_768 = "ML-KEM-768";
export const ML_DSA_65 = "ML-DSA-65";
export const HYBRID_X25519_ML_KEM_768 = "X25519-ML-KEM-768-HKDF-SHA256";
export const HYBRID_ED25519_ML_DSA_65 = "ED25519-ML-DSA-65";

export interface Kem {
  generateKeypair(): Promise<{ privateKey: Uint8Array; publicKey: Uint8Array }>;
  encapsulate(publicKey: Uint8Array): Promise<{ encapsulation: Uint8Array; sharedSecret: Uint8Array }>;
  decapsulate(privateKey: Uint8Array, encapsulation: Uint8Array): Promise<Uint8Array>;
}

export interface Signer {
  generateKeypair(): Promise<{ privateKey: Uint8Array; publicKey: Uint8Array }>;
  sign(privateKey: Uint8Array, message: Uint8Array): Promise<Uint8Array>;
  verify(publicKey: Uint8Array, message: Uint8Array, signature: Uint8Array): Promise<boolean>;
}

export interface Aead {
  encrypt(
    key: Uint8Array,
    plaintext: Uint8Array,
    aad?: Uint8Array,
  ): Promise<{ nonce: Uint8Array; ciphertext: Uint8Array }>;
  decrypt(
    key: Uint8Array,
    nonce: Uint8Array,
    ciphertext: Uint8Array,
    aad?: Uint8Array,
  ): Promise<Uint8Array>;
}

export interface Hash {
  digest(message: Uint8Array): Promise<Uint8Array>;
}

const kemSuite = (): CipherSuite =>
  new CipherSuite({
    kem: new DhkemX25519HkdfSha256(),
    kdf: new HkdfSha256(),
    aead: new Chacha20Poly1305(),
  });

function arrayBuffer(value: Uint8Array): ArrayBuffer {
  const copy = new Uint8Array(value.length);
  copy.set(value);
  return copy.buffer;
}

class X25519HpkeKem implements Kem {
  async generateKeypair(): Promise<{ privateKey: Uint8Array; publicKey: Uint8Array }> {
    const kem = kemSuite().kem;
    const pair = await kem.generateKeyPair();
    return {
      privateKey: new Uint8Array(await kem.serializePrivateKey(pair.privateKey)),
      publicKey: new Uint8Array(await kem.serializePublicKey(pair.publicKey)),
    };
  }

  async encapsulate(
    publicKey: Uint8Array,
  ): Promise<{ encapsulation: Uint8Array; sharedSecret: Uint8Array }> {
    const kem = kemSuite().kem;
    const result = await kem.encap({
      recipientPublicKey: await kem.deserializePublicKey(publicKey),
    });
    return {
      encapsulation: new Uint8Array(result.enc),
      sharedSecret: new Uint8Array(result.sharedSecret),
    };
  }

  async decapsulate(privateKey: Uint8Array, encapsulation: Uint8Array): Promise<Uint8Array> {
    const kem = kemSuite().kem;
    const recipientKey = await kem.deserializePrivateKey(privateKey);
    return new Uint8Array(await kem.decap({ recipientKey, enc: encapsulation }));
  }
}

class WebCryptoAes256Gcm implements Aead {
  async encrypt(
    keyBytes: Uint8Array,
    plaintext: Uint8Array,
    aad = new Uint8Array(),
  ): Promise<{ nonce: Uint8Array; ciphertext: Uint8Array }> {
    const nonce = globalThis.crypto.getRandomValues(new Uint8Array(12));
    const key = await crypto.subtle.importKey("raw", arrayBuffer(keyBytes), "AES-GCM", false, ["encrypt"]);
    return {
      nonce,
      ciphertext: new Uint8Array(
        await crypto.subtle.encrypt(
          { name: "AES-GCM", iv: arrayBuffer(nonce), additionalData: arrayBuffer(aad) },
          key,
          arrayBuffer(plaintext),
        ),
      ),
    };
  }

  async decrypt(
    keyBytes: Uint8Array,
    nonce: Uint8Array,
    ciphertext: Uint8Array,
    aad = new Uint8Array(),
  ): Promise<Uint8Array> {
    const key = await crypto.subtle.importKey("raw", arrayBuffer(keyBytes), "AES-GCM", false, ["decrypt"]);
    return new Uint8Array(
      await crypto.subtle.decrypt(
        { name: "AES-GCM", iv: arrayBuffer(nonce), additionalData: arrayBuffer(aad) },
        key,
        arrayBuffer(ciphertext),
      ),
    );
  }
}

class WebCryptoChaCha20Poly1305 implements Aead {
  private readonly aead = new Chacha20Poly1305();

  async encrypt(
    keyBytes: Uint8Array,
    plaintext: Uint8Array,
    aad = new Uint8Array(),
  ): Promise<{ nonce: Uint8Array; ciphertext: Uint8Array }> {
    const nonce = crypto.getRandomValues(new Uint8Array(12));
    const context = this.aead.createEncryptionContext(keyBytes);
    return {
      nonce,
      ciphertext: new Uint8Array(
        await context.seal(arrayBuffer(nonce), arrayBuffer(plaintext), arrayBuffer(aad)),
      ),
    };
  }

  async decrypt(
    keyBytes: Uint8Array,
    nonce: Uint8Array,
    ciphertext: Uint8Array,
    aad = new Uint8Array(),
  ): Promise<Uint8Array> {
    const context = this.aead.createEncryptionContext(keyBytes);
    return new Uint8Array(
      await context.open(arrayBuffer(nonce), arrayBuffer(ciphertext), arrayBuffer(aad)),
    );
  }
}

class WebCryptoEd25519 implements Signer {
  private readonly prefix = new Uint8Array([
    0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70,
    0x04, 0x22, 0x04, 0x20,
  ]);

  async generateKeypair(): Promise<{ privateKey: Uint8Array; publicKey: Uint8Array }> {
    const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
    return {
      privateKey: new Uint8Array(await crypto.subtle.exportKey("pkcs8", pair.privateKey)).slice(-32),
      publicKey: new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey)),
    };
  }

  async sign(privateKey: Uint8Array, message: Uint8Array): Promise<Uint8Array> {
    const key = await crypto.subtle.importKey(
      "pkcs8",
      arrayBuffer(concat(this.prefix, privateKey)),
      { name: "Ed25519" },
      false,
      ["sign"],
    );
    return new Uint8Array(await crypto.subtle.sign("Ed25519", key, arrayBuffer(message)));
  }

  async verify(publicKey: Uint8Array, message: Uint8Array, signature: Uint8Array): Promise<boolean> {
    try {
      const key = await crypto.subtle.importKey("raw", arrayBuffer(publicKey), { name: "Ed25519" }, false, [
        "verify",
      ]);
      return await crypto.subtle.verify(
        "Ed25519",
        key,
        arrayBuffer(signature),
        arrayBuffer(message),
      );
    } catch {
      return false;
    }
  }
}

class WebCryptoSha256 implements Hash {
  async digest(message: Uint8Array): Promise<Uint8Array> {
    return new Uint8Array(await crypto.subtle.digest("SHA-256", arrayBuffer(message)));
  }
}

export const KEM_REGISTRY = new Map<string, Kem>([[HPKE_X25519_KEM, new X25519HpkeKem()]]);
export const SIGNER_REGISTRY = new Map<string, Signer>([[ED25519_SIGNER, new WebCryptoEd25519()]]);
export const AEAD_REGISTRY = new Map<string, Aead>([
  [AES_256_GCM, new WebCryptoAes256Gcm()],
  [CHACHA20_POLY1305, new WebCryptoChaCha20Poly1305()],
]);
export const HASH_REGISTRY = new Map<string, Hash>([[SHA_256, new WebCryptoSha256()]]);

export function registerKem(alg: string, implementation: Kem, replace = false): void {
  register(KEM_REGISTRY, alg, implementation, replace);
}

export function registerSigner(alg: string, implementation: Signer, replace = false): void {
  register(SIGNER_REGISTRY, alg, implementation, replace);
}

export function registerAead(alg: string, implementation: Aead, replace = false): void {
  register(AEAD_REGISTRY, alg, implementation, replace);
}

export function registerHash(alg: string, implementation: Hash, replace = false): void {
  register(HASH_REGISTRY, alg, implementation, replace);
}

function register<T>(registry: Map<string, T>, alg: string, implementation: T, replace: boolean) {
  if (!alg || alg.length > 112) {
    throw new Error("Algorithm identifiers must contain 1-112 characters.");
  }
  if (registry.has(alg) && !replace) {
    throw new Error(`Algorithm ${alg} is already registered.`);
  }
  registry.set(alg, implementation);
}

function packParts(...parts: Uint8Array[]): Uint8Array {
  const framed: Uint8Array[] = [];
  for (const part of parts) {
    const length = new Uint8Array(4);
    new DataView(length.buffer).setUint32(0, part.length);
    framed.push(length, part);
  }
  return concat(...framed);
}

function unpackParts(value: Uint8Array, count: number): Uint8Array[] {
  const parts: Uint8Array[] = [];
  const view = new DataView(value.buffer, value.byteOffset, value.byteLength);
  let offset = 0;
  for (let index = 0; index < count; index += 1) {
    if (value.length < offset + 4) {
      throw new Error("Malformed hybrid encoding.");
    }
    const length = view.getUint32(offset);
    offset += 4;
    if (value.length < offset + length) {
      throw new Error("Malformed hybrid encoding.");
    }
    parts.push(value.slice(offset, offset + length));
    offset += length;
  }
  if (offset !== value.length) {
    throw new Error("Malformed hybrid encoding.");
  }
  return parts;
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

async function combineHybridSecrets(alg: string, classical: Uint8Array, postQuantum: Uint8Array) {
  const key = await crypto.subtle.importKey(
    "raw",
    arrayBuffer(packParts(classical, postQuantum)),
    "HKDF",
    false,
    [
    "deriveBits",
    ],
  );
  return new Uint8Array(
    await crypto.subtle.deriveBits(
      {
        name: "HKDF",
        hash: "SHA-256",
        salt: arrayBuffer(new Uint8Array()),
        info: arrayBuffer(
          concat(
            new TextEncoder().encode("KIBICHI-HYBRID-KEM-V1\0"),
            new TextEncoder().encode(alg),
          ),
        ),
      },
      key,
      256,
    ),
  );
}

export async function enableHybridAlgorithms(): Promise<void> {
  const [{ ml_kem768 }, { ml_dsa65 }] = await Promise.all([
    import("@noble/post-quantum/ml-kem.js"),
    import("@noble/post-quantum/ml-dsa.js"),
  ]);
  const classicalKem = KEM_REGISTRY.get(HPKE_X25519_KEM);
  const classicalSigner = SIGNER_REGISTRY.get(ED25519_SIGNER);
  if (!classicalKem || !classicalSigner) {
    throw new Error("Default classical algorithms are unavailable.");
  }
  const kem: Kem = {
    async generateKeypair() {
      const classical = await classicalKem.generateKeypair();
      const pq = ml_kem768.keygen();
      return {
        privateKey: packParts(classical.privateKey, pq.secretKey),
        publicKey: packParts(classical.publicKey, pq.publicKey),
      };
    },
    async encapsulate(publicKey) {
      const [classicalPublic, pqPublic] = unpackParts(publicKey, 2);
      const [classical, pq] = await Promise.all([
        classicalKem.encapsulate(classicalPublic),
        Promise.resolve(ml_kem768.encapsulate(pqPublic)),
      ]);
      return {
        encapsulation: packParts(classical.encapsulation, pq.cipherText),
        sharedSecret: await combineHybridSecrets(
          HYBRID_X25519_ML_KEM_768,
          classical.sharedSecret,
          pq.sharedSecret,
        ),
      };
    },
    async decapsulate(privateKey, encapsulation) {
      const [classicalPrivate, pqPrivate] = unpackParts(privateKey, 2);
      const [classicalEnc, pqEnc] = unpackParts(encapsulation, 2);
      const [classical, pq] = await Promise.all([
        classicalKem.decapsulate(classicalPrivate, classicalEnc),
        Promise.resolve(ml_kem768.decapsulate(pqEnc, pqPrivate)),
      ]);
      return combineHybridSecrets(HYBRID_X25519_ML_KEM_768, classical, pq);
    },
  };
  const signer: Signer = {
    async generateKeypair() {
      const classical = await classicalSigner.generateKeypair();
      const pq = ml_dsa65.keygen();
      return {
        privateKey: packParts(classical.privateKey, pq.secretKey),
        publicKey: packParts(classical.publicKey, pq.publicKey),
      };
    },
    async sign(privateKey, message) {
      const [classicalPrivate, pqPrivate] = unpackParts(privateKey, 2);
      const transcript = concat(new TextEncoder().encode("KIBICHI-HYBRID-SIGNATURE-V1\0"), message);
      const [classical, pq] = await Promise.all([
        classicalSigner.sign(classicalPrivate, transcript),
        Promise.resolve(ml_dsa65.sign(transcript, pqPrivate)),
      ]);
      return packParts(classical, pq);
    },
    async verify(publicKey, message, signature) {
      try {
        const [classicalPublic, pqPublic] = unpackParts(publicKey, 2);
        const [classicalSignature, pqSignature] = unpackParts(signature, 2);
        const transcript = concat(
          new TextEncoder().encode("KIBICHI-HYBRID-SIGNATURE-V1\0"),
          message,
        );
        const [classicalValid, pqValid] = await Promise.all([
          classicalSigner.verify(classicalPublic, transcript, classicalSignature),
          Promise.resolve(ml_dsa65.verify(pqSignature, transcript, pqPublic)),
        ]);
        return classicalValid && pqValid;
      } catch {
        return false;
      }
    },
  };
  registerKem(HYBRID_X25519_ML_KEM_768, kem, KEM_REGISTRY.has(HYBRID_X25519_ML_KEM_768));
  registerSigner(HYBRID_ED25519_ML_DSA_65, signer, SIGNER_REGISTRY.has(HYBRID_ED25519_ML_DSA_65));
}
