import { useEffect, useState } from "react";
import { Card } from "../components/Card";
import { Button } from "../components/Button";
import { Field } from "../components/Field";
import { ApiError } from "../api/errors";
import type { VaaniApiClient } from "../api/client";
import "./Dictionary.css";

const LANGUAGE_FILTERS: Array<{ value: string; label: string }> = [
  { value: "", label: "All languages" },
  { value: "en", label: "English" },
  { value: "hi", label: "Hindi" },
  { value: "gu", label: "Gujarati" },
];

export interface DictionaryProps {
  apiClient: VaaniApiClient;
}

export function Dictionary({ apiClient }: DictionaryProps) {
  const [terms, setTerms] = useState<string[]>([]);
  const [languageFilter, setLanguageFilter] = useState("");
  const [search, setSearch] = useState("");
  const [newTerm, setNewTerm] = useState("");
  const [newTermLanguage, setNewTermLanguage] = useState("");
  const [error, setError] = useState<string | null>(null);

  function loadTerms(language: string) {
    apiClient
      .getDictionary(language || undefined)
      .then((res) => setTerms(res.terms))
      .catch((err) => setError(err instanceof Error ? err.message : "failed to load dictionary"));
  }

  useEffect(() => {
    loadTerms(languageFilter);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiClient, languageFilter]);

  async function handleAdd() {
    const trimmed = newTerm.trim();
    if (!trimmed) {
      return;
    }
    setError(null);
    try {
      await apiClient.addDictionaryTerm({
        term: trimmed,
        language: newTermLanguage || undefined,
      });
      setNewTerm("");
      loadTerms(languageFilter);
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed to add term");
    }
  }

  async function handleRemove(term: string) {
    setError(null);
    try {
      // `GET /dictionary` with no language filter returns a flat list of term strings with no
      // per-term language (docs/API.md section 5), so the only language we can reliably target
      // for removal is the one the user is currently filtering by; see the 6B report for the gap.
      await apiClient.removeDictionaryTerm(term, languageFilter || undefined);
      loadTerms(languageFilter);
    } catch (err) {
      if (err instanceof ApiError && err.code === "not_found" && !languageFilter) {
        setError(
          `"${term}" was not removed -- filter by its language first, since it may not be a ` +
            "language-less entry.",
        );
        return;
      }
      setError(err instanceof Error ? err.message : "failed to remove term");
    }
  }

  const visibleTerms = terms.filter((t) => t.toLowerCase().includes(search.toLowerCase()));

  return (
    <div className="vaani-dictionary">
      <Card title="Dictionary">
        <div className="vaani-dictionary__filters">
          <Field label="Language" htmlFor="dictionary-language-filter">
            <select
              id="dictionary-language-filter"
              value={languageFilter}
              onChange={(e) => setLanguageFilter(e.target.value)}
            >
              {LANGUAGE_FILTERS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Search" htmlFor="dictionary-search">
            <input
              id="dictionary-search"
              type="text"
              placeholder="Filter terms..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </Field>
        </div>

        <div className="vaani-dictionary__add">
          <Field label="New term" htmlFor="dictionary-new-term">
            <input
              id="dictionary-new-term"
              type="text"
              value={newTerm}
              onChange={(e) => setNewTerm(e.target.value)}
            />
          </Field>
          <Field label="Language (optional)" htmlFor="dictionary-new-term-language">
            <select
              id="dictionary-new-term-language"
              value={newTermLanguage}
              onChange={(e) => setNewTermLanguage(e.target.value)}
            >
              {LANGUAGE_FILTERS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </Field>
          <Button variant="primary" onClick={() => void handleAdd()}>
            Add
          </Button>
        </div>

        {error && (
          <p className="vaani-dictionary__error" role="alert">
            {error}
          </p>
        )}

        {visibleTerms.length === 0 ? (
          <p className="vaani-dictionary__empty">No terms found.</p>
        ) : (
          <ul className="vaani-dictionary__list">
            {visibleTerms.map((term) => (
              <li key={term} className="vaani-dictionary__row">
                <span>{term}</span>
                <Button variant="danger" onClick={() => void handleRemove(term)}>
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
