import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Card } from "../../src/components/ui/Card";

describe("Card", () => {
  it("renders the pop card shell without a pointer cursor when non-interactive", () => {
    render(<Card data-testid="card">内容</Card>);
    const card = screen.getByTestId("card");
    expect(card.className).toContain("rounded-card");
    expect(card.className).toContain("border-2");
    expect(card.className).toContain("border-pop-line");
    expect(card.className).toContain("bg-surface-container-low");
    expect(card.className).toContain("shadow-pop-card");
    expect(card.className).not.toContain("cursor-pointer");
    expect(card).not.toHaveAttribute("data-interactive");
    expect(screen.getByText("内容").className).toContain("p-4");
  });

  it("renders an aria-hidden story strip for the accent colour", () => {
    render(
      <Card data-testid="card" accent="cyan">
        内容
      </Card>,
    );
    const card = screen.getByTestId("card");
    const strip = card.querySelector('[aria-hidden="true"]');
    expect(strip).not.toBeNull();
    expect(strip?.className).toContain("bg-pop-cyan");
    expect(strip?.className).toContain("h-1.5");
    expect(strip?.className).toContain("border-b-2");
  });

  it("adds hover travel and pointer cursor for interactive cards", () => {
    render(
      <Card data-testid="card" interactive>
        内容
      </Card>,
    );
    const card = screen.getByTestId("card");
    expect(card).toHaveAttribute("data-interactive", "true");
    expect(card.className).toContain("cursor-pointer");
    expect(card.className).toContain("motion-safe:hover:-translate-x-0.5");
    expect(card.className).toContain("motion-safe:hover:-translate-y-0.5");
  });

  it("omits inner padding when padding is none", () => {
    render(
      <Card data-testid="card" padding="none">
        内容
      </Card>,
    );
    expect(screen.getByText("内容").className).toBe("");
  });
});
