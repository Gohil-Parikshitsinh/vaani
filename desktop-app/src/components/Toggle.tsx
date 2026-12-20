import "./Toggle.css";

export interface ToggleProps {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  /** Short note shown under the label, e.g. explaining why a toggle is disabled. */
  hint?: string;
}

/** A labeled on/off switch -- the one on/off control every screen in 6B reuses. */
export function Toggle({ label, checked, onChange, disabled, hint }: ToggleProps) {
  return (
    <label className="vaani-toggle">
      <input
        type="checkbox"
        className="vaani-toggle__input"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span className="vaani-toggle__track" aria-hidden="true">
        <span className="vaani-toggle__thumb" />
      </span>
      <span className="vaani-toggle__text">
        <span className="vaani-toggle__label">{label}</span>
        {hint !== undefined && <span className="vaani-toggle__hint">{hint}</span>}
      </span>
    </label>
  );
}
