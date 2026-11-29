// Threat model: test-only bridge for cross-language vectors; accepts only local test input.
import {
  seal,
  openEnvelope,
  sign,
  verify,
  generateHpkeKeyPair,
  enableHybridAlgorithms,
  KEM_REGISTRY,
  HYBRID_X25519_ML_KEM_768,
  HYBRID_ED25519_ML_DSA_65,
} from "../dist/index.js";

function bytes(hex) {
  if (hex.length % 2 !== 0 || !/^[0-9a-f]*$/i.test(hex)) {
    throw new Error("Expected even-length hexadecimal input.");
  }
  return Uint8Array.from(hex.match(/.{2}/g) ?? [], (byte) => Number.parseInt(byte, 16));
}

function hex(value) {
  return Array.from(value, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

let input = "";
for await (const chunk of process.stdin) {
  input += chunk;
}
const request = JSON.parse(input);
let result;

if (request.operation === "keygen") {
  result = await generateHpkeKeyPair();
  result = { privateKey: hex(result.privateKey), publicKey: hex(result.publicKey) };
} else if (request.operation === "seal") {
  result = await seal(
    request.alg,
    request.kid,
    bytes(request.key),
    bytes(request.plaintext),
    bytes(request.aad ?? ""),
  );
} else if (request.operation === "open") {
  const plaintext = await openEnvelope(
    request.envelope,
    { [request.envelope.kid]: bytes(request.key) },
    bytes(request.aad ?? ""),
  );
  result = { plaintext: hex(plaintext) };
} else if (request.operation === "sign") {
  result = await sign(request.kid, bytes(request.key), bytes(request.message));
} else if (request.operation === "verify") {
  result = {
    valid: await verify(
      request.envelope,
      { [request.envelope.kid]: bytes(request.key) },
      bytes(request.message),
    ),
  };
} else if (request.operation === "hybrid_encapsulate") {
  await enableHybridAlgorithms();
  const encapsulated = await KEM_REGISTRY.get(HYBRID_X25519_ML_KEM_768).encapsulate(
    bytes(request.key),
  );
  result = {
    encapsulation: hex(encapsulated.encapsulation),
    sharedSecret: hex(encapsulated.sharedSecret),
  };
} else if (request.operation === "hybrid_decapsulate") {
  await enableHybridAlgorithms();
  const secret = await KEM_REGISTRY.get(HYBRID_X25519_ML_KEM_768).decapsulate(
    bytes(request.key),
    bytes(request.encapsulation),
  );
  result = { sharedSecret: hex(secret) };
} else if (request.operation === "hybrid_sign") {
  await enableHybridAlgorithms();
  const envelope = await sign(
    request.kid,
    bytes(request.key),
    bytes(request.message),
    HYBRID_ED25519_ML_DSA_65,
  );
  result = envelope;
} else if (request.operation === "hybrid_verify") {
  await enableHybridAlgorithms();
  result = {
    valid: await verify(
      request.envelope,
      { [request.envelope.kid]: bytes(request.key) },
      bytes(request.message),
    ),
  };
} else {
  throw new Error(`Unknown operation: ${request.operation}`);
}

process.stdout.write(JSON.stringify(result));
