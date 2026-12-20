/** Readable names for the backend's chord key names (vaani/desktop/hotkey.py parse_chord). */
const KEY_NAMES: Record<string, string> = {
  ctrl: "Ctrl",
  control: "Ctrl",
  left_ctrl: "Left Ctrl",
  right_ctrl: "Right Ctrl",
  win: "Win",
  left_win: "Left Win",
  right_win: "Right Win",
  alt: "Alt",
  left_alt: "Left Alt",
  right_alt: "Right Alt",
  shift: "Shift",
  left_shift: "Left Shift",
  right_shift: "Right Shift",
  space: "Space",
  "`": "`",
};

/** "ctrl+win" -> ["Ctrl", "Win"]; "right_alt" -> ["Right Alt"]; "f9" -> ["F9"]. */
export function chordKeys(chord: string): string[] {
  return chord
    .split("+")
    .map((part) => part.trim().toLowerCase())
    .filter(Boolean)
    .map((part) => KEY_NAMES[part] ?? (part.length <= 3 ? part.toUpperCase() : part[0].toUpperCase() + part.slice(1)));
}
