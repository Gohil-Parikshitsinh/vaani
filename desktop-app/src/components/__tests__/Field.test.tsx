import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { Field } from "../Field";

describe("Field", () => {
  it("associates the label with its control via htmlFor/id", () => {
    render(
      <Field label="Hotkey" htmlFor="hotkey">
        <input id="hotkey" type="text" defaultValue="ctrl+win" />
      </Field>,
    );
    expect(screen.getByLabelText("Hotkey")).toHaveValue("ctrl+win");
  });

  it("renders a hint and an error as an alert", () => {
    render(
      <Field label="Hotkey" htmlFor="hotkey" hint="e.g. ctrl+win" error="hotkey must not be empty">
        <input id="hotkey" type="text" />
      </Field>,
    );
    expect(screen.getByText("e.g. ctrl+win")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("hotkey must not be empty");
  });

  it("omits the error and hint when not given", () => {
    render(
      <Field label="Hotkey" htmlFor="hotkey">
        <input id="hotkey" type="text" />
      </Field>,
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
