import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Keycaps } from "../Keycaps";
import { chordKeys } from "../keys";
import { Segmented } from "../Segmented";

describe("chordKeys", () => {
  it("turns backend chord strings into readable key names", () => {
    expect(chordKeys("ctrl+win")).toEqual(["Ctrl", "Win"]);
    expect(chordKeys("right_alt")).toEqual(["Right Alt"]);
    expect(chordKeys("ctrl+shift+space")).toEqual(["Ctrl", "Shift", "Space"]);
    expect(chordKeys("f9")).toEqual(["F9"]);
    expect(chordKeys(" CTRL + Win ")).toEqual(["Ctrl", "Win"]);
    expect(chordKeys("")).toEqual([]);
  });

  it("renders each key as a kbd element", () => {
    const { container } = render(<Keycaps chord="ctrl+win" />);
    expect(container.querySelectorAll("kbd")).toHaveLength(2);
    expect(screen.getByText("Ctrl")).toBeInTheDocument();
  });
});

describe("Segmented", () => {
  it("marks the selected option and reports clicks", async () => {
    const onChange = vi.fn();
    render(
      <Segmented
        label="Language"
        value="en"
        options={[
          { value: "auto", label: "Auto" },
          { value: "en", label: "English" },
        ]}
        onChange={onChange}
      />,
    );
    expect(screen.getByRole("radiogroup", { name: "Language" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "English" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Auto" })).toHaveAttribute("aria-checked", "false");
    await userEvent.click(screen.getByRole("radio", { name: "Auto" }));
    expect(onChange).toHaveBeenCalledWith("auto");
  });
});
