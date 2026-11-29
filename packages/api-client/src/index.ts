export const API_CLIENT_PACKAGE_NAME = "@kibichi/api-client";

export interface SignalRecord {
  signal_id: string;
  device_id?: string;
  observed_at?: string;
  received_at?: string;
  payload?: Record<string, unknown>;
  flags?: string[];
  scoring_evidence?: unknown[];
  score?: number | null;
  label?: string;
  reasons?: unknown[];
  [key: string]: unknown;
}

export interface SignalList {
  items: SignalRecord[];
  count: number;
}

export type ConsoleRole = "operator" | "supervisor" | "admin";

export interface ConsoleIdentity {
  subject: string;
  role: ConsoleRole;
}

export interface SupervisorSignal {
  signal_id: string;
  received_at: string;
  low_trust: boolean;
  text: string;
  position: { latitude: number; longitude: number } | null;
}

export interface SignalCluster {
  cluster_id: string;
  incident_type: string;
  count: number;
  low_trust_count: number;
  centroid: { latitude: number; longitude: number };
  first_seen: string;
  last_seen: string;
  signals: SupervisorSignal[];
}

export interface HourlyLowTrustRate {
  hour: string;
  total: number;
  low_trust: number;
  rate: number;
}

export interface SameScriptCandidate {
  candidate_id: string;
  signal_ids: string[];
  count: number;
  sample: string;
  similarity_rule: string;
  first_seen: string;
  last_seen: string;
}

export interface SupervisorOverview {
  window_hours: number;
  generated_at: string;
  correlation_sample_count: number;
  correlation_sampled: boolean;
  clusters: SignalCluster[];
  hourly_low_trust: HourlyLowTrustRate[];
  same_script_candidates: SameScriptCandidate[];
}

export interface ScoringConfiguration {
  version: string;
  bias: number;
  weights: Record<string, number>;
  thresholds: { credible: number; needs_verification: number };
  retention_periods: {
    signals_days: number;
    transcripts_days: number;
    audit_log_days: number;
  };
}

export interface ConfigVersion {
  version: string;
  configuration: ScoringConfiguration;
  checksum: string;
  status: "active" | "pending_approval" | "superseded";
  submitted_by: string | null;
  approved_by: string | null;
  approved_at: string | null;
  previous_version: string | null;
  evaluation_metrics: Record<string, number> | null;
  created_at: string | null;
}

export interface PendingConfigResponse {
  version: string;
  previous_version: string | null;
  status: "pending_approval";
  configuration: ScoringConfiguration;
  evaluation_metrics: Record<string, number> | null;
  submitted_by: string;
}

export interface AdminConfigState {
  active: {
    version: string;
    configuration: ScoringConfiguration;
    evaluation_metrics: Record<string, number> | null;
  };
  pending: ConfigVersion[];
  history: ConfigVersion[];
  last_evaluation_metrics: {
    metrics: Record<string, number>;
    created_at: string;
  } | null;
}

export interface ConfigSubmission {
  bias: number;
  weights: Record<string, number>;
  thresholds: ScoringConfiguration["thresholds"];
  retention_periods: ScoringConfiguration["retention_periods"];
}

export interface VerificationQuestion {
  question: string;
}

export type DecisionOutcome = "credible" | "false" | "request_callback" | "escalate";

export interface DecisionSubmission {
  outcome: DecisionOutcome;
  reason?: string;
}

export interface DecisionReceipt {
  decision_id: string;
  outcome: DecisionOutcome;
  status: "recorded";
}

export interface RealtimeMessage {
  type: string;
  event?: string;
  seq?: string;
  signal_id?: string;
  call_id?: string;
  [key: string]: unknown;
}

export type RealtimeStatus = "connecting" | "connected" | "disconnected" | "unauthenticated";

export interface RealtimeHandlers {
  onEvent: (event: RealtimeMessage) => void;
  onResync: (latestSeq: string) => void | Promise<void>;
  onStatus?: (status: RealtimeStatus) => void;
}

export interface RealtimeSubscription {
  close: () => void;
}

