import { useEffect, useState } from "react";
import { api } from "../services/api";
import type { DeliverableInfo, Scenario } from "../types";
import { Button, Card, Empty, ErrorNote, Spinner } from "../components/ui";
import { SHOW_SIMULATION } from "../config";

const DATASET_TYPES: { type: string; label: string }[] = [
  { type: "PPTX_DIAGNOSTIC", label: "Diagnostic deck (.pptx)" },
  { type: "PPTX_AI_ROADMAP", label: "AI roadmap (.pptx)" },
  { type: "PPTX_WORKFLOW", label: "Finalized workflow (.pptx)" },
  { type: "DOCX_TOM", label: "TOM narrative (.docx)" },
  { type: "XLSX_METRICS", label: "Metrics pack (.xlsx)" },
  // Findings in the shape shared with the other apps (compass-return v1.0) + the same as readable text.
  { type: "COMPASS_RETURN_JSON", label: "Findings return for Compass (.json)" },
  { type: "COMPASS_RETURN_TXT", label: "Findings return — readable text (.txt)" },
];

export default function Deliverables({
  datasetId,
  engagementId,
}: {
  datasetId: string | null;
  engagementId: string | null;
}) {
  const [items, setItems] = useState<DeliverableInfo[]>([]);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [scenarioId, setScenarioId] = useState<string>("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [template, setTemplate] = useState("minimal");

  async function refresh() {
    if (!engagementId) return;
    try {
      setItems((await api.listDeliverables(engagementId)).deliverables);
      if (SHOW_SIMULATION) setScenarios(await api.listScenarios(engagementId));
    } catch (e) {
      setError(String(e));
    }
  }

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [engagementId]);

  async function gen(type: string, opts: { datasetId?: string; scenarioId?: string }) {
    if (!engagementId) return;
    setBusy(type);
    setError("");
    setWarnings([]);
    try {
      const r = await api.generateDeliverable(engagementId, type, { ...opts, template });
      setWarnings(r.warnings ?? []);
      await refresh();
    } catch (e) {
      setError(String((e as Error).message ?? e));
    } finally {
      setBusy("");
    }
  }

  if (!engagementId) {
    return <Empty message="Open a dataset from the Engagements tab to generate deliverables." />;
  }

  return (
    <div className="space-y-5">
      {error && <ErrorNote message={error} />}
      {warnings.length > 0 && (
        <div className="rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <div className="font-semibold">The file was created, but please check before you send it</div>
          <ul className="mt-1 list-inside list-disc space-y-1">
            {warnings.map((w) => <li key={w}>{w}</li>)}
          </ul>
        </div>
      )}

      <Card title="Generate (modern-minimalist template)">
        <p className="mb-3 text-xs text-slate-500">
          Deliverables are built from saved, reviewed data. Unreviewed AI-guessed content is
          automatically excluded and disclosed; every file carries a provenance page.
        </p>
        <label className="mb-3 block text-sm">
          <span className="text-slate-600">Template</span>
          <select
            value={template}
            onChange={(e) => setTemplate(e.target.value)}
            className="ml-2 rounded border border-slate-300 px-2 py-1"
          >
            <option value="minimal">Modern minimalist</option>
            <option value="brand">Brand — SATS (from Settings)</option>
          </select>
        </label>
        <div className="flex flex-wrap gap-2">
          {DATASET_TYPES.map((d) => (
            <Button
              key={d.type}
              onClick={() => gen(d.type, { datasetId: datasetId ?? undefined })}
              disabled={!datasetId || !!busy}
            >
              {busy === d.type ? "Generating…" : d.label}
            </Button>
          ))}
          {SHOW_SIMULATION && (
            <Button onClick={() => gen("PPTX_SCENARIOS", {})} disabled={!!busy}>
              {busy === "PPTX_SCENARIOS" ? "Generating…" : "Scenario comparison (.pptx)"}
            </Button>
          )}
        </div>

        {SHOW_SIMULATION && (
          <div className="mt-4 flex items-center gap-2">
            <select
              value={scenarioId}
              onChange={(e) => setScenarioId(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1 text-sm"
            >
              <option value="">Select scenario…</option>
              {scenarios.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
            <Button
              variant="ghost"
              onClick={() => gen("XLSX_TRANSITION", { scenarioId })}
              disabled={!scenarioId || !!busy}
            >
              Transition register (.xlsx)
            </Button>
          </div>
        )}
      </Card>

      {busy && <Spinner label="Generating deliverable…" />}

      <Card title="Generated deliverables">
        {items.length === 0 ? (
          <Empty message="Nothing generated yet." />
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-left text-xs uppercase text-slate-500">
                <th className="py-2">Type</th>
                <th>Template</th>
                <th>Client-ready</th>
                <th>Blocked</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {items.map((d) => (
                <tr key={d.id} className="border-b border-slate-100">
                  <td className="py-1 font-medium">{d.type}</td>
                  <td>{d.template}</td>
                  <td>
                    {d.provenance_summary
                      ? `${d.provenance_summary.client_ready}/${d.provenance_summary.total}`
                      : "—"}
                  </td>
                  <td className="text-amber-600">
                    {d.provenance_summary?.excluded_unreviewed_model_inferred ?? 0}
                  </td>
                  <td>
                    <button
                      onClick={() =>
                        api
                          .downloadDeliverable(
                            d.id,
                            d.file_path?.split(/[/\\]/).pop() || `${d.type}-${d.id}`,
                          )
                          .catch((e) => setError(String((e as Error).message ?? e)))
                      }
                      className="rounded border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Download
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
