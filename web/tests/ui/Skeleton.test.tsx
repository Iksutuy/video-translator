import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Skeleton } from "../../src/components/ui/Skeleton";

describe("Skeleton", () => {
  it("is decorative, halftone-textured and motion-gated by the reduced-motion CSS", () => {
    render(<Skeleton data-testid="skeleton" className="h-8 w-1/2" />);
    const skeleton = screen.getByTestId("skeleton");
    expect(skeleton).toHaveAttribute("aria-hidden", "true");
    expect(skeleton.className).toContain("pop-halftone");
    expect(skeleton.className).toContain("pop-skeleton");
    expect(skeleton.className).toContain("rounded-field");
    expect(skeleton.className).toContain("h-8");
    expect(skeleton.className).toContain("w-1/2");
  });
});
