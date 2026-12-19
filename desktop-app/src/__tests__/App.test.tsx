import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../App";

describe("App", () => {
  it("renders the Vaani heading and a status pill", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "Vaani" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Idle");
  });

  it("updates the demo status pill via the sample buttons", async () => {
    render(<App />);
    await userEvent.click(screen.getByRole("button", { name: "Simulate listening" }));
    expect(screen.getByRole("status")).toHaveTextContent("Listening");
    await userEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(screen.getByRole("status")).toHaveTextContent("Idle");
  });
});
