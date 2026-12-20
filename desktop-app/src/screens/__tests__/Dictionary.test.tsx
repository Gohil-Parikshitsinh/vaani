import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Dictionary } from "../Dictionary";
import { ApiError } from "../../api/errors";
import type { VaaniApiClient } from "../../api/client";

function makeClient(overrides: Partial<VaaniApiClient> = {}): VaaniApiClient {
  return {
    getDictionary: vi.fn().mockResolvedValue({ terms: ["Parikshitsinh", "Vaani"] }),
    addDictionaryTerm: vi.fn().mockResolvedValue({ added: "Gohil" }),
    removeDictionaryTerm: vi.fn().mockResolvedValue({ removed: "Vaani" }),
    ...overrides,
  } as unknown as VaaniApiClient;
}

describe("Dictionary", () => {
  it("lists terms from the backend as a flat list (no learned/manual distinction)", async () => {
    const client = makeClient();
    render(<Dictionary apiClient={client} />);
    expect(await screen.findByText("Parikshitsinh")).toBeInTheDocument();
    expect(screen.getByText("Vaani")).toBeInTheDocument();
    expect(client.getDictionary).toHaveBeenCalledWith(undefined);
  });

  it("re-fetches with the language filter", async () => {
    const client = makeClient();
    render(<Dictionary apiClient={client} />);
    await screen.findByText("Parikshitsinh");

    await userEvent.selectOptions(screen.getByLabelText("Language"), "hi");
    await waitFor(() => expect(client.getDictionary).toHaveBeenCalledWith("hi"));
  });

  it("filters the visible list client-side by the search box", async () => {
    const client = makeClient();
    render(<Dictionary apiClient={client} />);
    await screen.findByText("Parikshitsinh");

    await userEvent.type(screen.getByLabelText("Search"), "vaa");
    expect(screen.queryByText("Parikshitsinh")).not.toBeInTheDocument();
    expect(screen.getByText("Vaani")).toBeInTheDocument();
  });

  it("adds a new term and reloads the list", async () => {
    const client = makeClient();
    render(<Dictionary apiClient={client} />);
    await screen.findByText("Parikshitsinh");

    await userEvent.type(screen.getByLabelText("New term"), "Gohil");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));

    await waitFor(() =>
      expect(client.addDictionaryTerm).toHaveBeenCalledWith({ term: "Gohil", language: undefined }),
    );
  });

  it("removes a term using the active language filter", async () => {
    const client = makeClient();
    render(<Dictionary apiClient={client} />);
    await screen.findByText("Parikshitsinh");
    await userEvent.selectOptions(screen.getByLabelText("Language"), "en");
    await waitFor(() => expect(client.getDictionary).toHaveBeenCalledWith("en"));

    await userEvent.click(screen.getAllByRole("button", { name: /^Remove / })[0]);
    expect(client.removeDictionaryTerm).toHaveBeenCalledWith("Parikshitsinh", "en");
  });

  it("explains a 404 on an unfiltered removal as a language-targeting gap", async () => {
    const client = makeClient({
      removeDictionaryTerm: vi.fn().mockRejectedValue(new ApiError("not_found", "term not found", 404)),
    });
    render(<Dictionary apiClient={client} />);
    await screen.findByText("Parikshitsinh");

    await userEvent.click(screen.getAllByRole("button", { name: /^Remove / })[0]);
    expect(await screen.findByRole("alert")).toHaveTextContent("filter by its language first");
  });
});
