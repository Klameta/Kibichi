export type Locale = "en" | "bg";

export interface Coordinates {
  latitude: number;
  longitude: number;
  accuracy: number | null;
}

export function buildLocationEvidence(
  detected: Coordinates | null,
  reported: Coordinates | null,
): { detected_position: Coordinates | null; reported_position: Coordinates | null } {
  return {
    detected_position: detected,
    reported_position: reported,
  };
}

export type ReportStatus = "received" | "processing" | "review" | "resolved";

export function parseCoordinateInput(value: string): Coordinates | null {
  const parts = value.split(",").map((part) => Number(part.trim()));
  if (
    parts.length !== 2 ||
    !parts.every(Number.isFinite) ||
    parts[0] < -90 ||
    parts[0] > 90 ||
    parts[1] < -180 ||
    parts[1] > 180
  ) {
    return null;
  }
  return { latitude: parts[0], longitude: parts[1], accuracy: null };
}

export function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map(canonicalJson).join(",")}]`;
  }
  if (value !== null && typeof value === "object") {
    const object = value as Record<string, unknown>;
    return `{${Object.keys(object)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(object[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value);
}

export function statusMessage(status: ReportStatus, locale: Locale): string {
  const copy = {
    en: {
      received: "Report received",
      processing: "Your report is being reviewed",
      review: "A responder may contact you for more details",
      resolved: "This report has been updated",
    },
    bg: {
      received: "Сигналът е получен",
      processing: "Сигналът ви се преглежда",
      review: "Възможно е служител да се свърже с вас за подробности",
      resolved: "Има актуализация по сигнала",
    },
  } satisfies Record<Locale, Record<ReportStatus, string>>;
  return copy[locale][status];
}

export function makeNonce(randomBytes: (length: number) => Uint8Array): string {
  return Array.from(randomBytes(24), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
