import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Toggle } from "../Toggle";

describe("Toggle", () => {
  it("renders the label and reflects the checked state", () => {
    render(<Toggle label="Use LLM clean-up" checked onChange={vi.fn()} />);
    const input = screen.getByRole("checkbox", { name: "Use LLM clean-up" });
    expect(input).toBeChecked();
  });

  it("fires onChange with the new value on click", async () => {
    const onChange = vi.fn();
    render(<Toggle label="Beeps" checked={false} onChange={onChange} />);
    await userEvent.click(screen.getByRole("checkbox", { name: "Beeps" }));
    expect(onChange).toHaveBeenCalledWith(true);
  });

  it("renders a hint and can be disabled", async () => {
    const onChange = vi.fn();
    render(
      <Toggle
        label="Start with Windows"
        checked={false}
        onChange={onChange}
        disabled
        hint="Coming soon"
      />,
    );
    expect(screen.getByText("Coming soon")).toBeInTheDocument();
    const input = screen.getByRole("checkbox", { name: /Start with Windows/ });
    expect(input).toBeDisabled();
    await userEvent.click(input);
    expect(onChange).not.toHaveBeenCalled();
  });
});
