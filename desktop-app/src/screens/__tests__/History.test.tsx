import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { History } from "../History";
import { dayLabel } from "../format";
import type { VaaniApiClient } from "../../api/client";
import type { HistoryEntry } from "../../api/types";

const ENTRIES: HistoryEntry[] = [
  {
    id: 1,
    created_at: "2026-12-19T09:30:01.123456+00:00",
    app: null,
    language: "en",
    raw_text: "um meeting at three",
    final_text: "Meeting at three.",
    path: "llm",
    timings: {},
  },
  {
    id: 2,
    created_at: "2026-12-18T09:30:01.123456+00:00",
    app: null,
    language: "en",
    raw_text: "call mom",
    final_text: "Call mom.",
    path: "rules",
    timings: {},
  },
];

function makeClient(overrides: Partial<VaaniApiClient> = {}): VaaniApiClient {
  return {
    getHistory: vi.fn().mockResolvedValue({ entries: ENTRIES }),
    deleteHistoryEntry: vi.fn().mockResolvedValue({ deleted: 1 }),
    clearHistory: vi.fn().mockResolvedValue({ cleared: true }),
    ...overrides,
  } as unknown as VaaniApiClient;
}

describe("History", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("lists history entries", async () => {
    render(<History apiClient={makeClient()} />);
    expect(await screen.findByText("Meeting at three.")).toBeInTheDocument();
    expect(screen.getByText("Call mom.")).toBeInTheDocument();
  });

  it("debounces the search query against GET /history", async () => {
    const client = makeClient();
    render(<History apiClient={client} />);
    await screen.findByText("Meeting at three.");
    client.getHistory = vi.fn().mockResolvedValue({ entries: [ENTRIES[0]] });

    await userEvent.type(screen.getByLabelText("Search"), "meeting");
    await waitFor(() => expect(client.getHistory).toHaveBeenCalledWith({ limit: 100, query: "meeting" }));
  });

  it("deletes a single entry", async () => {
    const client = makeClient();
    render(<History apiClient={client} />);
    await screen.findByText("Meeting at three.");

    await userEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]);
    expect(client.deleteHistoryEntry).toHaveBeenCalledWith(1);
    await waitFor(() => expect(screen.queryByText("Meeting at three.")).not.toBeInTheDocument());
  });

  it("clears all history after confirmation", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const client = makeClient();
    render(<History apiClient={client} />);
    await screen.findByText("Meeting at three.");

    await userEvent.click(screen.getByRole("button", { name: "Clear all" }));
    expect(client.clearHistory).toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByText("Meeting at three.")).not.toBeInTheDocument());
  });

  it("does not clear history if the user cancels the confirmation", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const client = makeClient();
    render(<History apiClient={client} />);
    await screen.findByText("Meeting at three.");

    await userEvent.click(screen.getByRole("button", { name: "Clear all" }));
    expect(client.clearHistory).not.toHaveBeenCalled();
  });

  it("copies an entry's final text to the clipboard", async () => {
    render(<History apiClient={makeClient()} />);
    await screen.findByText("Meeting at three.");

    await userEvent.click(screen.getAllByRole("button", { name: "Copy" })[0]);
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("Meeting at three.");
  });
  it("groups entries by day and filters by language", async () => {
    const client = makeClient();
    client.getHistory = vi.fn().mockResolvedValue({
      entries: [
        { ...ENTRIES[0], id: 11, language: "hi", final_text: "Kal milte hain." },
        { ...ENTRIES[0], id: 12, language: "en", final_text: "See you tomorrow." },
      ],
    });
    render(<History apiClient={client} />);
    expect(await screen.findByText("Kal milte hain.")).toBeInTheDocument();
    expect(screen.getByText("See you tomorrow.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "हिन्दी" }));
    expect(screen.getByText("Kal milte hain.")).toBeInTheDocument();
    expect(screen.queryByText("See you tomorrow.")).not.toBeInTheDocument();
  });
});

describe("dayLabel", () => {
  it("names today and yesterday, and dates further back", () => {
    const now = new Date(2026, 11, 20, 10, 0, 0);
    expect(dayLabel(new Date(2026, 11, 20, 8, 0).toISOString(), now)).toBe("Today");
    expect(dayLabel(new Date(2026, 11, 19, 23, 0).toISOString(), now)).toBe("Yesterday");
    expect(dayLabel(new Date(2026, 11, 10, 9, 0).toISOString(), now)).not.toMatch(/Today|Yesterday/);
    expect(dayLabel("not a date", now)).toBe("Earlier");
  });
});
