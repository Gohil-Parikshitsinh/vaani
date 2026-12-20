import type { CleanupPath } from "../api/types";

export const LANGUAGE_NAMES: Record<string, string> = {
  en: "English",
  hi: "Hindi",
  gu: "Gujarati",
  roman: "Hinglish",
};

export const PATH_LABELS: Record<CleanupPath, string> = {
  llm: "AI cleaned",
  rules: "Quick rules",
  verbatim: "As said",
  none: "Raw",
};

/** Today: "9:12 am"; other days: short date and time. */
export function formatWhen(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  const sameDay = date.toDateString() === now.toDateString();
  return new Intl.DateTimeFormat(
    undefined,
    sameDay ? { timeStyle: "short" } : { dateStyle: "medium", timeStyle: "short" },
  ).format(date);
}

/** "Today" / "Yesterday" / a date, for grouping entries by day. */
export function dayLabel(iso: string, now: Date = new Date()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return "Earlier";
  }
  const startOf = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((startOf(now) - startOf(date)) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(date);
}

const APP_NAMES: Record<string, string> = {
  "whatsapp.exe": "WhatsApp",
  "whatsapp.root.exe": "WhatsApp",
  "outlook.exe": "Outlook",
  "olk.exe": "Outlook",
  "thunderbird.exe": "Thunderbird",
  "code.exe": "VS Code",
  "cursor.exe": "Cursor",
  "notepad.exe": "Notepad",
  "winword.exe": "Word",
  "excel.exe": "Excel",
  "chrome.exe": "Chrome",
  "msedge.exe": "Edge",
  "firefox.exe": "Firefox",
  "slack.exe": "Slack",
  "telegram.exe": "Telegram",
  "discord.exe": "Discord",
  "teams.exe": "Teams",
  "ms-teams.exe": "Teams",
  "notion.exe": "Notion",
  "obsidian.exe": "Obsidian",
  "windowsterminal.exe": "Terminal",
  "cmd.exe": "Command Prompt",
  "powershell.exe": "PowerShell",
  "pwsh.exe": "PowerShell",
};

/** "whatsapp.exe" -> "WhatsApp"; unknown "myapp.exe" -> "Myapp". */
export function appName(exe: string): string {
  const key = exe.trim().toLowerCase();
  if (APP_NAMES[key]) {
    return APP_NAMES[key];
  }
  const stem = exe.trim().replace(/\.exe$/i, "");
  return stem ? stem[0].toUpperCase() + stem.slice(1) : exe;
}

/** Time of day only, e.g. "9:12 AM" (used inside a day group). */
export function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(undefined, { timeStyle: "short" }).format(date);
}
