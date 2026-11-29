import { createHmac } from "node:crypto";
import { expect, test } from "@playwright/test";

function base64Url(value: string | Buffer): string {
  return Buffer.from(value).toString("base64url");
}

function e2eAccessToken(secret: string): string {
  const issuedAt = Math.floor(Date.now() / 1000);
  const header = base64Url(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const claims = base64Url(
    JSON.stringify({
      sub: "single-port-e2e",
      role: "admin",
      iat: issuedAt,
      exp: issuedAt + 300,
    }),
  );
  const signingInput = `${header}.${claims}`;
  const signature = createHmac("sha256", secret).update(signingInput).digest("base64url");
  return `${signingInput}.${signature}`;
}

test("console and mobile web assets use their same-origin paths", async ({ page }) => {
  const consoleResponse = await page.goto("/");
  expect(consoleResponse?.status()).toBe(200);
  await expect(page.locator("body")).not.toBeEmpty();

  const mobileResponse = await page.request.get("/m/");
  expect(mobileResponse.status()).toBe(200);
  expect(mobileResponse.headers()["content-type"]).toContain("text/html");
  expect(await mobileResponse.text()).not.toBe("");
});

test("API health and OpenAPI are served below /api", async ({ request }) => {
  const health = await request.get("/api/healthz");
  expect(health.status()).toBe(200);
  expect(await health.json()).toEqual({ status: "ok" });

  const openapi = await request.get("/api/openapi.json");
  expect(openapi.status()).toBe(200);
  const schema = await openapi.json();
  expect(schema.servers).toContainEqual({ url: "/api" });
});

test("edge security headers allow WebSockets only for the configured host", async ({ request }) => {
  const response = await request.get("/");
  const headers = response.headers();
  const origin = new URL(process.env.E2E_BASE_URL ?? "http://localhost:8080");
  const policy = headers["content-security-policy"] ?? "";
  const wsScheme = origin.protocol === "https:" ? "wss:" : "ws:";
  expect(headers["x-content-type-options"]).toBe("nosniff");
  expect(policy).toContain(`connect-src 'self' ${wsScheme}//${origin.host}`);
  expect(policy).not.toContain("ws: wss:");
  expect(headers["strict-transport-security"]).toBeUndefined();
});

test("media requests are proxied to the API, never directly to MinIO", async ({ request }) => {
  const response = await request.get("/media/missing-e2e-object");
  expect(response.status()).toBe(404);
  expect(response.headers()["content-type"]).toContain("application/json");
});

test("WebSocket upgrade and client/server messages work below /ws", async ({ page }) => {
  await page.goto("/");
  const result = await page.evaluate(() => new Promise<{
    opened: boolean;
    message?: { type?: string; code?: string };
    closeCode?: number;
  }>((resolve) => {
    const socket = new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/ws/v1/stream`);
    let opened = false;
    const timeout = window.setTimeout(() => {
      socket.close();
      resolve({ opened, closeCode: -1 });
    }, 8_000);
    socket.onopen = () => {
      opened = true;
      socket.send(JSON.stringify({ type: "auth", token: "invalid-e2e-token" }));
    };
    socket.onmessage = (event) => {
      window.clearTimeout(timeout);
      resolve({ opened, message: JSON.parse(String(event.data)) });
      socket.close();
    };
    socket.onclose = (event) => {
      if (!opened) {
        window.clearTimeout(timeout);
        resolve({ opened, closeCode: event.code });
      }
    };
    socket.onerror = () => {
      window.clearTimeout(timeout);
      resolve({ opened, closeCode: -1 });
    };
  }));
  expect(result.opened).toBe(true);
  expect(result.message).toMatchObject({ type: "error", code: "unauthorized" });
});

test("authenticated WebSocket stays live through the heartbeat", async ({ page }) => {
  const secret = process.env.E2E_CONSOLE_TOKEN_SECRET;
  if (!secret) {
    test.skip(true, "The single-port stack script supplies a test-only signing secret.");
    return;
  }
  await page.goto("/");
  const token = e2eAccessToken(secret);
  const result = await page.evaluate((accessToken) => new Promise<{
    authenticated: boolean;
    heartbeat: boolean;
    failure?: string;
  }>((resolve) => {
    let authenticated = false;
    const socket = new WebSocket(
      `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/ws/v1/stream`,
    );
    const timeout = window.setTimeout(() => {
      socket.close();
      resolve({ authenticated, heartbeat: false, failure: "timeout" });
    }, 28_000);
    socket.onopen = () => {
      socket.send(JSON.stringify({ type: "auth", token: accessToken }));
    };
    socket.onmessage = (event) => {
      const message = JSON.parse(String(event.data)) as { type?: string };
      if (message.type === "authenticated") authenticated = true;
      if (message.type === "heartbeat") {
        window.clearTimeout(timeout);
        resolve({ authenticated, heartbeat: true });
        socket.close();
      }
      if (message.type === "error") {
        window.clearTimeout(timeout);
        resolve({ authenticated, heartbeat: false, failure: "server-error" });
        socket.close();
      }
    };
    socket.onerror = () => {
      window.clearTimeout(timeout);
      resolve({ authenticated, heartbeat: false, failure: "socket-error" });
    };
  }), token);
  expect(result).toEqual({ authenticated: true, heartbeat: true });
});

test("tiles support byte-range requests", async ({ request }) => {
  const response = await request.get(process.env.E2E_RANGE_PATH ?? "/tiles/single-port-range.txt", {
    headers: { Range: "bytes=2-5" },
  });
  expect(response.status()).toBe(206);
  expect(response.headers()["content-range"]).toMatch(/^bytes 2-5\/\d+$/);
  expect(await response.text()).toBe("2345");
});

test("Grafana is protected and reachable under /grafana", async ({ request }) => {
  const unauthenticated = await request.get("/grafana/api/health");
  expect(unauthenticated.status()).toBe(401);

  const authenticated = await request.get("/grafana/api/health", {
    headers: {
      Authorization: `Basic ${Buffer.from(
        `${process.env.GRAFANA_PROXY_USER ?? "admin"}:${process.env.GRAFANA_PROXY_PASSWORD ?? "change-me-proxy-local-only"}`,
      ).toString("base64")}`,
    },
  });
  expect(authenticated.status()).toBe(200);
});
