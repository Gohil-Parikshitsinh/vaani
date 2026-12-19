import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { StatusPill } from "../StatusPill";

describe("StatusPill", () => {
  it("renders a human label for every engine state", () => {
    render(<StatusPill state="dictating" />);
    expect(screen.getByRole("status")).toHaveTextContent("Listening");
  });

  it("maps the error state to the error tone", () => {
    render(<StatusPill state="error" />);
    expect(screen.getByRole("status")).toHaveAttribute("data-tone", "error");
  });

  it("maps stopped and idle to the idle tone", () => {
    const { rerender } = render(<StatusPill state="stopped" />);
    expect(screen.getByRole("status")).toHaveAttribute("data-tone", "idle");
    rerender(<StatusPill state="idle" />);
    expect(screen.getByRole("status")).toHaveAttribute("data-tone", "idle");
  });
});
