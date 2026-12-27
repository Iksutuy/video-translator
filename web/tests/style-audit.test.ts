import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const here = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(here, "../src");

/** Recursively list `.tsx` files under a directory. */
function listTsxFiles(directory: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(directory)) {
    const full = path.join(directory, entry);
    if (statSync(full).isDirectory()) {
      files.push(...listTsxFiles(full));
    } else if (entry.endsWith(".tsx")) {
      files.push(full);
    }
  }
  return files;
}

/** Strip comments so design notes mentioning px values are not flagged. */
function stripComments(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

const componentFiles = [...listTsxFiles(path.join(srcRoot, "components")), ...listTsxFiles(path.join(srcRoot, "pages"))];

describe("Pop Material style audit (components + pages)", () => {
  it("finds the component and page sources", () => {
    expect(componentFiles.length).toBeGreaterThan(20);
    expect(componentFiles.some((file) => file.endsWith("Home.tsx"))).toBe(true);
    expect(componentFiles.some((file) => file.endsWith("Button.tsx"))).toBe(true);
  });

  it.each(componentFiles.map((file) => [path.relative(srcRoot, file), file] as const))(
    "%s has no raw colors, pixel literals or arbitrary Tailwind values",
    (_name, file) => {
      const code = stripComments(readFileSync(file, "utf8"));
      expect(code, "raw hex color").not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
      expect(code, "rgb()/hsl() color").not.toMatch(/\brgba?\(|\bhsla?\(/);
      expect(code, "hardcoded pixel value").not.toMatch(/\b\d+(\.\d+)?px\b/);
      expect(code, "arbitrary Tailwind value").not.toMatch(/[a-zA-Z0-9:-]+-\[[^\]]+\]/);
    },
  );

  it("never uses outline-variant for control boundaries or focus", () => {
    for (const file of componentFiles) {
      const code = stripComments(readFileSync(file, "utf8"));
      expect(code, path.relative(srcRoot, file)).not.toContain("outline-variant");
    }
  });

  it("uses outline / secondary for interactive boundaries and focus", () => {
    const textField = stripComments(readFileSync(path.join(srcRoot, "components/ui/TextField.tsx"), "utf8"));
    const select = stripComments(readFileSync(path.join(srcRoot, "components/ui/Select.tsx"), "utf8"));
    const button = stripComments(readFileSync(path.join(srcRoot, "components/ui/Button.tsx"), "utf8"));
    const iconButton = stripComments(readFileSync(path.join(srcRoot, "components/ui/IconButton.tsx"), "utf8"));
    // Inputs/selects: 2px outline border, secondary on focus.
    expect(textField).toContain("border-outline");
    expect(textField).toContain("focus-visible:border-secondary");
    expect(select).toContain("border-outline");
    expect(select).toContain("focus-visible:border-secondary");
    // Buttons: ink line boundary (pop-line) and hard shadow.
    expect(button).toContain("border-pop-line");
    expect(button).toContain("shadow-pop");
    expect(iconButton).toContain("border-pop-line");
  });

  it("uses semantic token classes for every Tailwind color utility in components/pages", () => {
    // Collect colour utilities that must resolve to semantic tokens, then ensure
    // none of them use default Tailwind palette names.
    const defaultPalette =
      /\b(?:bg|text|border|ring|outline|divide|from|via|to|fill|stroke|accent|shadow|decoration)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|white|black)\b/g;
    for (const file of componentFiles) {
      const code = stripComments(readFileSync(file, "utf8"));
      const matches = code.match(defaultPalette) ?? [];
      expect(matches, `${path.relative(srcRoot, file)}: ${matches.join(", ")}`).toEqual([]);
    }
  });

  it("keeps motion utilities gated behind motion-safe variants", () => {
    for (const file of componentFiles) {
      const code = stripComments(readFileSync(file, "utf8"));
      // Any hover/active translate utility must be gated with a motion-safe: variant.
      const translateTokens = code.match(/\b(?:hover|active):-?translate-[xy]-[0-9a-z.]+\b/g) ?? [];
      const ungated = translateTokens.filter((token) => {
        const gates = [
          `motion-safe:${token}`,
          `motion-safe:enabled:${token}`,
          `motion-safe:hover:${token}`,
          `motion-safe:enabled:hover:${token}`,
          `motion-safe:enabled:active:${token}`,
        ];
        return !gates.some((gate) => code.includes(gate));
      });
      expect(ungated, `${path.relative(srcRoot, file)}: ${ungated.join(", ")}`).toEqual([]);
    }
  });

  it("uses pop-prefixed typography utilities that resolve to the tokens.css scale", () => {
    const themeCss = stripComments(readFileSync(path.join(srcRoot, "styles/theme.css"), "utf8"));
    // The tokens.css variables (--text-title, --text-label, ...) are plain custom
    // properties, so only the @theme aliases (--text-pop-*) generate utilities.
    for (const key of ["display", "headline", "title", "body", "label", "caption"]) {
      expect(themeCss).toContain(`--text-pop-${key}:`);
    }
    for (const file of componentFiles) {
      const code = stripComments(readFileSync(file, "utf8"));
      const bare = code.match(/\btext-(?:display|headline|title|body|label|caption)\b/g) ?? [];
      expect(bare, `${path.relative(srcRoot, file)}: ${bare.join(", ")}`).toEqual([]);
    }
  });
});
