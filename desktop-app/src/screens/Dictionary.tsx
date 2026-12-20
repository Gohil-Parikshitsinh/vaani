import { useEffect, useState } from "react";
import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { ApiError } from "../api/errors";
import type { VaaniApiClient } from "../api/client";
import "./Dictionary.css";

const LANGUAGE_FILTERS: Array<{ value: string; label: string }> = [
  { value: "", label: "Any language" },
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
    <div className="vaani-page vaani-dictionary">
      <header>
        <h1 className="vaani-page__title">Dictionary</h1>
        <p className="vaani-page__lede">
          Names and words Vaani should always spell your way. It also learns words you use often.
        </p>
      </header>

      <form
        className="vaani-dictionary__add"
        onSubmit={(e) => {
          e.preventDefault();
          void handleAdd();
        }}
      >
        <label htmlFor="dictionary-new-term" className="visually-hidden">
          New term
        </label>
        <input
          id="dictionary-new-term"
          type="text"
          placeholder="Add a name or word, e.g. Gandhidham"
          value={newTerm}
          onChange={(e) => setNewTerm(e.target.value)}
        />
        <label htmlFor="dictionary-new-term-language" className="visually-hidden">
          Language (optional)
        </label>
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
        <Button variant="primary" type="submit">
          Add
        </Button>
      </form>

      <div className="vaani-dictionary__filters">
        <label htmlFor="dictionary-search" className="visually-hidden">
          Search
        </label>
        <input
          id="dictionary-search"
          type="search"
          placeholder="Find a word"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <label htmlFor="dictionary-language-filter" className="visually-hidden">
          Language
        </label>
        <select
          id="dictionary-language-filter"
          value={languageFilter}
          onChange={(e) => setLanguageFilter(e.target.value)}
        >
          {LANGUAGE_FILTERS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.value ? opt.label : "All languages"}
            </option>
          ))}
        </select>
      </div>

      {error && (
        <p className="vaani-page__error" role="alert">
          {error}
        </p>
      )}

      {visibleTerms.length === 0 ? (
        <p className="vaani-dictionary__empty">
          {terms.length === 0 ? "No words yet. Add names you use often." : "No terms found."}
        </p>
      ) : (
        <ul className="vaani-dictionary__list">
          {visibleTerms.map((term) => (
            <li key={term} className="vaani-dictionary__row">
              <span className="vaani-dictionary__term">{term}</span>
              <button
                type="button"
                className="vaani-icon-button vaani-icon-button--plain"
                aria-label={`Remove ${term}`}
                onClick={() => void handleRemove(term)}
              >
                <Icon name="close" size={16} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
