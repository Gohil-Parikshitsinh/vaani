import { useEffect, useState } from "react";
import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { LANGUAGE_NAMES, PATH_LABELS, appName, dayLabel, formatTime } from "./format";
import type { VaaniApiClient } from "../api/client";
import type { HistoryEntry } from "../api/types";
import "./History.css";

const HISTORY_LIMIT = 100;

type LanguageFilter = "" | "en" | "hi" | "gu" | "roman";

const LANGUAGE_FILTERS: Array<{ value: LanguageFilter; label: string }> = [
  { value: "", label: "All" },
  { value: "en", label: "English" },
  { value: "hi", label: "हिन्दी" },
  { value: "gu", label: "ગુજરાતી" },
  { value: "roman", label: "Hinglish" },
];

export interface HistoryProps {
  apiClient: VaaniApiClient;
}

export function History({ apiClient }: HistoryProps) {
  const [entries, setEntries] = useState<HistoryEntry[]>([]);
  const [query, setQuery] = useState("");
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [languageFilter, setLanguageFilter] = useState<LanguageFilter>("");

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

  const visible = languageFilter ? entries.filter((e) => e.language === languageFilter) : entries;
  const groups: Array<{ day: string; items: HistoryEntry[] }> = [];
  for (const entry of visible) {
    const day = dayLabel(entry.created_at);
    const last = groups[groups.length - 1];
    if (last && last.day === day) {
      last.items.push(entry);
    } else {
      groups.push({ day, items: [entry] });
    }
  }

  return (
    <div className="vaani-page vaani-history">
      <header className="vaani-page__header">
        <h1 className="vaani-page__title">History</h1>
        <Button variant="danger" onClick={() => void handleClearAll()} disabled={entries.length === 0}>
          Clear all
        </Button>
      </header>

      <div className="vaani-history__toolbar">
        <label htmlFor="history-search" className="visually-hidden">
          Search
        </label>
        <input
          id="history-search"
          type="search"
          placeholder="Search what you said"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="vaani-history__filters" role="group" aria-label="Language">
          {LANGUAGE_FILTERS.map((f) => (
            <button
              key={f.value}
              type="button"
              className="vaani-filter-chip"
              aria-pressed={languageFilter === f.value}
              onClick={() => setLanguageFilter(f.value)}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <p className="vaani-page__error" role="alert">
          {error}
        </p>
      )}

      {visible.length === 0 ? (
        <p className="vaani-history__empty">
          {entries.length === 0 ? "No history entries." : "Nothing matches this filter."}
        </p>
      ) : (
        groups.map((group) => (
          <section key={group.day} className="vaani-history__group" aria-label={group.day}>
            <h2 className="vaani-history__day">{group.day}</h2>
            <ul className="vaani-history__list">
              {group.items.map((entry) => (
                <li key={entry.id} className="vaani-history__item">
                  <span className="vaani-history__time">{formatTime(entry.created_at)}</span>
                  <div className="vaani-history__body">
                    <p className="vaani-history__text">{entry.final_text}</p>
                    <div className="vaani-history__meta">
                      {entry.app && <span className="vaani-chip">{appName(entry.app)}</span>}
                      <span className="vaani-chip">{LANGUAGE_NAMES[entry.language] ?? entry.language}</span>
                      <span className={entry.path === "llm" ? "vaani-chip vaani-chip--accent" : "vaani-chip"}>
                        {PATH_LABELS[entry.path]}
                      </span>
                    </div>
                  </div>
                  <div className="vaani-history__actions">
                    <button
                      type="button"
                      className="vaani-icon-button"
                      aria-label={copiedId === entry.id ? "Copied" : "Copy"}
                      title="Copy text"
                      onClick={() => void handleCopy(entry)}
                    >
                      <Icon name={copiedId === entry.id ? "sparkle" : "copy"} />
                    </button>
                    <button
                      type="button"
                      className="vaani-icon-button"
                      aria-label="Delete"
                      title="Delete"
                      onClick={() => void handleDelete(entry.id)}
                    >
                      <Icon name="trash" />
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        ))
      )}
      <p className="vaani-history__footnote">History stays on this PC. Turn it off in Settings.</p>
    </div>
  );
}
