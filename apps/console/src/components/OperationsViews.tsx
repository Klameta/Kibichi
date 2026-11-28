import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  AdminConfigState,
  ConfigSubmission,
  ConsoleIdentity,
  SupervisorOverview,
} from "@kibichi/api-client";
import { translate, type Locale, type TranslationKey } from "@kibichi/i18n";
import type { SignalCluster } from "./SignalMap";

const ClusterMap = lazy(() =>
  import("./SignalMap").then(({ ClusterMap: Component }) => ({ default: Component })),
);

export interface OperationsApi {
  getSupervisorOverview(signal?: AbortSignal): Promise<SupervisorOverview>;
  getAdminConfig(signal?: AbortSignal): Promise<AdminConfigState>;
  submitAdminConfig(
    configuration: ConfigSubmission,
    signal?: AbortSignal,
  ): Promise<{
    version: string;
    previous_version: string | null;
    status: "pending_approval";
    configuration: ConfigSubmission & { version: string };
    evaluation_metrics: Record<string, number> | null;
    submitted_by: string;
  }>;
  approveAdminConfig(
    version: string,
    signal?: AbortSignal,
  ): Promise<{ version: string; status: "active"; approved_by: string }>;
}

interface OperationsViewProps {
  api: OperationsApi;
  locale: Locale;
}

interface AdminViewProps extends OperationsViewProps {
  identity: ConsoleIdentity;
}

const overviewKey = ["supervisor-overview"] as const;
const configKey = ["admin-config"] as const;

function ErrorState({ locale }: { locale: Locale }) {
  return <p className="operations-error" role="alert">{translate(locale, "ops.loadError")}</p>;
}

function LoadingState({ locale }: { locale: Locale }) {
  return <p className="operations-loading" role="status">{translate(locale, "ops.loading")}</p>;
}

function percent(rate: number): string {
  return `${(rate * 100).toFixed(1)}%`;
}

function formatTime(value: string, locale: Locale): string {
  const date = new Date(value);
  return Number.isNaN(date.valueOf())
    ? value
    : date.toLocaleString(locale === "bg" ? "bg-BG" : "en-GB");
}

function LowTrustChart({
  values,
  locale,
}: {
  values: SupervisorOverview["hourly_low_trust"];
  locale: Locale;
}) {
  const barWidth = values.length ? 720 / values.length : 30;
  const maximum = Math.max(0.01, ...values.map((entry) => entry.rate));
  return (
    <figure className="operations-chart">
      <svg
        aria-label={translate(locale, "ops.lowTrustChart")}
        className="operations-chart__svg"
        role="img"
        viewBox="0 0 760 170"
      >
        <line x1="20" x2="740" y1="140" y2="140" />
        {values.map((entry, index) => {
          const height = (entry.rate / maximum) * 112;
          return (
            <rect
              key={entry.hour}
              x={24 + index * barWidth}
              y={140 - height}
              width={Math.max(2, barWidth - 4)}
              height={height}
              rx="2"
            >
              <title>{`${formatTime(entry.hour, locale)}: ${entry.low_trust}/${entry.total} (${percent(entry.rate)})`}</title>
            </rect>
          );
        })}
      </svg>
      <figcaption>{translate(locale, "ops.lowTrustChartCaption")}</figcaption>
    </figure>
  );
}