export interface ApiClientOptions {
  baseUrl?: string;
  getAccessToken?: () => string | null | Promise<string | null>;
  webSocketFactory?: (url: string) => WebSocket;
  storage?: Pick<Storage, "getItem" | "setItem"> | null;
  reconnectDelayMs?: number;
  maxReconnectDelayMs?: number;
}

export class ApiRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiRequestError";
  }
}

function browserStorage(): Pick<Storage, "getItem" | "setItem"> | null {
  try {
    return typeof sessionStorage === "undefined" ? null : sessionStorage;
  } catch {
    return null;
  }
}

function browserBaseUrl(): string {
  return typeof location === "undefined"
    ? "http://localhost/api/"
    : new URL("/api/", location.origin).toString();
}

function apiUrl(path: string, baseUrl: string): URL {
  const base = new URL(baseUrl, browserBaseUrl());
  if (!base.pathname.endsWith("/")) base.pathname += "/";
  return new URL(path.replace(/^\/+/, ""), base);
}

function toWebSocketUrl(baseUrl: string): string {
  const url = new URL("/ws/v1/stream", baseUrl);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}

export class KibichiApiClient {
  private readonly baseUrl: string;
  private readonly getAccessToken: () => string | null | Promise<string | null>;
  private readonly webSocketFactory: (url: string) => WebSocket;
  private readonly storage: Pick<Storage, "getItem" | "setItem"> | null;
  private readonly reconnectDelayMs: number;
  private readonly maxReconnectDelayMs: number;

  constructor(options: ApiClientOptions = {}) {
    this.baseUrl = new URL(options.baseUrl ?? browserBaseUrl(), browserBaseUrl()).toString();
    this.getAccessToken =
      options.getAccessToken ??
      (() => {
        try {
          return sessionStorage.getItem("kibichi_console_access_token");
        } catch {
          return null;
        }
      });
    this.webSocketFactory = options.webSocketFactory ?? ((url) => new WebSocket(url));
    this.storage = options.storage === undefined ? browserStorage() : options.storage;
    this.reconnectDelayMs = options.reconnectDelayMs ?? 500;
    this.maxReconnectDelayMs = options.maxReconnectDelayMs ?? 10_000;
  }

  async getSignals(signal?: AbortSignal): Promise<SignalList> {
    const token = await this.getAccessToken();
    if (!token) {
      throw new ApiRequestError("Console authentication is required.", 401);
    }
    const response = await fetch(apiUrl("v1/signals?limit=500", this.baseUrl), {
      headers: { Authorization: `Bearer ${token}` },
      signal,
    });
    if (!response.ok) {
      throw new ApiRequestError(`Could not load signals (${response.status}).`, response.status);
    }
    const result = (await response.json()) as SignalList;
    if (!result || !Array.isArray(result.items)) {
      throw new Error("The signals endpoint returned an invalid response.");
    }
    return result;
  }

  async getConsoleIdentity(signal?: AbortSignal): Promise<ConsoleIdentity> {
    const token = await this.getAccessToken();
    if (!token) throw new ApiRequestError("Console authentication is required.", 401);
    const response = await fetch(apiUrl("v1/console/me", this.baseUrl), {
      headers: { Authorization: `Bearer ${token}` },
      signal,
    });
    if (!response.ok) {
      throw new ApiRequestError(`Could not load console identity (${response.status}).`, response.status);
    }
    const result = (await response.json()) as ConsoleIdentity;
    if (
      !result ||
      typeof result.subject !== "string" ||
      !["operator", "supervisor", "admin"].includes(result.role)
    ) {
      throw new Error("The console identity endpoint returned an invalid response.");
    }
    return result;
  }

  async getSupervisorOverview(signal?: AbortSignal): Promise<SupervisorOverview> {
    const token = await this.getAccessToken();
    if (!token) throw new ApiRequestError("Console authentication is required.", 401);
    const response = await fetch(apiUrl("v1/supervisor/overview", this.baseUrl), {
      headers: { Authorization: `Bearer ${token}` },
      signal,
    });
    if (!response.ok) {
      throw new ApiRequestError(`Could not load supervisor data (${response.status}).`, response.status);
    }
    return (await response.json()) as SupervisorOverview;
  }

