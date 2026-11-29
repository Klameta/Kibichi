import { useQuery, useQueryClient, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  AlertCircle,
  AudioLines,
  Activity,
  CheckCircle2,
  CircleHelp,
  CircleX,
  Clock3,
  Moon,
  Radio,
  ShieldAlert,
  ShieldCheck,
  Settings,
  Siren,
  Sun,
  TriangleAlert,
} from "lucide-react";
import {
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ApiRequestError,
  type ConsoleIdentity,
  type DecisionSubmission,
  KibichiApiClient,
  type RealtimeMessage,
  type RealtimeStatus,
  type SignalList,
  type SignalRecord,
} from "@kibichi/api-client";
import { translate, type Locale, type TranslationKey } from "@kibichi/i18n";
import { Badge } from "./components/ui/badge";
import { Button } from "./components/ui/button";
import { Card, CardContent } from "./components/ui/card";
import { AdminView, SupervisorView, type OperationsApi } from "./components/OperationsViews";
import { SignalDetailScreen } from "./components/SignalDetailScreen";

const SIGNALS_QUERY_KEY = ["signals"] as const;
const defaultApiClient = new KibichiApiClient({
  baseUrl: import.meta.env.VITE_API_BASE_URL ?? "/api/",
});

export interface ConsoleApi extends OperationsApi {
  getSignals: (signal?: AbortSignal) => Promise<SignalList>;
  getConsoleIdentity: (signal?: AbortSignal) => Promise<ConsoleIdentity>;
  getSignalQuestion: (
    signalId: string,
    locale: Locale,
    signal?: AbortSignal,
  ) => Promise<{ question: string }>;
  submitDecision: (
    signalId: string,
    decision: DecisionSubmission,
    signal?: AbortSignal,
  ) => Promise<{ decision_id: string; outcome: DecisionSubmission["outcome"]; status: "recorded" }>;
  subscribeRealtime: (handlers: {
    onEvent: (event: RealtimeMessage) => void;
    onResync: (latestSeq: string) => void | Promise<void>;
    onStatus?: (status: RealtimeStatus) => void;
  }) => { close: () => void };
}

interface AppProps {
  client?: ConsoleApi;
  initialLocale?: Locale;
}

interface Coordinates {
  latitude: number;
  longitude: number;
}

interface SignalView {
  signal: SignalRecord;
  category: string;
  score: number | null;
  label: string;
  topPriority: boolean;
  lowTrust: boolean;
  channel: "call" | "report" | "unknown";
  age: string;
  reasons: string[];
  coordinates?: Coordinates;
}