export function SupervisorView({ api, locale }: OperationsViewProps) {
  const query = useQuery({
    queryKey: overviewKey,
    queryFn: ({ signal }) => api.getSupervisorOverview(signal),
    staleTime: 15_000,
  });

  if (query.isLoading) return <LoadingState locale={locale} />;
  if (query.isError || !query.data) return <ErrorState locale={locale} />;
  const overview = query.data;
  const clusters: SignalCluster[] = overview.clusters;
  const correlatedSignals = overview.clusters.flatMap((cluster) =>
    cluster.signals.map((signal) => ({ cluster, signal })),
  );
  const latestLowTrust = overview.hourly_low_trust.at(-1);
  const windowCount = overview.hourly_low_trust.reduce((total, bucket) => total + bucket.total, 0);
  const windowLowTrust = overview.hourly_low_trust.reduce(
    (total, bucket) => total + bucket.low_trust,
    0,
  );

  return (
    <main className="operations-main" id="main-content">
      <div className="operations-heading">
        <div>
          <p className="operations-eyebrow">{translate(locale, "ops.supervisorEyebrow")}</p>
          <h1>{translate(locale, "ops.supervisorTitle")}</h1>
          <p>{translate(locale, "ops.supervisorDescription")}</p>
        </div>
        <button className="operations-refresh" onClick={() => void query.refetch()} type="button">
          {translate(locale, "ops.refresh")}
        </button>
      </div>

      <section aria-labelledby="ops-cluster-map-heading" className="operations-panel">
        <div className="operations-panel__heading">
          <h2 id="ops-cluster-map-heading">{translate(locale, "ops.clusterMap")}</h2>
          <span>{translate(locale, "ops.windowHours", { hours: overview.window_hours })}</span>
        </div>
        {overview.correlation_sampled && (
          <p className="operations-muted" role="status">
            {translate(locale, "ops.correlationSampled", {
              count: overview.correlation_sample_count,
            })}
          </p>
        )}
        {clusters.length ? (
          <Suspense fallback={<LoadingState locale={locale} />}>
            <ClusterMap
              clusters={clusters}
              labels={{
                map: translate(locale, "ops.clusterMap"),
                mapUnavailable: translate(locale, "ops.mapUnavailable"),
              }}
            />
          </Suspense>
        ) : (
          <p className="operations-empty">{translate(locale, "ops.noClusters")}</p>
        )}
      </section>

      <section aria-labelledby="ops-low-trust-heading" className="operations-panel">
        <div className="operations-panel__heading">
          <h2 id="ops-low-trust-heading">{translate(locale, "ops.lowTrustRate")}</h2>
          <p>
            {translate(locale, "ops.windowSummary", {
              hours: overview.window_hours,
              lowTrust: windowLowTrust,
              total: windowCount,
              rate: percent(windowCount ? windowLowTrust / windowCount : 0),
            })}
          </p>
        </div>
        <LowTrustChart locale={locale} values={overview.hourly_low_trust} />
        <div className="operations-table-wrap">
          <table>
            <caption>{translate(locale, "ops.hourlyRateTable")}</caption>
            <thead>
              <tr>
                <th scope="col">{translate(locale, "ops.hour")}</th>
                <th scope="col">{translate(locale, "ops.lowTrustSignals")}</th>
                <th scope="col">{translate(locale, "ops.allSignals")}</th>
                <th scope="col">{translate(locale, "ops.rate")}</th>
              </tr>
            </thead>
            <tbody>
              {overview.hourly_low_trust.map((bucket) => (
                <tr key={bucket.hour}>
                  <th scope="row">{formatTime(bucket.hour, locale)}</th>
                  <td>{bucket.low_trust}</td>
                  <td>{bucket.total}</td>
                  <td>{percent(bucket.rate)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {latestLowTrust && (
          <p className="operations-muted">
            {translate(locale, "ops.latestHour", {
              hour: formatTime(latestLowTrust.hour, locale),
              rate: percent(latestLowTrust.rate),
            })}
          </p>
        )}
      </section>

      <section aria-labelledby="ops-correlated-heading" className="operations-panel">
        <div className="operations-panel__heading">
          <h2 id="ops-correlated-heading">{translate(locale, "ops.correlatedSignals")}</h2>
          <span>{translate(locale, "ops.clusterCount", { count: clusters.length })}</span>
        </div>
        {correlatedSignals.length ? (
          <div className="operations-table-wrap">
            <table>
              <caption>{translate(locale, "ops.correlatedSignals")}</caption>
              <thead>
                <tr>
                  <th scope="col">{translate(locale, "ops.incident")}</th>
                  <th scope="col">{translate(locale, "ops.cluster")}</th>
                  <th scope="col">{translate(locale, "ops.signalId")}</th>
                  <th scope="col">{translate(locale, "ops.received")}</th>
                  <th scope="col">{translate(locale, "ops.trust")}</th>
                  <th scope="col">{translate(locale, "ops.reportText")}</th>
                </tr>
              </thead>
              <tbody>
                {correlatedSignals.map(({ cluster, signal }) => (
                  <tr key={`${cluster.cluster_id}-${signal.signal_id}`}>
                    <td>{cluster.incident_type}</td>
                    <td>{cluster.cluster_id.slice(0, 8)} · {cluster.count}</td>
                    <td>{signal.signal_id}</td>
                    <td>{formatTime(signal.received_at, locale)}</td>
                    <td>{signal.low_trust
                      ? translate(locale, "ops.lowTrust")
                      : translate(locale, "ops.normalTrust")}</td>
                    <td>{signal.text || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="operations-empty">{translate(locale, "ops.noClusters")}</p>
        )}
      </section>

      <section aria-labelledby="ops-script-heading" className="operations-panel">
        <div className="operations-panel__heading">
          <h2 id="ops-script-heading">{translate(locale, "ops.sameScript")}</h2>
          <span>{translate(locale, "ops.candidateCount", {
            count: overview.same_script_candidates.length,
          })}</span>
        </div>
        <p className="operations-muted">{translate(locale, "ops.sameScriptDisclaimer")}</p>
        {overview.same_script_candidates.length ? (
          <div className="operations-table-wrap">
            <table>
              <caption>{translate(locale, "ops.sameScript")}</caption>
              <thead>
                <tr>
                  <th scope="col">{translate(locale, "ops.candidate")}</th>
                  <th scope="col">{translate(locale, "ops.signalIds")}</th>
                  <th scope="col">{translate(locale, "ops.similarityRule")}</th>
                  <th scope="col">{translate(locale, "ops.sampleText")}</th>
                </tr>
              </thead>
              <tbody>
                {overview.same_script_candidates.map((candidate) => (
                  <tr key={candidate.candidate_id}>
                    <th scope="row">{candidate.count}</th>
                    <td>{candidate.signal_ids.join(", ")}</td>
                    <td>{candidate.similarity_rule}</td>
                    <td>{candidate.sample}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="operations-empty">{translate(locale, "ops.noScriptCandidates")}</p>
        )}
      </section>
    </main>
  );
}

function metricRows(metrics: Record<string, number> | null | undefined) {
  return metrics ? Object.entries(metrics).sort(([first], [second]) => first.localeCompare(second)) : [];
}

export function AdminView({ api, identity, locale }: AdminViewProps) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: configKey,
    queryFn: ({ signal }) => api.getAdminConfig(signal),
  });
  const [draft, setDraft] = useState<ConfigSubmission | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const submitMutation = useMutation({
    mutationFn: (configuration: ConfigSubmission) => api.submitAdminConfig(configuration),
    onSuccess: async () => {
      setNotice(translate(locale, "ops.changeSubmitted"));
      setError("");
      await queryClient.invalidateQueries({ queryKey: configKey });
    },
    onError: () => {
      setError(translate(locale, "ops.changeFailed"));
      setNotice("");
    },
  });
  const approveMutation = useMutation({
    mutationFn: (version: string) => api.approveAdminConfig(version),
    onSuccess: async () => {
      setNotice(translate(locale, "ops.changeApproved"));
      setError("");
      await queryClient.invalidateQueries({ queryKey: configKey });
    },
    onError: () => {
      setError(translate(locale, "ops.approvalFailed"));
      setNotice("");
    },
  });

  useEffect(() => {
    const configuration = query.data?.active.configuration;
    if (!configuration) return;
    setDraft({
      bias: configuration.bias,
      weights: { ...configuration.weights },
      thresholds: { ...configuration.thresholds },
      retention_periods: { ...configuration.retention_periods },
    });
  }, [query.data?.active.version]);

  const pending = query.data?.pending[0];
  const active = query.data?.active.configuration;
  const differences = useMemo(() => {
    if (!active || !pending) return [];
    const oldConfiguration = active;
    const newConfiguration = pending.configuration;
    return [
      ...new Set([...Object.keys(oldConfiguration.weights), ...Object.keys(newConfiguration.weights)]),
    ]
      .sort()
      .map((name) => ({
        name,
        oldValue: oldConfiguration.weights[name],
        newValue: newConfiguration.weights[name],
      }));
  }, [active, pending]);

  if (identity.role !== "admin") {
    return (
      <main className="operations-main">
        <p className="operations-error" role="alert">{translate(locale, "ops.adminDenied")}</p>
      </main>
    );
  }
  if (query.isLoading || !draft) return <LoadingState locale={locale} />;
  if (query.isError || !query.data || !active) return <ErrorState locale={locale} />;

  const changeWeight = (name: string, value: number) => {
    setDraft((current) => current && ({
      ...current,
      weights: { ...current.weights, [name]: value },
    }));
  };
  const previousMetrics =
    pending?.evaluation_metrics ?? query.data.last_evaluation_metrics?.metrics ?? null;

  return (
    <main className="operations-main" id="main-content">
      <div className="operations-heading">
        <div>
          <p className="operations-eyebrow">{translate(locale, "ops.adminEyebrow")}</p>
          <h1>{translate(locale, "ops.adminTitle")}</h1>
          <p>{translate(locale, "ops.adminDescription")}</p>
        </div>
        <button className="operations-refresh" onClick={() => void query.refetch()} type="button">
          {translate(locale, "ops.refresh")}
        </button>
      </div>

      <form
        className="operations-panel config-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (draft) submitMutation.mutate(draft);
        }}
      >
        <div className="operations-panel__heading">
          <h2>{translate(locale, "ops.configEditor")}</h2>
          <span>{translate(locale, "ops.activeVersion", { version: query.data.active.version })}</span>
        </div>
        <label>
          {translate(locale, "ops.bias")}
          <input
            aria-label={translate(locale, "ops.bias")}
            max="100"
            min="-100"
            onChange={(event) => setDraft({ ...draft, bias: Number(event.target.value) })}
            step="0.05"
            type="number"
            value={draft.bias}
          />
        </label>
        <fieldset>
          <legend>{translate(locale, "ops.weights")}</legend>
          <div className="config-grid">
            {Object.entries(draft.weights).map(([name, value]) => (
              <label key={name}>
                {name}
                <input
                  aria-label={translate(locale, "ops.weightFor", { name })}
                  max="100"
                  min="0"
                  onChange={(event) => changeWeight(name, Number(event.target.value))}
                  step="0.05"
                  type="number"
                  value={value}
                />
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset>
          <legend>{translate(locale, "ops.thresholds")}</legend>
          <div className="config-grid">
            <label>
              {translate(locale, "ops.credibleThreshold")}
              <input
                aria-label={translate(locale, "ops.credibleThreshold")}
                max="100"
                min="1"
                onChange={(event) => setDraft({
                  ...draft,
                  thresholds: { ...draft.thresholds, credible: Number(event.target.value) },
                })}
                type="number"
                value={draft.thresholds.credible}
              />
            </label>
            <label>
              {translate(locale, "ops.verificationThreshold")}
              <input
                aria-label={translate(locale, "ops.verificationThreshold")}
                max="99"
                min="0"
                onChange={(event) => setDraft({
                  ...draft,
                  thresholds: {
                    ...draft.thresholds,
                    needs_verification: Number(event.target.value),
                  },
                })}
                type="number"
                value={draft.thresholds.needs_verification}
              />
            </label>
          </div>
        </fieldset>
        <fieldset>
          <legend>{translate(locale, "ops.retentionPeriods")}</legend>
          <div className="config-grid">
            {(
              Object.entries(draft.retention_periods) as Array<
                [keyof ConfigSubmission["retention_periods"], number]
              >
            ).map(([name, value]) => (
              <label key={name}>
                {translate(locale, `ops.retention.${name}` as TranslationKey)}
                <input
                  aria-label={translate(locale, `ops.retention.${name}` as TranslationKey)}
                  max="36500"
                  min="1"
                  onChange={(event) => setDraft({
                    ...draft,
                    retention_periods: {
                      ...draft.retention_periods,
                      [name]: Number(event.target.value),
                    },
                  })}
                  type="number"
                  value={value}
                />
              </label>
            ))}
          </div>
        </fieldset>
        <button className="operations-primary" disabled={submitMutation.isPending || Boolean(pending)} type="submit">
          {pending
            ? translate(locale, "ops.pendingApproval")
            : translate(locale, "ops.stageForApproval")}
        </button>
      </form>

      {notice && <p className="operations-success" role="status">{notice}</p>}
      {error && <p className="operations-error" role="alert">{error}</p>}

      {pending && (
        <section aria-labelledby="ops-review-heading" className="operations-panel">
          <div className="operations-panel__heading">
            <h2 id="ops-review-heading">{translate(locale, "ops.reviewPending")}</h2>
            <span>{translate(locale, "ops.submittedBy", { name: pending.submitted_by ?? "" })}</span>
          </div>
          <p>{translate(locale, "ops.pendingVersion", { version: pending.version })}</p>
          <div className="operations-table-wrap">
            <table>
              <caption>{translate(locale, "ops.weightDiff")}</caption>
              <thead>
                <tr>
                  <th scope="col">{translate(locale, "ops.weightGroup")}</th>
                  <th scope="col">{translate(locale, "ops.oldValue")}</th>
                  <th scope="col">{translate(locale, "ops.newValue")}</th>
                  <th scope="col">{translate(locale, "ops.change")}</th>
                </tr>
              </thead>
              <tbody>
                {differences.map(({ name, oldValue, newValue }) => (
                  <tr key={name}>
                    <th scope="row">{name}</th>
                    <td>{oldValue ?? "—"}</td>
                    <td>{newValue ?? "—"}</td>
                    <td>
                      {oldValue === undefined || newValue === undefined
                        ? "—"
                        : `${newValue - oldValue > 0 ? "+" : ""}${(newValue - oldValue).toFixed(2)}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="operations-metrics">
            <h3>{translate(locale, "ops.lastEvaluationMetrics")}</h3>
            {metricRows(previousMetrics).length ? (
              <dl>
                {metricRows(previousMetrics).map(([name, value]) => (
                  <div key={name}>
                    <dt>{name}</dt>
                    <dd>{value.toFixed(3)}</dd>
                  </div>
                ))}
              </dl>
            ) : (
              <p>{translate(locale, "ops.noEvaluationMetrics")}</p>
            )}
            {query.data.last_evaluation_metrics && (
              <p className="operations-muted">
                {translate(locale, "ops.metricsAsOf", {
                  date: formatTime(query.data.last_evaluation_metrics.created_at, locale),
                })}
              </p>
            )}
          </div>
          {pending.submitted_by === identity.subject ? (
            <p className="operations-warning" role="status">
              {translate(locale, "ops.secondAdminRequired")}
            </p>
          ) : (
            <button
              className="operations-primary"
              disabled={approveMutation.isPending}
              onClick={() => approveMutation.mutate(pending.version)}
              type="button"
            >
              {translate(locale, "ops.approve")}
            </button>
          )}
        </section>
      )}

      <section aria-labelledby="ops-history-heading" className="operations-panel">
        <div className="operations-panel__heading">
          <h2 id="ops-history-heading">{translate(locale, "ops.changeHistory")}</h2>
          <span>{translate(locale, "ops.versionCount", { count: query.data.history.length })}</span>
        </div>
        <div className="operations-table-wrap">
          <table>
            <caption>{translate(locale, "ops.changeHistory")}</caption>
            <thead>
              <tr>
                <th scope="col">{translate(locale, "ops.version")}</th>
                <th scope="col">{translate(locale, "ops.status")}</th>
                <th scope="col">{translate(locale, "ops.submittedByColumn")}</th>
                <th scope="col">{translate(locale, "ops.approvedBy")}</th>
                <th scope="col">{translate(locale, "ops.createdAt")}</th>
                <th scope="col">{translate(locale, "ops.approvedAt")}</th>
                <th scope="col">{translate(locale, "ops.configuration")}</th>
              </tr>
            </thead>
            <tbody>
              {query.data.history.map((version) => (
                <tr key={version.version}>
                  <th scope="row">{version.version}</th>
                  <td>{translate(locale, `ops.status.${version.status}` as TranslationKey)}</td>
                  <td>{version.submitted_by ?? "—"}</td>
                  <td>{version.approved_by ?? "—"}</td>
                  <td>{version.created_at ? formatTime(version.created_at, locale) : "—"}</td>
                  <td>{version.approved_at ? formatTime(version.approved_at, locale) : "—"}</td>
                  <td>
                    <details className="version-details">
                      <summary>{translate(locale, "ops.viewConfiguration")}</summary>
                      <dl>
                        <div><dt>{translate(locale, "ops.bias")}</dt><dd>{version.configuration.bias}</dd></div>
                        {Object.entries(version.configuration.weights).map(([name, value]) => (
                          <div key={name}><dt>{name}</dt><dd>{value}</dd></div>
                        ))}
                        <div>
                          <dt>{translate(locale, "ops.thresholds")}</dt>
                          <dd>
                            {translate(locale, "ops.credibleThreshold")}: {version.configuration.thresholds.credible};
                            {" "}{translate(locale, "ops.verificationThreshold")}: {version.configuration.thresholds.needs_verification}
                          </dd>
                        </div>
                        {Object.entries(version.configuration.retention_periods).map(([name, value]) => (
                          <div key={name}>
                            <dt>{translate(locale, `ops.retention.${name}` as TranslationKey)}</dt>
                            <dd>{value}</dd>
                          </div>
                        ))}
                      </dl>
                    </details>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </main>
  );
}
