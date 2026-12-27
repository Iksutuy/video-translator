import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, "../..");
const tokensPath = path.join(repoRoot, "docs", "ui-tokens.json");
const scriptPath = path.join(repoRoot, "scripts", "generate_ui_tokens.py");
const cssPath = path.resolve(here, "../src/styles/tokens.css");
const themePath = path.resolve(here, "../src/styles/theme.css");

interface TokensFile {
  light: Record<string, string>;
  dark: Record<string, string>;
  pop: Record<string, string>;
  "custom-semantic": { light: Record<string, string>; dark: Record<string, string> };
  effects: { light: Record<string, string>; dark: Record<string, string> };
  shape: Record<string, string>;
  typography: Record<string, string>;
}

const tokens = JSON.parse(readFileSync(tokensPath, "utf8")) as TokensFile;
const tokensCss = readFileSync(cssPath, "utf8").replace(/\r\n/g, "\n");
const themeCss = readFileSync(themePath, "utf8").replace(/\r\n/g, "\n");

/** Parse #rgb / #rrggbb into 0–255 channels. */
function parseHex(hex: string): [number, number, number] {
  const value = hex.trim().replace(/^#/, "");
  const full = value.length === 3 ? value.split("").map((char) => char + char).join("") : value;
  if (!/^[0-9a-fA-F]{6}$/.test(full)) {
    throw new Error(`Unsupported color format: ${hex}`);
  }
  return [parseInt(full.slice(0, 2), 16), parseInt(full.slice(2, 4), 16), parseInt(full.slice(4, 6), 16)];
}

/** WCAG relative luminance for an sRGB hex color. */
function luminance(hex: string): number {
  const [r, g, b] = parseHex(hex).map((channel) => {
    const srgb = channel / 255;
    return srgb <= 0.04045 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio between two hex colors. */
function contrast(foreground: string, background: string): number {
  const first = luminance(foreground);
  const second = luminance(background);
  const lighter = Math.max(first, second);
  const darker = Math.min(first, second);
  return (lighter + 0.05) / (darker + 0.05);
}

/** Run the generator script with the first available Python interpreter. */
function runGenerator(args: string[]): string {
  const candidates = process.env.PYTHON ? [process.env.PYTHON] : ["python3", "python"];
  let lastError: unknown;
  for (const python of candidates) {
    try {
      return execFileSync(python, [scriptPath, ...args], {
        cwd: repoRoot,
        encoding: "utf8",
        maxBuffer: 4 * 1024 * 1024,
      });
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") {
        lastError = error;
        continue;
      }
      throw error;
    }
  }
  throw new Error(`Unable to run scripts/generate_ui_tokens.py: ${String(lastError)}`);
}

/** Extract the declaration block that follows the first occurrence of a selector. */
function blockFor(selector: string): string {
  const selectorIndex = tokensCss.indexOf(selector);
  expect(selectorIndex, `tokens.css should contain ${selector}`).toBeGreaterThanOrEqual(0);
  const start = tokensCss.indexOf("{", selectorIndex);
  const end = tokensCss.indexOf("}", start);
  return tokensCss.slice(start + 1, end);
}

function expectDeclarations(block: string, declarations: Record<string, string>, prefix: string): void {
  for (const [key, value] of Object.entries(declarations)) {
    expect(block, `${prefix}${key}`).toContain(`${prefix}${key}: ${value};`);
  }
}

describe("tokens.css generator sync", () => {
  it("matches the output of scripts/generate_ui_tokens.py (single source: docs/ui-tokens.json)", () => {
    const generated = runGenerator(["--stdout"]).replace(/\r\n/g, "\n");
    expect(generated).toBe(tokensCss);
  });

  it("passes `--check` against the committed file", () => {
    const output = runGenerator(["--check"]);
    expect(output).toContain("in sync");
  });
});

describe("tokens.css structure", () => {
  const rootBlock = blockFor(":root {");
  const mediaIndex = tokensCss.indexOf("@media (prefers-color-scheme: dark)");
  const fallbackBlock = blockFor(":root:not([data-theme]) {");
  const lightBlock = blockFor('[data-theme="light"] {');
  const darkBlock = blockFor('[data-theme="dark"] {');

  it("defines :root as light with color-scheme: light and every light token", () => {
    expect(rootBlock).toContain("color-scheme: light;");
    expectDeclarations(rootBlock, tokens.light, "--md-sys-color-");
    expectDeclarations(rootBlock, tokens["custom-semantic"].light, "--md-sys-color-");
    expectDeclarations(rootBlock, tokens.pop, "--");
    expectDeclarations(rootBlock, tokens.effects.light, "--");
    expectDeclarations(rootBlock, tokens.shape, "--");
    expectDeclarations(rootBlock, tokens.typography, "--");
  });

  it("has a system-dark fallback scoped to roots without an explicit data-theme", () => {
    expect(mediaIndex).toBeGreaterThan(rootBlock.length);
    expect(tokensCss.slice(mediaIndex)).toContain(":root:not([data-theme]) {");
    expect(fallbackBlock).toContain("color-scheme: dark;");
    expectDeclarations(fallbackBlock, tokens.dark, "--md-sys-color-");
    expectDeclarations(fallbackBlock, tokens["custom-semantic"].dark, "--md-sys-color-");
    expectDeclarations(fallbackBlock, tokens.effects.dark, "--");
  });

  it("declares explicit light and dark overrides after the media fallback so they always win", () => {
    const lightIndex = tokensCss.indexOf('[data-theme="light"] {');
    const darkIndex = tokensCss.indexOf('[data-theme="dark"] {');
    expect(mediaIndex).toBeGreaterThanOrEqual(0);
    expect(lightIndex).toBeGreaterThan(mediaIndex);
    expect(darkIndex).toBeGreaterThan(lightIndex);

    expect(lightBlock).toContain("color-scheme: light;");
    expectDeclarations(lightBlock, tokens.light, "--md-sys-color-");
    expectDeclarations(lightBlock, tokens["custom-semantic"].light, "--md-sys-color-");
    expectDeclarations(lightBlock, tokens.effects.light, "--");

    expect(darkBlock).toContain("color-scheme: dark;");
    expectDeclarations(darkBlock, tokens.dark, "--md-sys-color-");
    expectDeclarations(darkBlock, tokens["custom-semantic"].dark, "--md-sys-color-");
    expectDeclarations(darkBlock, tokens.effects.dark, "--");
  });

  it("keeps explicit light values different from the system-dark fallback", () => {
    expect(tokens.light.surface).not.toBe(tokens.dark.surface);
    expect(lightBlock).toContain(`--md-sys-color-surface: ${tokens.light.surface};`);
    expect(fallbackBlock).toContain(`--md-sys-color-surface: ${tokens.dark.surface};`);
    expect(lightBlock).not.toContain(`--md-sys-color-surface: ${tokens.dark.surface};`);
  });

  it("includes pop effects, shape and typography tokens", () => {
    for (const key of ["pop-line", "pop-shadow-color", "pop-dot-color", "pop-line-width", "pop-dot-size", "pop-dot-gap"]) {
      expect(tokensCss).toContain(`--${key}:`);
    }
    for (const key of ["shape-xs", "shape-sm", "shape-md", "shape-lg", "shape-xl", "shape-full"]) {
      expect(rootBlock).toContain(`--${key}: ${tokens.shape[key]};`);
    }
    for (const key of ["font-display", "font-body", "font-mono", "text-display", "text-headline", "text-title", "text-body", "text-label", "text-caption", "leading-tight", "leading-normal"]) {
      expect(rootBlock).toContain(`--${key}: ${tokens.typography[key]};`);
    }
  });
});

describe.each(["light", "dark"] as const)("WCAG AA contrast (%s)", (theme) => {
  const colors = tokens[theme];
  const semantic = tokens["custom-semantic"][theme];

  it("every on-* role reaches 4.5:1 on its matching background role", () => {
    let checked = 0;
    for (const [role, value] of Object.entries(colors)) {
      if (!role.startsWith("on-")) {
        continue;
      }
      const backgroundRole = role.slice(3);
      const background = colors[backgroundRole];
      if (!background) {
        continue;
      }
      checked += 1;
      expect(contrast(value, background), `${theme}: ${role} on ${backgroundRole}`).toBeGreaterThanOrEqual(4.5);
    }
    expect(checked).toBeGreaterThanOrEqual(12);
  });

  it("custom semantic on-colors reach 4.5:1 and success/warning text is readable on surface", () => {
    for (const name of ["success", "warning"]) {
      expect(contrast(semantic[`on-${name}`], semantic[name]), `${theme}: on-${name}`).toBeGreaterThanOrEqual(4.5);
      expect(
        contrast(semantic[`on-${name}-container`], semantic[`${name}-container`]),
        `${theme}: on-${name}-container`,
      ).toBeGreaterThanOrEqual(4.5);
      expect(contrast(semantic[name], colors.surface), `${theme}: ${name} on surface`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("interactive boundaries (outline) and focus ring (secondary) reach 3:1 on surface", () => {
    expect(contrast(colors.outline, colors.surface), `${theme}: outline/surface`).toBeGreaterThanOrEqual(3);
    expect(contrast(colors.secondary, colors.surface), `${theme}: secondary/surface`).toBeGreaterThanOrEqual(3);
    expect(contrast(colors.secondary, colors.surface), `${theme}: focus ring as text`).toBeGreaterThanOrEqual(4.5);
  });

  it("keeps outline-variant decorative (<3:1 on surface), so it must never be a control boundary", () => {
    expect(contrast(colors["outline-variant"], colors.surface), `${theme}: outline-variant/surface`).toBeLessThan(3);
  });

  it("text roles are readable on surface and all surface containers", () => {
    const surfaces = [
      "surface",
      "background",
      "surface-container-lowest",
      "surface-container-low",
      "surface-container",
      "surface-container-high",
      "surface-container-highest",
    ];
    for (const surface of surfaces) {
      expect(contrast(colors["on-surface"], colors[surface]), `${theme}: on-surface/${surface}`).toBeGreaterThanOrEqual(4.5);
      expect(
        contrast(colors["on-surface-variant"], colors[surface]),
        `${theme}: on-surface-variant/${surface}`,
      ).toBeGreaterThanOrEqual(4.5);
    }
    for (const role of ["primary", "secondary", "tertiary", "error"]) {
      expect(contrast(colors[role], colors.surface), `${theme}: ${role} text/surface`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("inverse surface pair reaches 4.5:1 (used by toast and tooltips)", () => {
    expect(contrast(colors["inverse-on-surface"], colors["inverse-surface"])).toBeGreaterThanOrEqual(4.5);
  });
});

describe("pop brand contrast", () => {
  it("every on-pop-* ink color reaches 4.5:1 on its pop block", () => {
    for (const [role, value] of Object.entries(tokens.pop)) {
      if (!role.startsWith("on-pop-")) {
        continue;
      }
      const background = tokens.pop[role.slice(3)];
      expect(background, `missing background for ${role}`).toBeDefined();
      expect(contrast(value, background), `${role} on ${role.slice(3)}`).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("white text is never paired with pop-pink / pop-cyan / pop-red in the tokens", () => {
    for (const role of ["pop-pink", "pop-cyan", "pop-red"]) {
      expect(tokens.pop[`on-${role}`]).not.toBe("#FFFFFF");
    }
  });
});

describe("theme.css focus, motion and token usage", () => {
  it("defines a 3px secondary focus ring with 2px offset derived from tokens", () => {
    expect(themeCss).toContain("--focus-ring-width: calc(var(--pop-line-width) + 1px);");
    expect(themeCss).toContain("--focus-ring-offset: calc(var(--shape-xs) / 2);");
    expect(themeCss).toContain("outline: var(--focus-ring-width) solid var(--md-sys-color-secondary);");
    expect(themeCss).toContain("outline-offset: var(--focus-ring-offset);");
    // outline-variant must not be wired into the focus ring.
    expect(themeCss).not.toContain("outline: var(--focus-ring-width) solid var(--md-sys-color-outline-variant)");
  });

  it("supports prefers-reduced-motion by removing looping animations and transitions", () => {
    expect(themeCss).toContain("@media (prefers-reduced-motion: reduce)");
    expect(themeCss).toContain("animation-duration: 0.01ms !important;");
    expect(themeCss).toContain("animation-iteration-count: 1 !important;");
    expect(themeCss).toContain("transition-duration: 0.01ms !important;");
  });

  it("maps color-scheme for explicit themes and the system fallback", () => {
    expect(themeCss).toContain('html[data-theme="light"]');
    expect(themeCss).toContain('html[data-theme="dark"]');
    expect(themeCss).toContain("html:not([data-theme])");
  });

  it("defines the halftone + stripe patterns from effect tokens and contains no literal colors", () => {
    expect(themeCss).toContain(".pop-halftone");
    expect(themeCss).toContain("radial-gradient(var(--pop-dot-color) var(--pop-dot-size), transparent var(--pop-dot-size))");
    expect(themeCss).toContain("background-size: var(--pop-dot-gap) var(--pop-dot-gap);");
    expect(themeCss).toContain(".pop-stripes-overlay::after");
    expect(themeCss).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(themeCss).not.toMatch(/\brgba?\(/);
  });

  it("maps every JSON color role to a Tailwind semantic color", () => {
    for (const role of [...Object.keys(tokens.light), ...Object.keys(tokens["custom-semantic"].light)]) {
      expect(themeCss, `Tailwind mapping for ${role}`).toContain(`--color-${role}: var(--md-sys-color-${role});`);
    }
    for (const role of Object.keys(tokens.pop)) {
      expect(themeCss, `Tailwind mapping for ${role}`).toContain(`--color-${role}: var(--${role});`);
    }
    expect(themeCss).toContain("--color-pop-line: var(--pop-line);");
  });
});
