import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiRequestError } from "@kibichi/api-client";
import { App, type ConsoleApi } from "./App";
import type { RealtimeHandlers, SignalList } from "@kibichi/api-client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  sessionStorage.clear();
});

const initialSignals: SignalList = {
  count: 2,
  items: [
    {
      signal_id: "signal-low-trust",
      received_at: new Date().toISOString(),
      payload: { category: "Fire", position: { latitude: 42.6977, longitude: 23.3219 } },
      call_metadata: {
        cell_id: "cell-17",
        cell_site: {
          latitude: 42.698,
          longitude: 23.322,
          azimuth: 90,
          beamwidth: 65,
          radius_m: 1200,
        },
      },
      aml_position: { latitude: 42.6981, longitude: 23.3221 },
      flags: ["bad_signature"],
      score: 72,
      label: "credible",
      reasons: [
        {
          message: "Location matches the cell sector.",
          contribution_points: 12,
          group: "location_consistency",
        },
      ],
      missing_groups: ["voice_consistency"],
    },
    {
      signal_id: "signal-standard",
      received_at: new Date().toISOString(),
      payload: { category: "Traffic collision" },
      flags: [],
      score: 51,
      label: "needs_verification",
      reasons: ["A witness reported a collision."],
    },
  ],
};

function createClient() {
  let handlers: RealtimeHandlers | undefined;
  const client: ConsoleApi = {
    getSignals: vi.fn(async () => initialSignals),
    getConsoleIdentity: vi.fn(async () => ({ subject: "operator-1", role: "operator" as const })),
    getSupervisorOverview: vi.fn(async () => ({
      window_hours: 24,
      generated_at: new Date().toISOString(),
      correlation_sample_count: 0,
      correlation_sampled: false,
      clusters: [],
      hourly_low_trust: [],
      same_script_candidates: [],
    })),
    getAdminConfig: vi.fn(async () => ({
      active: {
        version: "scoring-v4",
        configuration: {
          version: "scoring-v4",
          bias: 0,
          weights: { place: 0.7 },
          thresholds: { credible: 70, needs_verification: 40 },
          retention_periods: {
            signals_days: 365,
            transcripts_days: 90,
            audit_log_days: 2555,
          },
        },
        evaluation_metrics: null,
      },
      pending: [],
      history: [],
      last_evaluation_metrics: null,
    })),
    submitAdminConfig: vi.fn(async (configuration) => ({
      version: "admin-test",
      previous_version: "scoring-v4",
      status: "pending_approval" as const,
      configuration: { ...configuration, version: "admin-test" },
      evaluation_metrics: null,
      submitted_by: "admin-1",
    })),
    approveAdminConfig: vi.fn(async (version) => ({
      version,
      status: "active" as const,
      approved_by: "admin-2",
    })),
    getSignalQuestion: vi.fn(async () => ({
      question: "What is the safest nearby landmark?",
    })),
    submitDecision: vi.fn(async (_signalId, decision) => ({
      decision_id: "decision-test",
      outcome: decision.outcome,
      status: "recorded" as const,
    })),
    subscribeRealtime: vi.fn((nextHandlers) => {
      handlers = nextHandlers;
      return { close: vi.fn() };
    }),
  };
  return {
    client,
    emit(event: Parameters<RealtimeHandlers["onEvent"]>[0]) {
      handlers?.onEvent(event);
    },
  };
}

describe("Live Queue", () => {
  it("shows a command-center shell and queue metrics without hiding signals", async () => {
    const { client } = createClient();
    render(<App client={client} initialLocale="en" />);

    expect(await screen.findAllByTestId("signal-card")).toHaveLength(2);
    expect(screen.getByRole("navigation", { name: "Operations views" })).toBeInTheDocument();

    const metrics = screen.getByLabelText("Queue overview");
    expect(within(metrics).getByText("Signals in queue").nextElementSibling).toHaveTextContent("2");
    expect(within(metrics).getByText("Priority signals").nextElementSibling).toHaveTextContent("0");
    expect(within(metrics).getByText("Awaiting verification").nextElementSibling).toHaveTextContent("1");
    expect(within(metrics).getByText("Low-trust reports").nextElementSibling).toHaveTextContent("1");
  });

  it("signs in with a local demo account and stores the short-lived token in the tab session", async () => {
    vi.stubEnv("VITE_DEMO_AUTH_ENABLED", "true");
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
      new Response(JSON.stringify({ access_token: "demo-token" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { client } = createClient();
    client.getSignals = vi.fn().mockRejectedValue(new ApiRequestError("Sign in required.", 401));
    render(<App client={client} initialLocale="en" />);

    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Username"), "admin");
    await user.type(screen.getByLabelText("Password"), "admin");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(sessionStorage.getItem("kibichi_console_access_token")).toBe("demo-token");
    });
    const request = fetchMock.mock.calls[0];
    expect(String(request?.[0])).toContain("/api/v1/auth/demo/login");
    expect(request?.[1]?.method).toBe("POST");
    expect(request?.[1]?.body).toBe(JSON.stringify({ username: "admin", password: "admin" }));
  });

  it("keeps low-trust reports visible and opens signal details with keyboard navigation", async () => {
    const { client } = createClient();
    render(<App client={client} initialLocale="en" />);

    const cards = await screen.findAllByTestId("signal-card");
    expect(cards).toHaveLength(2);
    expect(within(cards[0]).getByText("Low trust")).toBeInTheDocument();
    expect(within(cards[0]).getByText("Retained for review · trust signals are limited")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Admin$/ })).not.toBeInTheDocument();

    const user = userEvent.setup();
    await user.keyboard("j");
    expect(cards[0]).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "Fire" })).toBeInTheDocument();
    expect(await screen.findByRole("log", { name: "Live transcript updates" })).toBeInTheDocument();
    expect(screen.getByText("+12 points: Location matches the cell sector.")).toBeInTheDocument();
    expect(screen.getByText("Voice consistency")).toBeInTheDocument();
    expect(await screen.findByText("What is the safest nearby landmark?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Credible" }));
    await waitFor(() => expect(client.submitDecision).toHaveBeenCalledWith(
      "signal-low-trust",
      { outcome: "credible" },
    ));
    expect(await screen.findByText("Decision recorded.")).toBeInTheDocument();
  });

  it("uses assertive announcements for top-priority reports", async () => {
    const realtime = createClient();
    render(<App client={realtime.client} initialLocale="en" />);
    await screen.findAllByTestId("signal-card");
    await waitFor(() => expect(realtime.client.subscribeRealtime).toHaveBeenCalled());

    realtime.emit({
      type: "signal.created",
      signal_id: "urgent-fire",
      payload: { category: "Building fire" },
      flags: ["top_priority"],
      received_at: new Date().toISOString(),
    });

    expect(await screen.findByRole("alert")).toHaveTextContent("Top priority signal: Building fire.");
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
    expect(screen.getAllByTestId("signal-card")).toHaveLength(3);
  });

  it("switches the UI language to Bulgarian", async () => {
    const { client } = createClient();
    render(<App client={client} initialLocale="en" />);
    await screen.findAllByTestId("signal-card");
    fireEvent.click(screen.getByRole("button", { name: "Language" }));
    expect(screen.getByRole("heading", { name: "Поток на живо" })).toBeInTheDocument();
    expect(document.documentElement.lang).toBe("bg");
  });
});
