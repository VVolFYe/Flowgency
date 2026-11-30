"use client";

/**
 * Statistics page. The first option is the last run recorded from
 * Live Simulation (GET /api/analytics/runs/latest); the others are the
 * committed files in frontend/public/analytics/, rendered by kind.
 */

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import {
  isAnalyticsDocument,
  isAnalyticsIndex,
  isRecordedRun,
  isRecordedRunPair,
  type AnalyticsDocument,
  type AnalyticsIndexEntry,
  type RecordedRun,
  type RecordedRunPair,
} from "@/lib/contracts";
import { RecordedRunStatistics } from "./recorded-run-sections";
import { Notice } from "./section";
import { SimulationStatistics } from "./simulation-sections";
import { VisionStatistics } from "./vision-sections";
import "./statistics.css";

/** Cannot collide with an analytics id, which matches [A-Za-z0-9_.-]+. */
const LAST_RUN = "run:latest";
const NO_RUN_MESSAGE = "No simulation recorded yet - run one from Live Simulation";

type Load<T> = { status: "loading" } | { status: "error"; message: string } | { status: "ready"; value: T };
type LastRun = Load<{ run: RecordedRun; pair: RecordedRunPair | null }> | { status: "empty" };

function errorMessage(reason: unknown, what: string) {
  if (reason instanceof ApiError && reason.status === 404) return `Demo data unavailable: ${what} is missing.`;
  return reason instanceof Error ? reason.message : "Unknown error";
}

async function fetchLastRun(signal: AbortSignal) {
  const run = await api.latestRun(signal);
  if (!isRecordedRun(run)) throw new Error("GET /api/analytics/runs/latest does not match the recorded run contract");
  let pair: RecordedRunPair | null = null;
  try {
    const value = await api.latestRunPair(run.run.scenario_id, signal);
    if (isRecordedRunPair(value)) pair = value;
  } catch (reason) {
    if (signal.aborted) throw reason;
    // The comparison is optional; the last run is still shown without it.
  }
  return { run, pair };
}

