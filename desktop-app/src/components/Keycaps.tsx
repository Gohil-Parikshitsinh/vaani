import { chordKeys } from "./keys";
import "./Keycaps.css";

/** A hotkey chord drawn as keyboard keys. The visible text doubles as its accessible name. */
export function Keycaps({ chord }: { chord: string }) {
  const keys = chordKeys(chord);
  return (
    <span className="vaani-keycaps">
      {keys.map((key, index) => (
        <span key={`${key}-${index}`} className="vaani-keycaps__group">
          {index > 0 && (
            <span className="vaani-keycaps__plus" aria-hidden="true">
              +
            </span>
          )}
          <kbd className="vaani-keycaps__key">{key}</kbd>
        </span>
      ))}
    </span>
  );
}