const labelKeys: Record<string, TranslationKey> = {
  credible: "queue.label.credible",
  needs_verification: "queue.label.needs_verification",
  likely_false: "queue.label.likely_false",
  insufficient_data: "queue.label.insufficient_data",
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function text(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function normalizeLabel(value: unknown): string {
  const normalized = text(value)?.toLowerCase().replace(/[\s-]+/g, "_");
  return normalized && labelKeys[normalized] ? normalized : "unknown";
}

function toCoordinates(value: unknown): Coordinates | undefined {
  if (Array.isArray(value) && value.length >= 2) {
    const latitude = Number(value[0]);
    const longitude = Number(value[1]);
    if (Number.isFinite(latitude) && Number.isFinite(longitude)) return { latitude, longitude };
  }
  if (!isRecord(value)) return undefined;
  const latitude = Number(value.latitude ?? value.lat);
  const longitude = Number(value.longitude ?? value.lon ?? value.lng);
  if (
    Number.isFinite(latitude) &&
    Number.isFinite(longitude) &&
    Math.abs(latitude) <= 90 &&
    Math.abs(longitude) <= 180
  ) {
    return { latitude, longitude };
  }
  return undefined;
}

function getCoordinates(signal: SignalRecord): Coordinates | undefined {
  const payload = isRecord(signal.payload) ? signal.payload : {};
  return (
    toCoordinates(payload.position) ??
    toCoordinates(payload.location) ??
    toCoordinates(payload.aml_position) ??
    toCoordinates(signal.position) ??
    toCoordinates(signal.location)
  );
}

function getAge(signal: SignalRecord, now: number, locale: Locale): string {
  const timestamp = Date.parse(signal.received_at ?? signal.observed_at ?? "");
  if (!Number.isFinite(timestamp)) return translate(locale, "queue.justNow");
  const minutes = Math.max(0, Math.floor((now - timestamp) / 60_000));
  if (minutes < 1) return translate(locale, "queue.justNow");
  if (minutes < 60) return translate(locale, "queue.minutesAgo", { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return translate(locale, "queue.hoursAgo", { count: hours });
  return translate(locale, "queue.daysAgo", { count: Math.floor(hours / 24) });
}

function reasonText(reason: unknown, locale: Locale): string {
  if (typeof reason === "string") return reason;
  if (!isRecord(reason)) return translate(locale, "queue.reason.generic");
  const message = text(reason.message) ?? text(reason.reason);
  if (message) return message;
  const code = (text(reason.code) ?? text(reason.feature) ?? "").toLowerCase();
  if (code.includes("signature")) return translate(locale, "queue.reason.badSignature");
  if (code.includes("place") || code.includes("location")) return translate(locale, "queue.reason.place");
  if (code.includes("burst") || code.includes("rate")) return translate(locale, "queue.reason.burst");
  if (code.includes("voice") || code.includes("spoof")) return translate(locale, "queue.reason.voice");
  if (code.includes("behaviour") || code.includes("behavior") || code.includes("account")) {
    return translate(locale, "queue.reason.behaviour");
  }
  return translate(locale, "queue.reason.generic");
}

function signalView(signal: SignalRecord, now: number, locale: Locale): SignalView {
  const payload = isRecord(signal.payload) ? signal.payload : {};
  const label = normalizeLabel(signal.label ?? payload.label);
  const rawScore =
    typeof signal.score === "number"
      ? signal.score
      : isRecord(signal.score_event)
        ? signal.score_event.score
        : null;
  const score =
    typeof rawScore === "number" && Number.isFinite(rawScore)
      ? Math.max(0, Math.min(100, rawScore))
      : null;
  const flags = Array.isArray(signal.flags) ? signal.flags : [];
  const priorityValue = text(signal.priority ?? payload.priority)?.toLowerCase();
  const topPriority =
    priorityValue === "top" ||
    priorityValue === "urgent" ||
    priorityValue === "top_priority" ||
    signal.life_threat_override === true ||
    payload.life_threat_override === true ||
    flags.includes("top_priority") ||
    flags.includes("life_threat_override");
  const lowTrust = flags.some((flag) =>
    ["bad_signature", "rate_limited", "low_trust", "unverified"].includes(String(flag)),
  );
  const channelValue = text(signal.channel ?? payload.channel ?? payload.source)?.toLowerCase();
  const channel =
    channelValue?.includes("call") || Boolean(signal.call_id)
      ? "call"
      : channelValue?.includes("report") || payload.report !== undefined
        ? "report"
        : "unknown";
  const reasonList = Array.isArray(signal.reasons)
    ? signal.reasons
    : Array.isArray(signal.scoring_evidence)
      ? signal.scoring_evidence
      : [];

  return {
    signal,
    category:
      text(payload.category) ??
      text(payload.incident_type) ??
      text(signal.category) ??
      translate(locale, "queue.label.unknown"),
    score,
    label,
    topPriority,
    lowTrust,
    channel,
    age: getAge(signal, now, locale),
    reasons: reasonList.slice(0, 3).map((reason) => reasonText(reason, locale)),
    coordinates: getCoordinates(signal),
  };
}

function isTopPriority(event: RealtimeMessage): boolean {
  const payload = isRecord(event.payload) ? event.payload : {};
  return (
    event.priority === "top" ||
    event.priority === "urgent" ||
    event.priority === "top_priority" ||
    event.life_threat_override === true ||
    payload.life_threat_override === true ||
    (Array.isArray(event.flags) &&
      event.flags.some((flag) => flag === "top_priority" || flag === "life_threat_override"))
  );
}

function mergeRealtimeEvent(current: SignalList | undefined, event: RealtimeMessage): SignalList {
  const existing = current?.items ?? [];
  const signalId = text(event.signal_id) ?? text(event.call_id);
  if (!signalId) return current ?? { items: [], count: 0 };

  if (event.type === "signal.created") {
    const record: SignalRecord = {
      signal_id: signalId,
      device_id: text(event.device_id),
      received_at: text(event.received_at) ?? new Date().toISOString(),
      payload: isRecord(event.payload) ? event.payload : {},
      flags: Array.isArray(event.flags) ? event.flags.map(String) : [],
      scoring_evidence: Array.isArray(event.scoring_evidence) ? event.scoring_evidence : [],
      priority: event.priority,
      life_threat_override: event.life_threat_override,
    };
    const items = [record, ...existing.filter((signal) => signal.signal_id !== signalId)];
    return { items, count: Math.max(current?.count ?? 0, items.length) };
  }

  const items = existing.map((signal) => {
    if (signal.signal_id !== signalId) return signal;
    if (event.type === "score.updated") {
      return {
        ...signal,
        score: typeof event.score === "number" ? event.score : signal.score,
        label: text(event.label) ?? signal.label,
        reasons: Array.isArray(event.reasons) ? event.reasons : signal.reasons,
        missing_groups: Array.isArray(event.missing_groups)
          ? event.missing_groups
          : signal.missing_groups,
        score_event: event,
        priority: isTopPriority(event) ? "top_priority" : signal.priority,
      };
    }
    if (event.type === "decision.made") return { ...signal, decision: event };
    if (event.type === "transcript.partial") {
      const transcriptText = text(event.transcript) ?? text(event.text);
      if (!transcriptText) return signal;
      const transcriptLog = Array.isArray(signal.transcript_log)
        ? signal.transcript_log.filter(isRecord)
        : [];
      if (typeof event.seq === "string" && transcriptLog.some((entry) => entry.seq === event.seq)) {
        return { ...signal, transcript: transcriptText };
      }
      return {
        ...signal,
        transcript: transcriptText,
        transcript_log: [
          ...transcriptLog,
          {
            text: transcriptText,
            language: text(event.language),
            created_at: text(event.created_at) ?? new Date().toISOString(),
            seq: text(event.seq),
          },
        ].slice(-100),
      };
    }
    return signal;
  });
  return { items, count: current?.count ?? items.length };
}

function statusText(status: RealtimeStatus, locale: Locale): string {
  const keys: Record<RealtimeStatus, TranslationKey> = {
    connecting: "queue.connecting",
    connected: "queue.connected",
    disconnected: "queue.disconnected",
    unauthenticated: "queue.unauthenticated",
  };
  return translate(locale, keys[status]);
}

function labelText(label: string, locale: Locale): string {
  const key = labelKeys[label] ?? "queue.label.unknown";
  return translate(locale, key);
}

function labelVariant(label: string): "success" | "warning" | "danger" | "secondary" {
  if (label === "credible") return "success";
  if (label === "needs_verification") return "warning";
  if (label === "likely_false") return "danger";
  return "secondary";
}

function LabelIcon({ label }: { label: string }) {
  const props = { size: 17, "aria-hidden": true as const };
  if (label === "credible") return <ShieldCheck {...props} />;
  if (label === "needs_verification") return <TriangleAlert {...props} />;
  if (label === "likely_false") return <CircleX {...props} />;
  return <CircleHelp {...props} />;
}

function MiniMap({
  coordinates,
  locale,
}: {
  coordinates?: Coordinates;
  locale: Locale;
}) {
  const markerX = coordinates
    ? 25 + (Math.abs(Math.round(coordinates.longitude * 100)) % 50)
    : 50;
  const markerY = coordinates
    ? 25 + (Math.abs(Math.round(coordinates.latitude * 100)) % 50)
    : 50;
  const locationLabel = coordinates
    ? `${coordinates.latitude.toFixed(4)}, ${coordinates.longitude.toFixed(4)}`
    : translate(locale, "queue.locationUnavailable");

  return (
    <figure className="mini-map">
      <svg
        aria-label={translate(locale, "queue.schematicMap")}
        className="mini-map__svg"
        role="img"
        viewBox="0 0 160 96"
      >
        <path d="M-8 22 C28 10 52 40 82 31 S130 10 170 24" />
        <path d="M-6 69 C25 58 45 82 75 68 S126 46 167 68" />
        <path d="M35 -8 C47 19 29 44 43 103" />
        <path d="M112 -5 C95 22 125 46 108 101" />
        <path d="M8 48 L154 48" />
        {coordinates ? (
          <g transform={`translate(${markerX} ${markerY})`}>
            <circle className="mini-map__halo" r="11" />
            <circle className="mini-map__marker" r="5" />
          </g>
        ) : (
          <g transform="translate(80 48)">
            <circle className="mini-map__unknown" r="8" />
            <circle className="mini-map__marker" r="3" />
          </g>
        )}
      </svg>
      <figcaption>{locationLabel}</figcaption>
    </figure>
  );
}

function SignalCard({
  item,
  index,
  locale,
  onFocus,
  onOpen,
}: {
  item: SignalView;
  index: number;
  locale: Locale;
  onFocus: (index: number) => void;
  onOpen: () => void;
}) {
  const { signal, category, score, label, topPriority, lowTrust, channel, age, reasons, coordinates } =
    item;
  const channelKey: TranslationKey =
    channel === "call"
      ? "queue.channel.call"
      : channel === "report"
        ? "queue.channel.report"
        : "queue.channel.unknown";
  const cardLabel = [
    category,
    labelText(label, locale),
    score === null ? translate(locale, "queue.noScore") : `${score.toFixed(0)} ${translate(locale, "queue.score")}`,
    age,
    translate(locale, channelKey),
    lowTrust ? translate(locale, "queue.lowTrust") : "",
  ]
    .filter(Boolean)
    .join(". ");

  const onCardKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key === "Enter" && event.target === event.currentTarget) {
      event.preventDefault();
      onOpen();
    }
  };

  return (
    <Card
      aria-label={cardLabel}
      className={`signal-card${lowTrust ? " signal-card--low-trust" : ""}${topPriority ? " signal-card--priority" : ""}`}
      data-signal-card
      data-signal-id={signal.signal_id}
      data-testid="signal-card"
      onFocus={() => onFocus(index)}
      onKeyDown={onCardKeyDown}
      tabIndex={0}
    >
      <CardContent className="signal-card__content">
        <div className="signal-card__main">
          <div className="signal-card__heading">
            <div className="signal-card__category">
              <span className="signal-card__category-icon" aria-hidden="true">
                {channel === "call" ? <AudioLines size={18} /> : <Radio size={18} />}
              </span>
              <div>
                <p className="signal-card__eyebrow">{translate(locale, channelKey)}</p>
                <h2>{category}</h2>
              </div>
            </div>
            <div className="signal-card__score" aria-label={`${translate(locale, "queue.score")}: ${score ?? translate(locale, "queue.noScore")}`}>
              <span>{score === null ? "—" : Math.round(score)}</span>
              <small>{score === null ? translate(locale, "queue.noScore") : translate(locale, "queue.score")}</small>
            </div>
          </div>

          <div className="signal-card__badges">
            <Badge variant={labelVariant(label)}>
              <LabelIcon label={label} />
              {labelText(label, locale)}
            </Badge>
            {topPriority && (
              <Badge variant="danger">
                <Siren aria-hidden="true" size={15} />
                {translate(locale, "queue.topPriority")}
              </Badge>
            )}
            {lowTrust && (
              <Badge variant="outline" className="trust-badge">
                <ShieldAlert aria-hidden="true" size={15} />
                {translate(locale, "queue.lowTrust")}
              </Badge>
            )}
          </div>

          {lowTrust && <p className="signal-card__trust-note">{translate(locale, "queue.lowTrustNote")}</p>}

          <section aria-label={translate(locale, "queue.reasons")} className="signal-card__reasons">
            <h3>{translate(locale, "queue.reasons")}</h3>
            {reasons.length ? (
              <ul>
                {reasons.map((reason, reasonIndex) => (
                  <li key={`${reasonIndex}-${reason}`}>
                    <CheckCircle2 aria-hidden="true" size={15} />
                    <span>{reason}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p>{translate(locale, "queue.noReasons")}</p>
            )}
          </section>

          <div className="signal-card__meta">
            <span>
              <Clock3 aria-hidden="true" size={15} />
              <span className="sr-only">{translate(locale, "queue.age")}: </span>
              <time dateTime={signal.received_at ?? signal.observed_at}>{age}</time>
            </span>
            <span className="signal-card__id">{signal.signal_id.slice(0, 8)}</span>
          </div>
          <Button className="signal-card__open" onClick={onOpen} type="button" variant="outline">
            {translate(locale, "queue.details")}
          </Button>
        </div>
        <MiniMap coordinates={coordinates} locale={locale} />
      </CardContent>
    </Card>
  );
}

function detectLocale(): Locale {
  return typeof navigator !== "undefined" && navigator.language.toLowerCase().startsWith("bg")
    ? "bg"
    : "en";
}

function DemoSignIn({
  locale,
  onAuthenticated,
}: {
  locale: Locale;
  onAuthenticated: () => Promise<void>;
}) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      const baseUrl = new URL(
        import.meta.env.VITE_API_BASE_URL ?? "/api/",
        window.location.origin,
      );
      if (!baseUrl.pathname.endsWith("/")) baseUrl.pathname += "/";
      const response = await fetch(new URL("v1/auth/demo/login", baseUrl), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const body: unknown = await response.json();
      if (!response.ok || !isRecord(body) || typeof body.access_token !== "string") {
        setError(translate(locale, "auth.demoFailed"));
        return;
      }
      sessionStorage.setItem("kibichi_console_access_token", body.access_token);
      setPassword("");
      await onAuthenticated();
    } catch {
      setError(translate(locale, "auth.demoFailed"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="queue-state queue-state--error">
      <form className="demo-login" onSubmit={(event) => void submit(event)}>
        <div>
          <h2>{translate(locale, "queue.unauthenticated")}</h2>
          <p>{translate(locale, "queue.signIn")}</p>
        </div>
        <label className="demo-login__field" htmlFor="demo-username">
          {translate(locale, "auth.username")}
          <input
            autoComplete="username"
            id="demo-username"
            onChange={(event) => setUsername(event.target.value)}
            required
            value={username}
          />
        </label>
        <label className="demo-login__field" htmlFor="demo-password">
          {translate(locale, "auth.password")}
          <input
            autoComplete="current-password"
            id="demo-password"
            onChange={(event) => setPassword(event.target.value)}
            required
            type="password"
            value={password}
          />
        </label>
        {error && <p className="demo-login__error" role="alert">{error}</p>}
        <Button disabled={submitting} type="submit">
          {submitting ? translate(locale, "auth.signingIn") : translate(locale, "auth.signIn")}
        </Button>
      </form>
    </div>
  );
}

function readTheme(): "dark" | "light" {
  try {
    const saved = localStorage.getItem("kibichi_console_theme");
    if (saved === "dark" || saved === "light") return saved;
  } catch {
    // Theme preference storage is optional.
  }
    return "dark";
}

function LiveQueue({ client, initialLocale }: Required<AppProps>) {
  const queryClient = useQueryClient();
  const demoAuthEnabled = import.meta.env.VITE_DEMO_AUTH_ENABLED === "true";
  const [locale, setLocale] = useState<Locale>(initialLocale);
  const [theme, setTheme] = useState<"dark" | "light">(readTheme);
  const [connection, setConnection] = useState<RealtimeStatus>("connecting");
  const [authGeneration, setAuthGeneration] = useState(0);
  const [clock, setClock] = useState(Date.now());
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedView, setSelectedView] = useState<"queue" | "supervisor" | "admin">("queue");
  const [politeAnnouncement, setPoliteAnnouncement] = useState("");
  const [priorityAnnouncement, setPriorityAnnouncement] = useState("");
  const initialIds = useRef(new Set<string>());
  const focusedIndex = useRef(-1);
  const returnFocusSignalId = useRef<string | null>(null);

  const signalsQuery = useQuery({
    queryKey: SIGNALS_QUERY_KEY,
    queryFn: ({ signal }) => client.getSignals(signal),
    retry: false,
    staleTime: 15_000,
  });
  const identityQuery = useQuery({
    queryKey: ["console-identity"],
    queryFn: ({ signal }) => client.getConsoleIdentity(signal),
    retry: false,
    staleTime: 60_000,
  });
  const identity = identityQuery.data ?? { subject: "", role: "operator" as const };
  const signals = signalsQuery.data?.items ?? [];
  const views = useMemo(
    () => signals.map((signal) => signalView(signal, clock, locale)),
    [signals, clock, locale],
  );
  const selected = views.find((item) => item.signal.signal_id === selectedId) ?? null;

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.lang = locale;
    try {
      localStorage.setItem("kibichi_console_theme", theme);
    } catch {
      // Theme preference storage is optional.
    }
  }, [theme, locale]);

  useEffect(() => {
    const timer = window.setInterval(() => setClock(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!signalsQuery.data) return;
    for (const signal of signalsQuery.data.items) initialIds.current.add(signal.signal_id);
  }, [signalsQuery.data]);

  useEffect(() => {
    if (!signalsQuery.data) return;
    const subscription = client.subscribeRealtime({
      onStatus: (status) => {
        setConnection(status);
        if (status === "unauthenticated") {
          void queryClient.invalidateQueries({ queryKey: SIGNALS_QUERY_KEY });
          void queryClient.invalidateQueries({ queryKey: ["console-identity"] });
        }
      },
      onResync: async () => {
        await queryClient.fetchQuery({
          queryKey: SIGNALS_QUERY_KEY,
          queryFn: () => client.getSignals(),
        });
      },
      onEvent: (event) => {
        if (event.type === "signal.created" && typeof event.signal_id === "string") {
          if (!initialIds.current.has(event.signal_id)) {
            initialIds.current.add(event.signal_id);
            const labelValue = isRecord(event.payload)
              ? text(event.payload.category) ?? text(event.payload.incident_type)
              : undefined;
            const label = labelValue ?? translate(locale, "queue.label.unknown");
            if (isTopPriority(event)) {
              setPoliteAnnouncement("");
              setPriorityAnnouncement(translate(locale, "queue.announcement.priority", { label }));
            } else {
              setPriorityAnnouncement("");
              setPoliteAnnouncement(translate(locale, "queue.announcement.normal", { label }));
            }
          }
        }
        queryClient.setQueryData<SignalList>(SIGNALS_QUERY_KEY, (current) =>
          mergeRealtimeEvent(current, event),
        );
      },
    });
    return () => subscription.close();
  }, [authGeneration, client, locale, queryClient, signalsQuery.data !== undefined]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      const target = event.target;
      if (
        (target instanceof HTMLElement &&
          target.closest("input, textarea, select, [contenteditable='true'], [role='dialog']")) ||
        document.querySelector("[role='dialog']")
      ) {
        return;
      }
      if (event.key !== "j" && event.key !== "k") return;
      const cards = Array.from(document.querySelectorAll<HTMLElement>("[data-signal-card]"));
      if (!cards.length) return;
      event.preventDefault();
      const activeIndex = cards.indexOf(document.activeElement as HTMLElement);
      const currentIndex = activeIndex >= 0 ? activeIndex : focusedIndex.current;
      const nextIndex =
        currentIndex < 0
          ? event.key === "j"
            ? 0
            : cards.length - 1
          : Math.min(cards.length - 1, Math.max(0, currentIndex + (event.key === "j" ? 1 : -1)));
      focusedIndex.current = nextIndex;
      cards[nextIndex]?.focus();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const openSignal = useCallback((signalId: string) => setSelectedId(signalId), []);
  const closeDetails = useCallback(() => setSelectedId(null), []);

  useEffect(() => {
    if (selectedId !== null || !returnFocusSignalId.current) return;
    const signalId = returnFocusSignalId.current;
    returnFocusSignalId.current = null;
    Array.from(document.querySelectorAll<HTMLElement>("[data-signal-id]"))
      .find((card) => card.dataset.signalId === signalId)
      ?.focus();
  }, [selectedId]);

  const errorNeedsAuth =
    signalsQuery.error instanceof ApiRequestError && signalsQuery.error.status === 401;

  if (selected) {
    return (
      <SignalDetailScreen
        api={client}
        item={selected}
        locale={locale}
        onBack={closeDetails}
      />
    );
  }

  return (
    <div className="console-shell">
      <a className="skip-link" href="#main-content">
        {translate(locale, "queue.skipToContent")}
      </a>
      <aside className="console-sidebar">
        <a className="brand" href="#main-content" aria-label={translate(locale, "queue.brand")}>
          <span className="brand__mark"><ShieldCheck aria-hidden="true" size={20} /></span>
          <span className="brand__name">{translate(locale, "queue.brand")}</span>
        </a>
        <p className="sidebar-caption">{translate(locale, "queue.eyebrow")}</p>
        <nav aria-label={translate(locale, "ops.navigation")} className="operations-nav">
          <p className="operations-nav__label">{translate(locale, "ops.navigation")}</p>
          <button
            aria-current={selectedView === "queue" ? "page" : undefined}
            className={selectedView === "queue" ? "operations-nav__item is-active" : "operations-nav__item"}
            onClick={() => setSelectedView("queue")}
            type="button"
          >
            <Radio aria-hidden="true" size={17} />
            <span>{translate(locale, "nav.queue")}</span>
          </button>
          {(identity.role === "supervisor" || identity.role === "admin") && (
            <button
              aria-current={selectedView === "supervisor" ? "page" : undefined}
              className={selectedView === "supervisor" ? "operations-nav__item is-active" : "operations-nav__item"}
              onClick={() => setSelectedView("supervisor")}
              type="button"
            >
              <Activity aria-hidden="true" size={17} />
              <span>{translate(locale, "nav.supervisor")}</span>
            </button>
          )}
          {identity.role === "admin" && (
            <button
              aria-current={selectedView === "admin" ? "page" : undefined}
              className={selectedView === "admin" ? "operations-nav__item is-active" : "operations-nav__item"}
              onClick={() => setSelectedView("admin")}
              type="button"
            >
              <Settings aria-hidden="true" size={17} />
              <span>{translate(locale, "nav.admin")}</span>
            </button>
          )}
        </nav>
        <div className="sidebar-footer">
          <ShieldCheck aria-hidden="true" size={17} />
          <span>{translate(locale, "queue.footerNote")}</span>
        </div>
      </aside>

      <div className="console-workspace">
        <header className="topbar">
          <div className="topbar__context">
            <span>{translate(locale, "queue.eyebrow")}</span>
            <strong>
              {selectedView === "queue"
                ? translate(locale, "nav.queue")
                : translate(locale, selectedView === "supervisor" ? "nav.supervisor" : "nav.admin")}
            </strong>
          </div>
          <div className="topbar__actions">
            <Badge className={`connection-badge connection-badge--${connection}`}>
              <span aria-hidden="true" className="connection-dot" />
              {statusText(connection, locale)}
            </Badge>
            <Button
              aria-label={translate(locale, theme === "dark" ? "queue.lightMode" : "queue.darkMode")}
              onClick={() => setTheme((previous) => previous === "dark" ? "light" : "dark")}
              size="icon"
              variant="ghost"
            >
              {theme === "dark" ? <Sun aria-hidden="true" size={18} /> : <Moon aria-hidden="true" size={18} />}
            </Button>
            <Button
              aria-label={translate(locale, "queue.locale")}
              onClick={() => setLocale((previous) => previous === "en" ? "bg" : "en")}
              variant="outline"
            >
              {locale === "en" ? "BG" : "EN"}
            </Button>
            <span className="operator-avatar" aria-hidden="true">
              {identity.role === "admin" ? "AD" : identity.role === "supervisor" ? "SV" : "OP"}
            </span>
          </div>
        </header>

        {selectedView === "supervisor" ? (
          <SupervisorView api={client} locale={locale} />
        ) : selectedView === "admin" ? (
          <AdminView api={client} identity={identity} locale={locale} />
        ) : (
        <main className="queue-main" id="main-content">
          <div className="queue-heading">
            <div>
              <div className="queue-heading__eyebrow">
                <span className="live-indicator" aria-hidden="true" />
                {translate(locale, "queue.live")}
              </div>
              <h1>{translate(locale, "queue.title")}</h1>
              <p>{translate(locale, "queue.subtitle")}</p>
            </div>
            <div className="queue-heading__count" aria-live="polite">
              <span>{signalsQuery.data?.count ?? 0}</span>
              <span>{translate(locale, "queue.signalCount", { count: signalsQuery.data?.count ?? 0 })}</span>
            </div>
          </div>

          {signalsQuery.data && (
            <dl aria-label={translate(locale, "queue.metrics")} className="queue-metrics">
              <div className="queue-metric">
                <dt>{translate(locale, "queue.metric.total")}</dt>
                <dd>{signalsQuery.data.count}</dd>
              </div>
              <div className="queue-metric queue-metric--priority">
                <dt>{translate(locale, "queue.metric.priority")}</dt>
                <dd>{views.filter((item) => item.topPriority).length}</dd>
              </div>
              <div className="queue-metric queue-metric--review">
                <dt>{translate(locale, "queue.metric.review")}</dt>
                <dd>{views.filter((item) => item.label === "needs_verification").length}</dd>
              </div>
              <div className="queue-metric queue-metric--trust">
                <dt>{translate(locale, "queue.metric.lowTrust")}</dt>
                <dd>{views.filter((item) => item.lowTrust).length}</dd>
              </div>
            </dl>
          )}

          <p className="keyboard-hint">
            <kbd>J</kbd> / <kbd>K</kbd> {translate(locale, "queue.keyboardNavigate")} · <kbd>Enter</kbd> {translate(locale, "queue.keyboardOpen")}
          </p>

          <section aria-label={translate(locale, "queue.title")} aria-busy={signalsQuery.isLoading}>
            {signalsQuery.isLoading && (
              <div className="queue-state" role="status">
                <span className="loading-spinner" aria-hidden="true" />
                {translate(locale, "queue.loading")}
              </div>
            )}
            {signalsQuery.isError && errorNeedsAuth && demoAuthEnabled ? (
              <DemoSignIn
                locale={locale}
                onAuthenticated={async () => {
                  await Promise.all([signalsQuery.refetch(), identityQuery.refetch()]);
                  setAuthGeneration((generation) => generation + 1);
                }}
              />
            ) : signalsQuery.isError ? (
              <div className="queue-state queue-state--error" role="alert">
                <AlertCircle aria-hidden="true" size={20} />
                <div>
                  <h2>{errorNeedsAuth ? translate(locale, "queue.unauthenticated") : translate(locale, "queue.loadError")}</h2>
                  <p>{errorNeedsAuth ? translate(locale, "queue.signIn") : translate(locale, "queue.loadError")}</p>
                  <Button onClick={() => void signalsQuery.refetch()} type="button" variant="outline">
                    {translate(locale, "queue.retry")}
                  </Button>
                </div>
              </div>
            ) : null}
            {signalsQuery.isSuccess && signals.length === 0 && (
              <div className="queue-state queue-state--empty">
                <span className="empty-icon"><Radio aria-hidden="true" size={22} /></span>
                <h2>{translate(locale, "queue.empty")}</h2>
                <p>{translate(locale, "queue.emptyDescription")}</p>
              </div>
            )}
            {signals.length > 0 && (
              <div className="signal-list">
                {views.map((item, index) => (
                  <SignalCard
                    key={item.signal.signal_id}
                    item={item}
                    index={index}
                    locale={locale}
                    onFocus={(focused) => { focusedIndex.current = focused; }}
                    onOpen={() => {
                      returnFocusSignalId.current = item.signal.signal_id;
                      openSignal(item.signal.signal_id);
                    }}
                  />
                ))}
              </div>
            )}
          </section>

          <p className="queue-footer">
            <span><ShieldCheck aria-hidden="true" size={15} /> {translate(locale, "queue.footerNote")}</span>
            <span>{translate(locale, "queue.signalCount", { count: signals.length })}</span>
          </p>
        </main>
        )}

        <div aria-atomic="true" aria-live="polite" className="sr-only" role="status">
          {politeAnnouncement}
        </div>
        <div aria-atomic="true" aria-live="assertive" className="sr-only" role="alert">
          {priorityAnnouncement}
        </div>
      </div>

    </div>
  );
}

export function App({ client = defaultApiClient, initialLocale = detectLocale() }: AppProps = {}) {
  const [queryClient] = useState(
    () => new QueryClient({
      defaultOptions: {
        queries: {
          refetchOnWindowFocus: false,
          retry: false,
        },
      },
    }),
  );
  return (
    <QueryClientProvider client={queryClient}>
      <LiveQueue client={client} initialLocale={initialLocale} />
    </QueryClientProvider>
  );
}