export function StatisticsView() {
  const workspace = usePathname().startsWith("/analyst") ? "Analyst" : "Operator";
  const [refreshKey, setRefreshKey] = useState(0);
  const [index, setIndex] = useState<Load<AnalyticsIndexEntry[]>>({ status: "loading" });
  const [selectedId, setSelectedId] = useState<string>(LAST_RUN);
  const [lastRun, setLastRun] = useState<LastRun>({ status: "loading" });
  const [dataset, setDataset] = useState<Load<AnalyticsDocument> | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.analyticsIndex(controller.signal)
      .then((value) => {
        if (!isAnalyticsIndex(value)) throw new Error("/analytics/index.json does not match the analytics index contract");
        setIndex({ status: "ready", value });
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setIndex({ status: "error", message: errorMessage(reason, "/analytics/index.json") });
      });
    return () => controller.abort();
  }, [refreshKey]);

  useEffect(() => {
    if (selectedId !== LAST_RUN) return;
    const controller = new AbortController();
    fetchLastRun(controller.signal)
      .then((value) => setLastRun({ status: "ready", value }))
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        // 404: nothing recorded; 503: the database file does not exist yet (the first run creates it).
        if (reason instanceof ApiError && (reason.status === 404 || reason.status === 503)) setLastRun({ status: "empty" });
        else setLastRun({ status: "error", message: reason instanceof Error ? reason.message : "Unknown error" });
      });
    return () => controller.abort();
  }, [selectedId, refreshKey]);

  const entry = index.status === "ready" ? index.value.find((item) => item.id === selectedId) ?? null : null;

  useEffect(() => {
    if (!entry) return;
    const controller = new AbortController();
    api.analyticsFile(entry.file, controller.signal)
      .then((value) => {
        if (!isAnalyticsDocument(value, entry.kind)) throw new Error(`${entry.id} does not match the ${entry.kind} analytics contract`);
        setDataset({ status: "ready", value });
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setDataset({ status: "error", message: errorMessage(reason, `“${entry.label}”`) });
      });
    return () => controller.abort();
  }, [entry]);

  function select(id: string) {
    if (id === LAST_RUN) setLastRun({ status: "loading" });
    else setDataset({ status: "loading" });
    setSelectedId(id);
  }

  function refresh() {
    if (selectedId === LAST_RUN) setLastRun({ status: "loading" });
    else setDataset({ status: "loading" });
    setRefreshKey((key) => key + 1);
  }

  const datasetCount = index.status === "ready" ? index.value.length : null;

  return (
    <div className="statistics-page stats-scope">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">{workspace} statistics</p>
          <h1 className="mt-2 text-4xl font-semibold tracking-[-.045em] text-[#fff4eb]">Statistics</h1>
          <p className="mt-2 max-w-3xl text-sm leading-6 text-[#dccdc0]">
            The last run recorded from Live Simulation, plus recorded results committed with the project: SUMO fixed-vs-adaptive simulations and camera gate counts. Unknown values are shown as —.
          </p>
        </div>
      </header>

      <div className="stats-panel mt-6 flex flex-wrap items-center gap-3 px-4 py-3 sm:px-5">
        <label htmlFor="statistics-dataset" className="stats-field-label">Dataset</label>
        <select
          id="statistics-dataset"
          value={selectedId}
          onChange={(event) => select(event.target.value)}
          className="stats-select min-w-0 flex-1 sm:max-w-md sm:flex-none"
        >
          <option value={LAST_RUN}>Last simulation</option>
          {index.status === "ready" && (["simulation", "vision"] as const).map((kind) => {
            const options = index.value.filter((item) => item.kind === kind);
            return options.length === 0 ? null : (
              <optgroup key={kind} label={kind === "simulation" ? "Simulation (SUMO)" : "Vision (camera)"}>
                {options.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </optgroup>
            );
          })}
        </select>
        <button type="button" onClick={refresh} className="stats-button">Refresh</button>
        <p className="w-full text-xs text-[#b8a393] sm:ml-auto sm:w-auto" aria-live="polite">
          {index.status === "loading" && <span role="status">Loading statistics index…</span>}
          {index.status === "ready" && datasetCount !== null && datasetCount > 0 && `${datasetCount} analytics ${datasetCount === 1 ? "file" : "files"} available`}
          {index.status === "ready" && datasetCount === 0 && "No analytics files"}
          {index.status === "error" && "Analytics files unavailable"}
        </p>
      </div>

      <div className="mt-4 flex flex-col gap-4">
        {index.status === "error" && (
          <Notice tone="warning" role="status">Analytics files unavailable: {index.message}</Notice>
        )}
        {index.status === "ready" && index.value.length === 0 && (
          <Notice tone="info">Demo data unavailable: no analytics files are published (see frontend/public/analytics/README.md).</Notice>
        )}

        {selectedId === LAST_RUN && (
          <>
            {lastRun.status === "loading" && <Notice tone="loading" role="status">Loading the last simulation…</Notice>}
            {lastRun.status === "empty" && <Notice tone="info">{NO_RUN_MESSAGE}</Notice>}
            {lastRun.status === "error" && <Notice tone="error" role="alert">Could not load the last simulation: {lastRun.message}</Notice>}
            {lastRun.status === "ready" && <RecordedRunStatistics run={lastRun.value.run} pair={lastRun.value.pair} />}
          </>
        )}

        {selectedId !== LAST_RUN && !entry && index.status !== "loading" && (
          <Notice tone="error" role="alert">This dataset is no longer available. Choose another one.</Notice>
        )}
        {selectedId !== LAST_RUN && entry && (
          <>
            {dataset?.status === "loading" && <Notice tone="loading" role="status">Loading {entry?.label ?? "dataset"}…</Notice>}
            {dataset?.status === "error" && <Notice tone="error" role="alert">Could not load {entry?.label ?? "dataset"}: {dataset.message}</Notice>}
            {dataset?.status === "ready" && (dataset.value.kind === "simulation"
              ? <SimulationStatistics data={dataset.value} />
              : <VisionStatistics data={dataset.value} />)}
          </>
        )}
      </div>
    </div>
  );
}
