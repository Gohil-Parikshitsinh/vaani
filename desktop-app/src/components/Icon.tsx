/** Inline stroke icons (no icon font, no network). Decorative: always aria-hidden. */
export type IconName = "home" | "history" | "book" | "settings" | "info" | "mic" | "copy" | "close" | "sparkle" | "trash";

const PATHS: Record<IconName, string[]> = {
  home: ["M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"],
  history: ["M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z", "M12 7v5l3 2"],
  book: ["M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z", "M5 17a3 3 0 0 1 3-3h11"],
  settings: [
    "M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6z",
    "M4 12h2M18 12h2M12 4v2M12 18v2M6.3 6.3l1.4 1.4M16.3 16.3l1.4 1.4M6.3 17.7l1.4-1.4M16.3 7.7l1.4-1.4",
  ],
  info: ["M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z", "M12 11v5M12 8h.01"],
  mic: ["M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0z", "M5 11a7 7 0 0 0 14 0M12 18v3"],
  copy: ["M9 9h11v11H9z", "M5 15V6a2 2 0 0 1 2-2h9"],
  close: ["M6 6l12 12M18 6L6 18"],
  sparkle: ["M12 3l2.5 5.5L20 11l-5.5 2.5L12 19l-2.5-5.5L4 11l5.5-2.5z"],
  trash: ["M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"],
};

export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name].map((d) => (
        <path key={d} d={d} />
      ))}
    </svg>
  );
}

/** The Vaani mark: sound bars on the accent square. */
export function LogoMark({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true" focusable="false">
      <rect width="28" height="28" rx="8" fill="var(--color-accent)" />
      <path d="M8 11v6M12 8v12M16 10v8M20 12v4" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" />
    </svg>
  );
}
