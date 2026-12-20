import { useEffect, useState } from "react";
import { Card } from "../components/Card";
import { Button } from "../components/Button";
import { Field } from "../components/Field";
import type { VaaniApiClient } from "../api/client";
import type { CleanupPath, HistoryEntry } from "../api/types";
import "./History.css";

const PATH_LABELS: Record<CleanupPath, string> = {
  llm: "LLM",
  rules: "Rules",
  verbatim: "Verbatim",
  none: "None",
};

const HISTORY_LIMIT = 100;

function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

export interface HistoryProps {
  apiClient: VaaniApiClient;
}

export function History({ apiClient }: HistoryProps) {
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [query, setQuery] = useState("");
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  function load(searchQuery: string) {
    apiClient
      .getHistory({ limit: HISTORY_LIMIT, query: searchQuery || undefined })
      .then((res) => setEntries(res.entries))
      .catch((err) => setError(err instanceof Error ? err.message : "failed to load history"));
  }

  useEffect(() => {
    // Debounced so every keystroke doesn't fire its own request.
    const timer = setTimeout(() => load(query), 300);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiClient, query]);

  async function handleDelete(id: number) {
    setError(null);
    try {
      await apiClient.deleteHistoryEntry(id);
      setEntries((prev) => prev.filter((e) => e.id !== id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed to delete entry");
    }
  }

  async function handleClearAll() {
    if (!window.confirm("Clear all dictation history? This cannot be undone.")) {
      return;
    }
    setError(null);
    try {
      await apiClient.clearHistory();
      setEntries([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed to clear history");
    }
  }

  async function handleCopy(entry: HistoryEntry) {
    await navigator.clipboard.writeText(entry.final_text);
    setCopiedId(entry.id);
    setTimeout(() => setCopiedId((current) => (current === entry.id ? null : current)), 1_500);
  }

  return (
    <div className="vaani-history">
      <Card title="History">
        <div className="vaani-history__toolbar">
          <Field label="Search" htmlFor="history-search">
            <input
              id="history-search"
              type="text"
              placeholder="Search dictations..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </Field>
          <Button variant="danger" onClick={() => void handleClearAll()}>
            Clear all
          </Button>
        </div>

        {error && (
          <p className="vaani-history__error" role="alert">
            {error}
          </p>
        )}

        {entries.length === 0 ? (
          <p className="vaani-history__empty">No history entries.</p>
        ) : (
          <ul className="vaani-history__list">
            {entries.map((entry) => (
              <li key={entry.id} className="vaani-history__item">
                <div className="vaani-history__meta">
                  <span>{formatTimestamp(entry.created_at)}</span>
                  <span>{PATH_LABELS[entry.path]}</span>
                </div>
                <p className="vaani-history__text">{entry.final_text}</p>
                <div className="vaani-history__actions">
                  <Button variant="secondary" onClick={() => void handleCopy(entry)}>
                    {copiedId === entry.id ? "Copied" : "Copy"}
                  </Button>
                  <Button variant="danger" onClick={() => void handleDelete(entry.id)}>
                    Delete
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
