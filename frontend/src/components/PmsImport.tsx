// Process Map Studio step file: "Import steps from Process Map Studio" (choose file → preview →
// confirm), the step reference panel, and the judgment-step flag. Optional: hand-typed steps keep
// working exactly as before.
import { useState } from "react";
import { api } from "../services/api";
import type { JudgmentFlag, PmsImportReport, PmsStepRef } from "../types";

const TOTAL_LABELS: Record<string, string> = {
  processes_created: "process(es) to create",
  steps_added: "step(s) to add",
  steps_renamed: "step(s) to rename",
  steps_updated: "step(s) with updated details",
  steps_reordered: "step(s) to re-number",
  steps_not_in_latest_map: "step(s) no longer in the map",
  steps_back_in_map: "step(s) back in the map",
};

function List({ title, items, tone }: { title: string; items: string[]; tone: string }) {
  if (!items.length) return null;
  return (
    <div className={`rounded-md border px-3 py-2 text-xs ${tone}`}>
      <div className="font-semibold">{title}</div>
      <ul className="mt-1 list-inside list-disc space-y-0.5">
        {items.map((s) => <li key={s}>{s}</li>)}
      </ul>
    </div>
  );
}

/** Button + preview dialog. Calls onImported with the process names in the file after a confirm. */
export function PmsStepImport({ engagementId, onImported }: {
  engagementId: string | null;
  onImported: (processNames: string[]) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [report, setReport] = useState<PmsImportReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function close() {
    setFile(null);
    setReport(null);
    setError("");
  }

  async function choose(f: File) {
    if (!engagementId) return;
    setFile(f);
    setReport(null);
    setError("");
    setBusy(true);
    try {
      setReport(await api.importPmsSteps(engagementId, f, false));
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (!engagementId || !file) return;
    setBusy(true);
    setError("");
    try {
      const r = await api.importPmsSteps(engagementId, file, true);
      close();
      onImported(r.processes.map((p) => p.name));
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setBusy(false);
    }
  }

  const open = !!file;
  const totals = report ? Object.entries(report.totals).filter(([, n]) => n > 0) : [];

  return (
    <>
      <label
        title="Read the step file Process Map Studio writes (Exports → AI Org Advisory Workbench step file). You see a preview before anything changes."
        className={`cursor-pointer rounded-full border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50 ${!engagementId ? "pointer-events-none opacity-40" : ""}`}
      >
        ⇪ Import steps from Process Map Studio
        <input
          type="file"
          accept=".csv,text/csv"
          className="hidden"
          disabled={!engagementId || busy}
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (f) choose(f);
          }}
        />
      </label>

      {open && (
        <div className="fixed inset-0 z-50 flex items-start justify-center overflow-auto bg-slate-900/40 p-6">
          <div className="w-full max-w-2xl rounded-xl bg-white p-5 shadow-xl">
            <div className="flex items-start justify-between gap-4">
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Import steps from Process Map Studio</div>
                <h3 className="mt-0.5 text-lg font-semibold text-slate-900">{file?.name}</h3>
              </div>
              <button onClick={close} className="text-xl leading-none text-slate-400 hover:text-slate-700">×</button>
            </div>

            {busy && !report && <p className="mt-4 text-sm text-slate-500">Reading the file…</p>}
            {error && (
              <div className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
                <b>This file cannot be imported.</b> {error}
              </div>
            )}

            {report && (
              <div className="mt-4 space-y-3">
                <p className="text-xs text-slate-500">
                  Preview only — nothing has changed yet. {report.rows_read} step row(s) read
                  {report.file_keys.length ? <> from engagement <b className="font-mono">{report.file_keys.join(", ")}</b></> : null}.
                  One process per stage; steps are matched by their S-nn code, so tasks already mapped
                  to a step stay mapped.
                </p>
                <List title="Please check" items={report.flags} tone="border-amber-300 bg-amber-50 text-amber-900" />
                <List title="Rows skipped" items={report.skipped} tone="border-red-200 bg-red-50 text-red-800" />

                {report.changed ? (
                  <div className="flex flex-wrap gap-1.5">
                    {totals.map(([k, n]) => (
                      <span key={k} className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-medium text-slate-700">
                        <b className="tabular-nums">{n}</b> {TOTAL_LABELS[k] ?? k}
                      </span>
                    ))}
                  </div>
                ) : (
                  <div className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
                    Everything in this file is already here — importing it changes nothing.
                  </div>
                )}

                <div className="max-h-72 overflow-auto rounded-md border border-slate-200">
                  <table className="w-full text-xs">
                    <thead className="sticky top-0 bg-slate-50">
                      <tr className="text-left uppercase text-slate-500">
                        <th className="px-3 py-1.5">Stage</th>
                        <th>Process</th>
                        <th className="text-right">Steps</th>
                        <th className="px-3">What happens</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.processes.map((p) => (
                        <tr key={p.name} className="border-t border-slate-100 align-top">
                          <td className="px-3 py-1.5 tabular-nums text-slate-500">{p.stage_order}</td>
                          <td className="font-medium text-slate-800">{p.name}</td>
                          <td className="text-right tabular-nums">{p.steps}</td>
                          <td className="px-3 text-slate-600">
                            {p.action === "create" ? "New process" : p.changes.length ? "" : "No change"}
                            {p.changes.filter((c) => !c.startsWith("Create process")).map((c) => <div key={c}>{c}</div>)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <List title="Steps no longer in the file (kept, marked “not in the latest map”)" items={report.stale} tone="border-slate-200 bg-slate-50 text-slate-700" />
                <List title="Notes" items={report.notes} tone="border-slate-200 bg-white text-slate-500" />
                <p className="text-[11px] text-slate-400">
                  Lane role, kind and “rule or judgment” are shown on each step for reference. They never
                  change task scoring.
                </p>
                <div className="flex gap-2">
                  <button
                    onClick={confirm}
                    disabled={busy || !report.changed}
                    className="rounded-lg bg-slate-800 px-4 py-2 text-sm font-semibold text-white disabled:opacity-40"
                  >
                    {busy ? "Importing…" : "Confirm import"}
                  </button>
                  <button onClick={close} className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-600">
                    {report.changed ? "Cancel" : "Close"}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </>
  );
}

/** Small chips shown in a step column header. */
export function PmsStepChips({ ref_ }: { ref_?: PmsStepRef | null }) {
  if (!ref_) return null;
  return (
    <>
      {!ref_.in_latest_map && (
        <span title="This step was in an earlier Process Map Studio file but not in the latest one. It is kept, with its tasks." className="whitespace-nowrap rounded bg-slate-200 px-1 py-0.5 text-[9px] font-semibold text-slate-500">not in latest map</span>
      )}
      {ref_.judgment_reason && (
        <span title={ref_.judgment_reason} className="whitespace-nowrap rounded bg-violet-100 px-1 py-0.5 text-[9px] font-semibold text-violet-800">judgment</span>
      )}
    </>
  );
}

/** The step's reference details, in the step inspector. */
export function PmsStepDetails({ ref_ }: { ref_?: PmsStepRef | null }) {
  if (!ref_) return null;
  const mins = (n?: number | null) => (n == null ? "—" : `${Number.isInteger(n) ? n : n.toFixed(1)} min`);
  const rows: [string, string][] = [
    ["Kind", ref_.kind ?? "—"],
    ["Lane role", ref_.lane_role ?? "—"],
    ["Compass role", ref_.compass_role ?? "—"],
    ["Phase", ref_.phase ?? "—"],
    ["Work type", ref_.work_type ?? "—"],
    ["Rule or judgment", ref_.rule_or_judgment ?? "—"],
    ["Work / wait", `${mins(ref_.work_min)} / ${mins(ref_.wait_min)}`],
    ["System of record", ref_.system_of_record ?? "—"],
  ];
  return (
    <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
      <div className="flex items-center justify-between">
        <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">From Process Map Studio</div>
        {!ref_.in_latest_map && <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">not in the latest map</span>}
      </div>
      <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[11.5px]">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-slate-400">{k}</dt>
            <dd className="text-slate-700">{v}</dd>
          </div>
        ))}
      </dl>
      {ref_.judgment_reason && <p className="mt-2 text-[11px] leading-snug text-violet-800">{ref_.judgment_reason}.</p>}
      <p className="mt-2 text-[10.5px] leading-snug text-slate-400">Reference only — these never change task scoring.</p>
    </div>
  );
}

// Mirrors backend pms_import_service.judgment_flag EXACTLY (same bands, same words) so a task dragged
// onto a step on screen shows the same flag the server returns on the next reload.
export const JUDGMENT_FLAG_MESSAGE =
  "This step is a judgment step in Process Map Studio: consider augmentation, not automation.";
const AUTOMATION_BANDS = ["H1", "H2"];

export function judgmentFlagFor(stepRef: PmsStepRef | null | undefined, band: string): JudgmentFlag | null {
  if (!AUTOMATION_BANDS.includes(band) || !stepRef?.judgment_reason) return null;
  return { message: JUDGMENT_FLAG_MESSAGE, reason: `${stepRef.judgment_reason}; this task is at ${band} (automation).` };
}

export function JudgmentFlagNote({ flag, compact }: { flag?: JudgmentFlag | null; compact?: boolean }) {
  if (!flag) return null;
  if (compact) {
    return (
      <span title={`${flag.message} ${flag.reason}`} className="cursor-help whitespace-nowrap rounded bg-violet-100 px-1 py-0.5 text-[9.5px] font-bold text-violet-800">
        ◆ judgment
      </span>
    );
  }
  return (
    <div className="rounded-md border border-violet-300 bg-violet-50 px-3 py-2 text-xs leading-snug text-violet-900">
      <b>◆ {flag.message}</b> <span className="text-violet-800">{flag.reason}</span>
    </div>
  );
}
