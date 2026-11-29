import assert from "node:assert/strict";
import test from "node:test";
import { KibichiApiClient } from "../dist/index.js";

class FakeWebSocket {
  readyState = 1;
  sent = [];
  onopen = null;
  onmessage = null;
  onerror = null;
  onclose = null;

  send(message) {
    this.sent.push(JSON.parse(message));
  }

  close() {
    this.readyState = 3;
    queueMicrotask(() => this.onclose?.());
  }

  receive(message) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
}

async function waitFor(predicate) {
  for (let attempt = 0; attempt < 30; attempt += 1) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  assert.fail("Timed out waiting for expected WebSocket activity.");
}

test("resync fetches current signals, stores the cursor, and reconnects", async () => {
  const sockets = [];
  const values = new Map();
  const storage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  };
  const client = new KibichiApiClient({
    getAccessToken: () => "short-lived-token",
    storage,
    reconnectDelayMs: 0,
    maxReconnectDelayMs: 0,
    webSocketFactory: () => {
      const socket = new FakeWebSocket();
      sockets.push(socket);
      return socket;
    },
  });
  let resyncCalls = 0;
  const subscription = client.subscribeRealtime({
    onEvent: () => {},
    onResync: async (sequence) => {
      assert.equal(sequence, "42");
      resyncCalls += 1;
    },
  });

  try {
    await waitFor(() => sockets.length === 1);
    sockets[0].onopen();
    assert.deepEqual(sockets[0].sent[0], { type: "auth", token: "short-lived-token" });
    sockets[0].receive({ type: "resync", latest_seq: "42" });
    await waitFor(() => sockets.length === 2);
    assert.equal(resyncCalls, 1);
    assert.equal(values.get("kibichi_realtime_last_seq"), "42");
    sockets[1].onopen();
    assert.deepEqual(sockets[1].sent[0], {
      type: "auth",
      token: "short-lived-token",
      last_seq: "42",
    });
  } finally {
    subscription.close();
  }
});

test("expired realtime authentication stops reconnecting until the client is restarted", async () => {
  const sockets = [];
  const statuses = [];
  const client = new KibichiApiClient({
    getAccessToken: () => "expired-token",
    storage: null,
    reconnectDelayMs: 0,
    maxReconnectDelayMs: 0,
    webSocketFactory: () => {
      const socket = new FakeWebSocket();
      sockets.push(socket);
      return socket;
    },
  });
  const subscription = client.subscribeRealtime({
    onEvent: () => {},
    onResync: async () => {},
    onStatus: (status) => statuses.push(status),
  });

  try {
    await waitFor(() => sockets.length === 1);
    sockets[0].onopen();
    sockets[0].receive({ type: "error", code: "unauthorized" });
    await waitFor(() => statuses.includes("unauthenticated"));
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.equal(sockets.length, 1);
  } finally {
    subscription.close();
  }
});
