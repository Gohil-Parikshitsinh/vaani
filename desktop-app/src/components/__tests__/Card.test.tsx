import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { Card } from "../Card";

describe("Card", () => {
  it("renders a title heading and children", () => {
    render(
      <Card title="Engine">
        <p>Body text</p>
      </Card>,
    );
    expect(screen.getByRole("heading", { name: "Engine" })).toBeInTheDocument();
    expect(screen.getByText("Body text")).toBeInTheDocument();
  });

  it("omits the heading when no title is given", () => {
    render(<Card>Just body</Card>);
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  });
});