  async getAdminConfig(signal?: AbortSignal): Promise<AdminConfigState> {
    const token = await this.getAccessToken();
    if (!token) throw new ApiRequestError("Console authentication is required.", 401);
    const response = await fetch(apiUrl("v1/admin/config", this.baseUrl), {
      headers: { Authorization: `Bearer ${token}` },
      signal,
    });
    if (!response.ok) {
      throw new ApiRequestError(`Could not load admin configuration (${response.status}).`, response.status);
    }
    return (await response.json()) as AdminConfigState;
  }

  async submitAdminConfig(
    configuration: ConfigSubmission,
    signal?: AbortSignal,
  ): Promise<PendingConfigResponse> {
    const token = await this.getAccessToken();
    if (!token) throw new ApiRequestError("Console authentication is required.", 401);
    const response = await fetch(apiUrl("v1/admin/config", this.baseUrl), {
      method: "PUT",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(configuration),
      signal,
    });
    if (!response.ok) {
      throw new ApiRequestError(`Could not stage configuration (${response.status}).`, response.status);
    }
    return (await response.json()) as PendingConfigResponse;
  }

  async approveAdminConfig(version: string, signal?: AbortSignal): Promise<{
    version: string;
    status: "active";
    approved_by: string;
  }> {
    const token = await this.getAccessToken();
    if (!token) throw new ApiRequestError("Console authentication is required.", 401);
    const response = await fetch(
      apiUrl(`v1/admin/config/${encodeURIComponent(version)}/approve`, this.baseUrl),
      {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        signal,
      },
    );
    if (!response.ok) {
      throw new ApiRequestError(`Could not approve configuration (${response.status}).`, response.status);
    }
    return (await response.json()) as {
      version: string;
      status: "active";
      approved_by: string;
    };
  }

  async getSignalQuestion(
    signalId: string,
    locale: "en" | "bg",
    signal?: AbortSignal,
  ): Promise<VerificationQuestion> {
    const token = await this.getAccessToken();
    if (!token) {
      throw new ApiRequestError("Console authentication is required.", 401);
    }
    const url = apiUrl(
      `v1/signals/${encodeURIComponent(signalId)}/question`,
      this.baseUrl,
    );
    url.searchParams.set("locale", locale);
    const response = await fetch(url, {
      headers: { Authorization: `Bearer ${token}` },
      signal,
    });
    if (!response.ok) {
      throw new ApiRequestError(`Could not load a verification question (${response.status}).`, response.status);
    }
    const result = (await response.json()) as VerificationQuestion;
    if (!result || typeof result.question !== "string" || !result.question.trim()) {
      throw new Error("The verification-question endpoint returned an invalid response.");
    }
    return result;
  }

