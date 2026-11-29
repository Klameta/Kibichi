import { performance } from "node:perf_hooks";
import {
  ED25519_SIGNER,
  HYBRID_ED25519_ML_DSA_65,
  HYBRID_X25519_ML_KEM_768,
  KEM_REGISTRY,
  SIGNER_REGISTRY,
  enableHybridAlgorithms,
} from "../dist/registry.js";

const iterations = Number(process.env.CRYPTO_BENCH_ITERATIONS ?? "25");
if (!Number.isInteger(iterations) || iterations < 1) {
  throw new Error("CRYPTO_BENCH_ITERATIONS must be a positive integer.");
}

await enableHybridAlgorithms();

async function benchmark(name, operation) {
  const durations = [];
  let output;
  for (let index = 0; index < iterations; index += 1) {
    const started = performance.now();
    output = await operation();
    durations.push(performance.now() - started);
  }
  durations.sort((first, second) => first - second);
  return {
    name,
    iterations,
    median_ms: Number(durations[Math.floor(durations.length / 2)].toFixed(3)),
    output_bytes: output?.byteLength ?? null,
  };
}

const classicKem = KEM_REGISTRY.get("DHKEM-X25519-HKDF-SHA256");
const hybridKem = KEM_REGISTRY.get(HYBRID_X25519_ML_KEM_768);
const classicKeys = await classicKem.generateKeypair();
const hybridKeys = await hybridKem.generateKeypair();
const classicSigner = SIGNER_REGISTRY.get(ED25519_SIGNER);
const hybridSigner = SIGNER_REGISTRY.get(HYBRID_ED25519_ML_DSA_65);
const classicSigningKeys = await classicSigner.generateKeypair();
const hybridSigningKeys = await hybridSigner.generateKeypair();
const message = new TextEncoder().encode("Kibichi crypto agility benchmark payload");

const results = [
  await benchmark("x25519-encapsulation", async () =>
    (await classicKem.encapsulate(classicKeys.publicKey)).encapsulation,
  ),
  await benchmark("x25519+ml-kem-768-encapsulation", async () =>
    (await hybridKem.encapsulate(hybridKeys.publicKey)).encapsulation,
  ),
  await benchmark("ed25519-sign", async () =>
    classicSigner.sign(classicSigningKeys.privateKey, message),
  ),
  await benchmark("ed25519+ml-dsa-65-sign", async () =>
    hybridSigner.sign(hybridSigningKeys.privateKey, message),
  ),
];

console.log(
  JSON.stringify(
    {
      runtime: process.version,
      iterations,
      sizes_bytes: {
        x25519_public_key: classicKeys.publicKey.byteLength,
        hybrid_kem_public_key: hybridKeys.publicKey.byteLength,
        x25519_encapsulation: 32,
        hybrid_kem_encapsulation: results[1].output_bytes,
        ed25519_signature: results[2].output_bytes,
        hybrid_signature: results[3].output_bytes,
      },
      results,
    },
    null,
    2,
  ),
);
