import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  AudioLines,
  Check,
  Clock3,
  MapPin,
  ShieldAlert,
  TriangleAlert,
} from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import type {
  DecisionOutcome,
  DecisionSubmission,
  SignalRecord,
} from "@kibichi/api-client";
import { translate, type Locale, type TranslationKey } from "@kibichi/i18n";
import { Button } from "./ui/button";
import type { CellSector, MapPosition, SignalMapPin } from "./SignalMap";

const SIGNALS_QUERY_KEY = ["signals"] as const;
const SignalMap = lazy(() =>
  import("./SignalMap").then(({ SignalMap: Component }) => ({ default: Component })),
);

export interface SignalDetailItem {
  signal: SignalRecord;
  category: string;
  score: number | null;
  label: string;
  topPriority: boolean;
  age: string;
  reasons: string[];
  coordinates?: MapPosition;
}

interface DecisionApi {
  getSignalQuestion: (
    signalId: string,
    locale: Locale,
    signal?: AbortSignal,
  ) => Promise<{ question: string }>;
  submitDecision: (
    signalId: string,
    decision: DecisionSubmission,
    signal?: AbortSignal,
  ) => Promise<{ decision_id: string; outcome: DecisionOutcome; status: "recorded" }>;
}

interface SignalDetailScreenProps {
  item: SignalDetailItem;
  locale: Locale;
  api: DecisionApi;
  onBack: () => void;
}

interface EvidenceReason {
  message: string;
  points?: number;
}

interface TranscriptEntry {
  text: string;
  language?: string;
  created_at?: string;
}