  async submitDecision(
    signalId: string,
    decision: DecisionSubmission,
    signal?: AbortSignal,
  ): Promise<DecisionReceipt> {
    const token = await this.getAccessToken();
    if (!token) {
      throw new ApiRequestError("Console authentication is required.", 401);
    }
    const response = await fetch(
      apiUrl(`v1/signals/${encodeURIComponent(signalId)}/decision`, this.baseUrl),
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(decision),
        signal,
      },
    );
    if (!response.ok) {
      throw new ApiRequestError(`Could not record the decision (${response.status}).`, response.status);
    }
    const result = (await response.json()) as DecisionReceipt;
    if (
      !result ||
      typeof result.decision_id !== "string" ||
      result.outcome !== decision.outcome ||
      result.status !== "recorded"
    ) {
      throw new Error("The decision endpoint returned an invalid response.");
    }
    return result;
  }

  subscribeRealtime(handlers: RealtimeHandlers): RealtimeSubscription {
    let active = true;
    let authenticationRequired = false;
    let socket: WebSocket | undefined;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let retryCount = 0;
    let lastSeq = this.storage?.getItem("kibichi_realtime_last_seq") ?? undefined;
    let resyncInProgress = false;

    const status = (next: RealtimeStatus) => handlers.onStatus?.(next);
    const rememberSequence = (sequence: string) => {
      lastSeq = sequence;
      this.storage?.setItem("kibichi_realtime_last_seq", sequence);
    };
    const requireAuthentication = (currentSocket: WebSocket, reason: string) => {
      if (socket !== currentSocket) return;
      authenticationRequired = true;
      status("unauthenticated");
      currentSocket.close(4401, reason);
    };

    const scheduleReconnect = () => {
      if (!active || authenticationRequired || retryTimer !== undefined || resyncInProgress) return;
      const delay = Math.min(
        this.reconnectDelayMs * 2 ** Math.min(retryCount, 5),
        this.maxReconnectDelayMs,
      );
      retryCount += 1;
      status("disconnected");
      retryTimer = setTimeout(() => {
        retryTimer = undefined;
        void connect();
      }, delay);
    };

    const connect = async () => {
      if (!active) return;
      status("connecting");
      let token: string | null;
      try {
        token = await this.getAccessToken();
      } catch {
        authenticationRequired = true;
        status("unauthenticated");
        return;
      }
      if (!token) {
        authenticationRequired = true;
        status("unauthenticated");
        return;
      }
      try {
        socket = this.webSocketFactory(toWebSocketUrl(this.baseUrl));
      } catch {
        scheduleReconnect();
        return;
      }
      const currentSocket = socket;
      let currentToken = token;
      currentSocket.onopen = () => {
        retryCount = 0;
        currentSocket.send(
          JSON.stringify({
            type: "auth",
            token,
            ...(lastSeq ? { last_seq: lastSeq } : {}),
          }),
        );
      };
      currentSocket.onmessage = (message) => {
        let event: RealtimeMessage;
        try {
          event = JSON.parse(String(message.data)) as RealtimeMessage;
        } catch {
          return;
        }
        if (!event || typeof event.type !== "string") return;
        if (event.type === "authenticated" || event.type === "reauthenticated") {
          if (typeof event.seq === "string") rememberSequence(event.seq);
          status("connected");
          return;
        }
        if (event.type === "auth_required") {
          void Promise.resolve()
            .then(() => this.getAccessToken())
            .then((refreshToken) => {
              if (!refreshToken || refreshToken === currentToken) {
                requireAuthentication(currentSocket, "token_refresh_unavailable");
                return;
              }
              if (currentSocket.readyState !== WebSocket.OPEN) {
                return;
              }
              currentToken = refreshToken;
              currentSocket.send(JSON.stringify({ type: "reauth", token: refreshToken }));
            })
            .catch(() => requireAuthentication(currentSocket, "token_refresh_failed"));
          return;
        }
        if (event.type === "resync" && typeof event.latest_seq === "string") {
          const latestSequence = event.latest_seq;
          resyncInProgress = true;
          void Promise.resolve(handlers.onResync(latestSequence))
            .then(() => rememberSequence(latestSequence))
            .catch(() => status("disconnected"))
            .finally(() => {
              resyncInProgress = false;
              if (active) {
                currentSocket.close(1000, "resync_complete");
                scheduleReconnect();
              }
            });
          return;
        }
        if (typeof event.seq === "string") rememberSequence(event.seq);
        if (
          event.type === "signal.created" ||
          event.type === "score.updated" ||
          event.type === "decision.made" ||
          event.type === "transcript.partial"
        ) {
          handlers.onEvent(event);
        } else if (
          event.type === "error" &&
          ["identity_changed", "invalid_token", "token_expired", "unauthorized"].includes(
            String(event.code),
          )
        ) {
          requireAuthentication(currentSocket, String(event.code));
        }
      };
      currentSocket.onerror = () => status("disconnected");
      currentSocket.onclose = () => {
        if (socket === currentSocket) socket = undefined;
        scheduleReconnect();
      };
    };

    void connect();
    return {
      close: () => {
        active = false;
        if (retryTimer !== undefined) clearTimeout(retryTimer);
        socket?.close(1000, "client_closed");
      },
    };
  }
}
