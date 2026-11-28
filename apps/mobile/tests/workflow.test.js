const {
  buildLocationEvidence,
  canonicalJson,
  makeNonce,
  parseCoordinateInput,
  statusMessage,
} = require("../src/workflow.ts");
const { t } = require("../src/i18n.ts");

describe("mobile report workflow", () => {
  test("accepts valid map pins and rejects malformed or out-of-range coordinates", () => {
    expect(parseCoordinateInput("42.6977, 23.3219")).toEqual({
      latitude: 42.6977,
      longitude: 23.3219,
      accuracy: null,
    });
    expect(parseCoordinateInput("91, 23")).toBeNull();
    expect(parseCoordinateInput("42, 181")).toBeNull();
    expect(parseCoordinateInput("42")).toBeNull();
  });

  test("canonical JSON sorts object keys recursively without changing array order", () => {
    expect(canonicalJson({ z: 1, a: { y: 2, x: 3 }, items: [2, 1] })).toBe(
      '{"a":{"x":3,"y":2},"items":[2,1],"z":1}',
    );
  });

  test("keeps the detected and user-confirmed positions as separate evidence", () => {
    const detected = { latitude: 42.7, longitude: 23.3, accuracy: 18 };
    const reported = { latitude: 42.71, longitude: 23.31, accuracy: null };
    expect(buildLocationEvidence(detected, reported)).toEqual({
      detected_position: detected,
      reported_position: reported,
    });
  });

  test("nonce helper returns a fixed-width URL-safe hexadecimal nonce", () => {
    expect(makeNonce((length) => new Uint8Array(length).fill(15))).toBe("0f".repeat(24));
  });

  test("status copy is available in English and Bulgarian without rejection language", () => {
    for (const locale of ["en", "bg"]) {
      for (const status of ["received", "processing", "review", "resolved"]) {
        expect(statusMessage(status, locale)).not.toMatch(/reject/i);
      }
      expect(t(locale, "reportEmergency")).toBeTruthy();
      expect(t(locale, "continueAnonymously")).toBeTruthy();
      expect(t(locale, "textOnly")).toBeTruthy();
    }
  });
});
