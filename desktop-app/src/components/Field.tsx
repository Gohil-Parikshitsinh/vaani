import type { ReactNode } from "react";
import "./Field.css";

export interface FieldProps {
  label: string;
  htmlFor: string;
  children: ReactNode;
  /** Validation error from the backend (e.g. a rejected `PATCH /settings`); rendered and
   * associated with the input via `aria-describedby` so assistive tech announces it. */
  error?: string | null;
  hint?: string;
}

/** Label + control + optional error/hint, the one accessible form-row layout every screen reuses. */
export function Field({ label, htmlFor, children, error, hint }: FieldProps) {
  const errorId = error ? `${htmlFor}-error` : undefined;
  const hintId = hint ? `${htmlFor}-hint` : undefined;
  return (
    <div className="vaani-field">
      <label className="vaani-field__label" htmlFor={htmlFor}>
        {label}
      </label>
      {children}
      {hint && (
        <span className="vaani-field__hint" id={hintId}>
          {hint}
        </span>
      )}
      {error && (
        <span className="vaani-field__error" id={errorId} role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
