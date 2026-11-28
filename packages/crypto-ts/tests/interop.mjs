// Threat model: test-only bridge for cross-language vectors; accepts only local test input.
import { seal, openEnvelope, sign, verify, generateHpkeKeyPair } from "../dist/index.js";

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
} else {
  throw new Error(`Unknown operation: ${request.operation}`);
}

process.stdout.write(JSON.stringify(result));
