import Constants from "expo-constants";
import { Platform } from "react-native";

const configuredBaseUrl = Constants.expoConfig?.extra?.publicBaseUrl;

function normalizedConfiguredBaseUrl(): string | null {
  if (typeof configuredBaseUrl === "string" && configuredBaseUrl.trim()) {
    try {
      const url = new URL(configuredBaseUrl);
      if (url.protocol === "https:" || url.protocol === "http:") {
        return url.origin;
      }
    } catch {
      return null;
    }
    return null;
  }
  return null;
}

export function isPublicApiConfigured(): boolean {
  return normalizedConfiguredBaseUrl() !== null;
}

export function getPublicBaseUrl(): string | null {
  const configured = normalizedConfiguredBaseUrl();
  if (configured) return configured;
  if (Platform.OS === "web" && typeof window !== "undefined") {
    return window.location.origin;
  }
  return null;
}

export function mobileApiUrl(path: string): string | null {
  const baseUrl = getPublicBaseUrl();
  return baseUrl ? new URL(path.replace(/^\/+/, ""), `${baseUrl}/`).toString() : null;
}

export function mobileWebSocketUrl(path = "v1/stream"): string | null {
  const baseUrl = getPublicBaseUrl();
  if (!baseUrl) return null;
  const url = new URL(`/ws/${path.replace(/^\/+/, "")}`, baseUrl);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}