const actionDefinitions: Array<{
  outcome: DecisionOutcome;
  label: TranslationKey;
  shortcut: string;
  variant: "default" | "outline" | "ghost";
}> = [
  { outcome: "credible", label: "detail.action.credible", shortcut: "C", variant: "default" },
  { outcome: "false", label: "detail.action.false", shortcut: "F", variant: "outline" },
  {
    outcome: "request_callback",
    label: "detail.action.callback",
    shortcut: "R",
    variant: "outline",
  },
  { outcome: "escalate", label: "detail.action.escalate", shortcut: "E", variant: "outline" },
];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asText(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function asPosition(value: unknown): MapPosition | undefined {
  if (!isRecord(value)) return undefined;
  const nested = value.position ?? value.coordinates ?? value.geometry;
  if (nested !== undefined) {
    const fromNested = asPosition(nested);
    if (fromNested) return fromNested;
  }
  const coordinates = Array.isArray(value.coordinates) ? value.coordinates : undefined;
  const latitude = Number(value.latitude ?? value.lat ?? (coordinates ? coordinates[1] : NaN));
  const longitude = Number(
    value.longitude ?? value.lon ?? value.lng ?? (coordinates ? coordinates[0] : NaN),
  );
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

function distanceMeters(first?: MapPosition, second?: MapPosition): number | undefined {
  if (!first || !second) return undefined;
  const radians = (value: number) => (value * Math.PI) / 180;
  const latitudeDelta = radians(second.latitude - first.latitude);
  const longitudeDelta = radians(second.longitude - first.longitude);
  const a =
    Math.sin(latitudeDelta / 2) ** 2 +
    Math.cos(radians(first.latitude)) *
      Math.cos(radians(second.latitude)) *
      Math.sin(longitudeDelta / 2) ** 2;
  return 6_371_008.8 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function formatDistance(distance?: number): string {
  if (distance === undefined) return "—";
  if (distance < 1000) return `${Math.round(distance)} m`;
  return `${(distance / 1000).toFixed(1)} km`;
}

function locationString(name: string, position?: MapPosition): string {
  if (!position) return name;
  return `${name} (${position.latitude.toFixed(5)}, ${position.longitude.toFixed(5)})`;
}

function readLocations(signal: SignalRecord, locale: Locale): {
  stated: SignalMapPin;
  cell: CellSector;
  device: SignalMapPin;
} {
  const payload = isRecord(signal.payload) ? signal.payload : {};
  const callMetadata = isRecord(signal.call_metadata) ? signal.call_metadata : {};
  const cell = isRecord(signal.cell_site)
    ? signal.cell_site
    : isRecord(callMetadata.cell_site)
      ? callMetadata.cell_site
      : isRecord(payload.cell_site)
        ? payload.cell_site
        : {};
  const statedValue =
    payload.stated_place ?? payload.reported_place ?? payload.location ?? payload.position;
  const statedObject = isRecord(statedValue) ? statedValue : {};
  const statedPosition =
    asPosition(statedValue) ??
    asPosition(payload.stated_place_position) ??
    asPosition(signal.stated_place_position);
  const statedName =
    asText(statedObject.name) ??
    asText(statedObject.address) ??
    asText(payload.stated_place_name) ??
    asText(payload.place_name) ??
    (typeof statedValue === "string" ? statedValue : undefined) ??
    translate(locale, "detail.location.unknown");

  const cellPosition =
    asPosition(cell) ??
    asPosition(callMetadata.cell_position) ??
    asPosition(payload.cell_position);
  const cellId =
    asText(cell.cell_id) ??
    asText(callMetadata.cell_id) ??
    asText(payload.cell_id) ??
    translate(locale, "detail.location.cell");
  const deviceValue =
    payload.device_position ??
    payload.aml_position ??
    signal.device_position ??
    signal.aml_position ??
    callMetadata.aml_position;
  const devicePosition = asPosition(deviceValue);
  const azimuth = Number(cell.azimuth ?? callMetadata.azimuth ?? payload.azimuth);
  const beamwidth = Number(cell.beamwidth ?? callMetadata.beamwidth ?? payload.beamwidth);
  const radiusMeters = Number(
    cell.radius_m ?? cell.radius ?? callMetadata.radius_m ?? payload.radius_m,
  );

  return {
    stated: { label: statedName, position: statedPosition },
    cell: {
      cellId,
      position: cellPosition,
      ...(Number.isFinite(azimuth) ? { azimuth } : {}),
      ...(Number.isFinite(beamwidth) ? { beamwidth } : {}),
      ...(Number.isFinite(radiusMeters) ? { radiusMeters } : {}),
    },
    device: {
      label: translate(locale, "detail.location.device"),
      position: devicePosition,
    },
  };
}

function evidenceFor(signal: SignalRecord, fallback: string[], locale: Locale): EvidenceReason[] {
  const scoreEvent = isRecord(signal.score_event) ? signal.score_event : {};
  const source = Array.isArray(scoreEvent.reasons)
    ? scoreEvent.reasons
    : Array.isArray(signal.reasons)
      ? signal.reasons
      : Array.isArray(signal.scoring_evidence)
        ? signal.scoring_evidence
        : fallback;
  return source.map((reason) => {
    if (typeof reason === "string") return { message: reason };
    if (!isRecord(reason)) return { message: translate(locale, "detail.evidence.generic") };
    const message =
      asText(reason.message) ??
      asText(reason.reason) ??
      asText(reason.feature) ??
      translate(locale, "detail.evidence.generic");
    const rawPoints = reason.contribution_points ?? reason.points;
    const points = typeof rawPoints === "number" && Number.isFinite(rawPoints) ? rawPoints : undefined;
    return { message, points };
  });
}

function transcriptEntries(signal: SignalRecord): TranscriptEntry[] {
  if (Array.isArray(signal.transcript_log)) {
    return signal.transcript_log.flatMap((entry) => {
      if (!isRecord(entry)) return [];
      const text = asText(entry.text ?? entry.transcript);
      return text
        ? [{
            text,
            language: asText(entry.language),
            created_at: asText(entry.created_at),
          }]
        : [];
    });
  }
  const transcript = asText(signal.transcript);
  return transcript ? [{ text: transcript, language: asText(signal.language) }] : [];
}

function missingEvidence(signal: SignalRecord): string[] {
  const scoreEvent = isRecord(signal.score_event) ? signal.score_event : {};
  const groups = scoreEvent.missing_groups ?? signal.missing_groups;
  return Array.isArray(groups) ? groups.map(String) : [];
}

function updateDecision(
  current: { items: SignalRecord[]; count: number } | undefined,
  signalId: string,
  decision: unknown,
) {
  if (!current) return current;
  return {
    ...current,
    items: current.items.map((signal) =>
      signal.signal_id === signalId ? { ...signal, decision } : signal,
    ),
  };
}

function groupLabel(group: string, locale: Locale): string {
  const keys: Record<string, TranslationKey> = {
    location_consistency: "detail.group.location_consistency",
    voice_consistency: "detail.group.voice_consistency",
    device_integrity: "detail.group.device_integrity",
    behaviour: "detail.group.behaviour",
    place: "detail.group.place",
  };
  return translate(locale, keys[group] ?? "detail.group.unknown");
}

export function SignalDetailScreen({ item, locale, api, onBack }: SignalDetailScreenProps) {
  const queryClient = useQueryClient();
  const [reason, setReason] = useState("");
  const [decisionMessage, setDecisionMessage] = useState("");
  const [decisionError, setDecisionError] = useState("");
  const signalId = item.signal.signal_id;

  const questionQuery = useQuery({
    queryKey: ["signal-question", signalId, locale],
    queryFn: ({ signal }) => api.getSignalQuestion(signalId, locale, signal),
    retry: false,
    staleTime: 5 * 60_000,
  });
  const evidence = useMemo(
    () => evidenceFor(item.signal, item.reasons, locale),
    [item.signal, item.reasons, locale],
  );
  const locations = useMemo(() => readLocations(item.signal, locale), [item.signal, locale]);
  const mapPins = useMemo(() => ({
    statedPlace: {
      ...locations.stated,
      label: translate(locale, "detail.map.statedPlace"),
    },
    cellSector: {
      ...locations.cell,
      cellId: `${translate(locale, "detail.map.cellSector")} · ${locations.cell.cellId}`,
    },
    devicePosition: {
      ...locations.device,
      label: translate(locale, "detail.map.devicePosition"),
    },
  }), [locations, locale]);
  const transcript = useMemo(() => transcriptEntries(item.signal), [item.signal]);
  const missing = useMemo(() => missingEvidence(item.signal), [item.signal]);
  const maxContribution = Math.max(1, ...evidence.map((entry) => Math.abs(entry.points ?? 0)));
  const mutation = useMutation({
    mutationFn: (submission: DecisionSubmission) => api.submitDecision(signalId, submission),
    onMutate: async (submission) => {
      await queryClient.cancelQueries({ queryKey: SIGNALS_QUERY_KEY });
      const current = queryClient.getQueryData<{ items: SignalRecord[]; count: number }>(
        SIGNALS_QUERY_KEY,
      );
      const previous = current?.items.find((signal) => signal.signal_id === signalId)?.decision;
      queryClient.setQueryData(
        SIGNALS_QUERY_KEY,
        updateDecision(current, signalId, {
          outcome: submission.outcome,
          reason: submission.reason,
          pending: true,
        }),
      );
      setDecisionError("");
      setDecisionMessage(translate(locale, "detail.decision.saving"));
      return { previous };
    },
    onError: (_error, _submission, context) => {
      const current = queryClient.getQueryData<{ items: SignalRecord[]; count: number }>(
        SIGNALS_QUERY_KEY,
      );
      queryClient.setQueryData(
        SIGNALS_QUERY_KEY,
        updateDecision(current, signalId, context?.previous),
      );
      setDecisionMessage("");
      setDecisionError(translate(locale, "detail.decision.failed"));
    },
    onSuccess: (receipt) => {
      const current = queryClient.getQueryData<{ items: SignalRecord[]; count: number }>(
        SIGNALS_QUERY_KEY,
      );
      queryClient.setQueryData(
        SIGNALS_QUERY_KEY,
        updateDecision(current, signalId, {
          outcome: receipt.outcome,
          decision_id: receipt.decision_id,
          pending: false,
        }),
      );
      setDecisionMessage(translate(locale, "detail.decision.saved"));
      setDecisionError("");
    },
  });

  useEffect(() => {
    const shortcuts = new Map(
      actionDefinitions.map(({ outcome, shortcut }) => [shortcut.toLowerCase(), outcome]),
    );
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.altKey || event.ctrlKey || event.metaKey || event.repeat) return;
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        target.closest("input, textarea, select, [contenteditable='true']")
      ) {
        return;
      }
      const outcome = shortcuts.get(event.key.toLowerCase());
      if (!outcome || mutation.isPending) return;
      event.preventDefault();
      const trimmedReason = reason.trim();
      mutation.mutate({
        outcome,
        ...(trimmedReason ? { reason: trimmedReason } : {}),
      });
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [locale, mutation.isPending, mutation.mutate, reason]);

  const devicePositionDistance = formatDistance(
    distanceMeters(locations.device.position, locations.cell.position),
  );
  const statedPlaceDistance = formatDistance(
    distanceMeters(locations.stated.position, locations.cell.position),
  );
  const existingDecision = isRecord(item.signal.decision) ? item.signal.decision : undefined;
  const statusLabel = existingDecision
    ? translate(
        locale,
        existingDecision.pending ? "detail.decision.saving" : "detail.decision.saved",
      )
    : "";
  const savedOutcome = actionDefinitions.find(
    ({ outcome }) => outcome === existingDecision?.outcome,
  );

  return (
    <main className="detail-screen" id="main-content">
      <header className="detail-header">
        <Button
          aria-label={translate(locale, "detail.back")}
          className="detail-back"
          onClick={onBack}
          type="button"
          variant="outline"
        >
          <ArrowLeft aria-hidden="true" size={18} />
          {translate(locale, "detail.back")}
        </Button>
        <div className="detail-header__title">
          <p className="detail-eyebrow">{translate(locale, "detail.eyebrow")}</p>
          <h1>{item.category}</h1>
          <p className="detail-header__id">{signalId}</p>
        </div>
        <div className="detail-header__status">
          {item.topPriority && (
            <span className="detail-status detail-status--priority">
              <ShieldAlert aria-hidden="true" size={16} />
              {translate(locale, "queue.topPriority")}
            </span>
          )}
          {statusLabel && (
            <span className="detail-status">
              {statusLabel}
              {savedOutcome ? ` · ${translate(locale, savedOutcome.label)}` : ""}
            </span>
          )}
        </div>
      </header>

      <div className="detail-layout">
        <section aria-labelledby="detail-map-heading" className="detail-panel detail-map-panel">
          <div className="detail-panel__heading">
            <MapPin aria-hidden="true" size={18} />
            <h2 id="detail-map-heading">{translate(locale, "detail.map.title")}</h2>
          </div>
          <div
            aria-label={translate(locale, "detail.map.region")}
            className="detail-map-region"
            role="region"
          >
            <Suspense
              fallback={
                <p className="signal-map__fallback">
                  {translate(locale, "detail.map.loading")}
                </p>
              }
            >
              <SignalMap
                labels={{
                  mapUnavailable: translate(locale, "detail.map.unavailable"),
                }}
                statedPlace={mapPins.statedPlace}
                cellSector={mapPins.cellSector}
                devicePosition={mapPins.devicePosition}
              />
            </Suspense>
          </div>
          <ul
            aria-label={translate(locale, "detail.map.textAlternative")}
            className="map-location-list"
          >
            <li>
              <span className="map-location-list__marker map-location-list__marker--place" aria-hidden="true" />
              <span>
                <strong>{translate(locale, "detail.map.statedPlace")}</strong>
                <span>{locationString(locations.stated.label, locations.stated.position)}</span>
                <small>
                  {translate(locale, "detail.map.distanceToCell", { distance: statedPlaceDistance })}
                </small>
              </span>
            </li>
            <li>
              <span className="map-location-list__marker map-location-list__marker--cell" aria-hidden="true" />
              <span>
                <strong>{translate(locale, "detail.map.cellSector")}</strong>
                <span>
                  {locations.cell.cellId}
                  {locations.cell.position
                    ? ` (${locations.cell.position.latitude.toFixed(5)}, ${locations.cell.position.longitude.toFixed(5)})`
                    : ""}
                </span>
                <small>
                  {locations.cell.azimuth !== undefined &&
                  locations.cell.beamwidth !== undefined &&
                  locations.cell.radiusMeters !== undefined
                    ? translate(locale, "detail.map.sectorOrigin")
                    : translate(locale, "detail.map.sectorNotMapped")}
                </small>
              </span>
            </li>
            <li>
              <span className="map-location-list__marker map-location-list__marker--device" aria-hidden="true" />
              <span>
                <strong>{translate(locale, "detail.map.devicePosition")}</strong>
                <span>{locationString(locations.device.label, locations.device.position)}</span>
                <small>
                  {translate(locale, "detail.map.distanceToCell", { distance: devicePositionDistance })}
                </small>
              </span>
            </li>
          </ul>
        </section>

        <section aria-labelledby="detail-transcript-heading" className="detail-panel">
          <div className="detail-panel__heading">
            <AudioLines aria-hidden="true" size={18} />
            <h2 id="detail-transcript-heading">{translate(locale, "detail.transcript.title")}</h2>
            <span className="detail-live-tag">{translate(locale, "queue.live")}</span>
          </div>
          <div
            aria-label={translate(locale, "detail.transcript.logLabel")}
            aria-live="polite"
            aria-atomic="false"
            aria-relevant="additions text"
            className="transcript-log"
            role="log"
          >
            {transcript.length ? (
              transcript.map((entry, index) => (
                <p key={`${entry.created_at ?? "transcript"}-${index}`}>
                  <span>{entry.text}</span>
                  {entry.language && (
                    <small>{translate(locale, entry.language.toLowerCase().startsWith("bg")
                      ? "queue.bulgarian"
                      : "queue.english")}</small>
                  )}
                </p>
              ))
            ) : (
              <p className="transcript-log__empty">{translate(locale, "detail.transcript.waiting")}</p>
            )}
          </div>
        </section>

        <section aria-labelledby="detail-evidence-heading" className="detail-panel">
          <div className="detail-panel__heading">
            <Check aria-hidden="true" size={18} />
            <h2 id="detail-evidence-heading">{translate(locale, "detail.evidence.title")}</h2>
          </div>
          {evidence.length ? (
            <ul aria-label={translate(locale, "detail.evidence.list")} className="evidence-list">
              {evidence.map((entry, index) => {
                const width = entry.points === undefined
                  ? 0
                  : Math.max(3, (Math.abs(entry.points) / maxContribution) * 100);
                const pointLabel = entry.points === undefined
                  ? translate(locale, "detail.evidence.pending")
                  : `${entry.points > 0 ? "+" : ""}${entry.points.toFixed(0)} ${translate(locale, "detail.evidence.points")}`;
                return (
                  <li className="evidence-item" key={`${index}-${entry.message}`}>
                    <div className="evidence-item__text">
                      <strong>{pointLabel}: {entry.message}</strong>
                    </div>
                    <div aria-hidden="true" className="evidence-bar">
                      <span
                        className={entry.points !== undefined && entry.points < 0
                          ? "evidence-bar__fill evidence-bar__fill--negative"
                          : "evidence-bar__fill"}
                        style={{ width: `${width}%` }}
                      />
                    </div>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="detail-muted">{translate(locale, "detail.evidence.none")}</p>
          )}
          <div className="missing-evidence">
            <h3>
              <TriangleAlert aria-hidden="true" size={16} />
              {translate(locale, "detail.missing.title")}
            </h3>
            {missing.length ? (
              <ul>
                {missing.map((group) => <li key={group}>{groupLabel(group, locale)}</li>)}
              </ul>
            ) : (
              <p>{translate(locale, "detail.missing.none")}</p>
            )}
          </div>
        </section>

        <section aria-labelledby="detail-review-heading" className="detail-panel detail-review-panel">
          <div className="detail-panel__heading">
            <Clock3 aria-hidden="true" size={18} />
            <h2 id="detail-review-heading">{translate(locale, "detail.review.title")}</h2>
          </div>
          <div className="verification-question" aria-live="polite">
            <h3>{translate(locale, "detail.question.title")}</h3>
            {questionQuery.isLoading ? (
              <p>{translate(locale, "detail.question.loading")}</p>
            ) : questionQuery.data ? (
              <p>{questionQuery.data.question}</p>
            ) : (
              <p>{translate(locale, "detail.question.unavailable")}</p>
            )}
          </div>

          <label className="decision-reason-label" htmlFor="decision-reason">
            {translate(locale, "detail.reason.label")}
            <span>{translate(locale, "detail.reason.optional")}</span>
          </label>
          <textarea
            id="decision-reason"
            maxLength={1000}
            onChange={(event) => setReason(event.target.value)}
            placeholder={translate(locale, "detail.reason.placeholder")}
            rows={3}
            value={reason}
          />

          <p className="decision-shortcuts" id="decision-shortcut-help">
            {translate(locale, "detail.shortcuts")}
            {" "}
            {actionDefinitions.map(({ outcome, shortcut }, index) => (
              <span key={outcome}>
                {index > 0 ? " · " : ""}
                <kbd>{shortcut}</kbd> {translate(locale, actionDefinitions[index].label)}
              </span>
            ))}
          </p>
          <div aria-describedby="decision-shortcut-help" className="decision-actions">
            {actionDefinitions.map(({ outcome, label, shortcut, variant }) => (
              <Button
                aria-keyshortcuts={shortcut}
                disabled={mutation.isPending}
                key={outcome}
                onClick={() => {
                  const trimmedReason = reason.trim();
                  mutation.mutate({
                    outcome,
                    ...(trimmedReason ? { reason: trimmedReason } : {}),
                  });
                }}
                type="button"
                variant={variant}
              >
                {translate(locale, label)}
              </Button>
            ))}
          </div>
          <p aria-live="polite" className="decision-feedback" role="status">
            {decisionMessage}
          </p>
          {decisionError && <p className="decision-error" role="alert">{decisionError}</p>}
        </section>
      </div>
    </main>
  );
}
