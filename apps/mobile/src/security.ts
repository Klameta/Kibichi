import { NativeModules, Platform } from "react-native";
import {
  HPKE_X25519_CHACHA20,
  decodeBase64Url,
  generateHpkeKeyPair,
  seal,
  sign,
} from "@kibichi/crypto-ts";
import { canonicalJson, makeNonce } from "./workflow";
import { isPublicApiConfigured, mobileApiUrl } from "./publicConfig";

export interface DeviceSignals {
  gps_accuracy_m: number | null;
  mock_location: boolean | null;
  android_cell_info: unknown | null;
  integrity_token: string | null;
  integrity_provider: "play_integrity" | "app_attest" | null;
}

interface NativeDeviceSecurity {
  ensureHardwareEd25519Key(): Promise<{ device_id: string; kid: string; public_key: string }>;
  signEd25519(kid: string, message: string): Promise<string>;
  collectAttestation(): Promise<{
    token: string;
    provider: "play_integrity" | "app_attest";
  } | null>;
  getAndroidCellInfo(): Promise<unknown | null>;
}

const nativeSecurity = NativeModules.KibichiDeviceSecurity as
  | NativeDeviceSecurity
  | undefined;

const encoder = new TextEncoder();

export function collectDeviceSignals(location: {
  accuracy: number | null;
  mocked: boolean | null;
}): Promise<DeviceSignals> {
  if (Platform.OS === "web" || !nativeSecurity) {
    return Promise.resolve({
      gps_accuracy_m: location.accuracy,
      mock_location: location.mocked,
      android_cell_info: null,
      integrity_token: null,
      integrity_provider: null,
    });
  }
  return Promise.all([
    Platform.OS === "android"
      ? nativeSecurity.getAndroidCellInfo()
      : Promise.resolve(null),
    nativeSecurity.collectAttestation(),
  ]).then(([cellInfo, attestation]) => ({
    gps_accuracy_m: location.accuracy,
    mock_location: location.mocked,
    android_cell_info: cellInfo,
    integrity_token: attestation?.token ?? null,
    integrity_provider: attestation?.provider ?? null,
  }));
}

export async function createLocalDemoArtifact(
  report: Record<string, unknown>,
): Promise<{ encrypted: object; signature: object }> {
  const recipient = await generateHpkeKeyPair();
  const recipientKeyId = `demo-${makeNonce((length) => crypto.getRandomValues(new Uint8Array(length)))}`;
  const encrypted = await seal(
    HPKE_X25519_CHACHA20,
    recipientKeyId,
    recipient.publicKey,
    encoder.encode(canonicalJson(report)),
  );
  const signer = await crypto.subtle.generateKey(
    { name: "Ed25519" },
    true,
    ["sign", "verify"],
  );
  const pkcs8 = new Uint8Array(
    await crypto.subtle.exportKey("pkcs8", signer.privateKey),
  );
  const signature = await sign(
    "demo-device",
    pkcs8.slice(-32),
    encoder.encode(canonicalJson(encrypted)),
  );
  return { encrypted, signature };
}

export async function submitEncryptedReport(
  report: Record<string, unknown>,
): Promise<{
  signal_id: string;
  status: string;
  demo_artifact?: { encrypted: object; signature: object };
}> {
  if (!isPublicApiConfigured()) {
    const demoArtifact = await createLocalDemoArtifact(report);
    return {
      signal_id: `demo-${Date.now()}`,
      status: "received",
      demo_artifact: demoArtifact,
    };
  }
  const apiUrl = mobileApiUrl("/api/v1/reports");
  if (!apiUrl) throw new Error("PUBLIC_BASE_URL is invalid or unavailable.");
  if (report.photo_uri || report.voice_note_uri) {
    throw new Error(
      "Live media upload is not configured. Remove the attachment or use the offline demo.",
    );
  }
  if (Platform.OS === "web") {
    throw new Error("Live reporting requires the native hardware security module.");
  }
  if (!nativeSecurity) {
    throw new Error("The hardware-backed device security module is not installed.");
  }

  const publicKeySetting = process.env.EXPO_PUBLIC_PROCESSING_PUBLIC_KEY;
  const processingKeyId = process.env.EXPO_PUBLIC_PROCESSING_KEY_ID;
  if (!publicKeySetting || !processingKeyId) {
    throw new Error("The processing-zone encryption key is not configured.");
  }
  const identity = await nativeSecurity.ensureHardwareEd25519Key();
  const envelope = await seal(
    HPKE_X25519_CHACHA20,
    processingKeyId,
    decodeBase64Url(publicKeySetting),
    encoder.encode(canonicalJson(report)),
  );
  const submission = {
    device_id: identity.device_id,
    nonce: makeNonce((length) => crypto.getRandomValues(new Uint8Array(length))),
    timestamp: Math.floor(Date.now() / 1000),
    report: { encrypted_content: envelope },
  };
  const signed = await nativeSecurity.signEd25519(
    identity.kid,
    canonicalJson(submission),
  );
  const response = await fetch(apiUrl, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": makeNonce((length) => crypto.getRandomValues(new Uint8Array(length))),
      "X-Device-Signature": signed,
    },
    body: JSON.stringify(submission),
  });
  if (!response.ok) {
    throw new Error(`Report could not be sent (HTTP ${response.status}).`);
  }
  return (await response.json()) as { signal_id: string; status: string };
}
