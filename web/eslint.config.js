import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";
import tseslint from "typescript-eslint";
import { defineConfig, globalIgnores } from "eslint/config";

/**
 * Flat ESLint config for the web app and its tests.
 *
 * The `no-restricted-syntax` block keeps raw hex/rgb colors and hardcoded pixel
 * values out of `src/components/**` and `src/pages/**`; the Vitest style audit
 * repeats the same checks for template strings and class names.
 */
export default defineConfig([
  globalIgnores(["dist", "node_modules", "coverage"]),
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      ecmaVersion: 2022,
      globals: { ...globals.browser, ...globals.node },
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    plugins: { "react-hooks": reactHooks },
    rules: {
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "warn",
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_", caughtErrorsIgnorePattern: "^_" },
      ],
    },
  },
  {
    files: ["src/components/**/*.{ts,tsx}", "src/pages/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-syntax": [
        "error",
        {
          selector: "Literal[value=/#[0-9a-fA-F]{3,8}/]",
          message: "Use design tokens instead of raw hex colors.",
        },
        {
          selector: "Literal[value=/\\brgba?\\(|\\bhsla?\\(/]",
          message: "Use design tokens instead of raw rgb()/hsl() colors.",
        },
        {
          selector: "Literal[value=/\\b\\d+(\\.\\d+)?px\\b/]",
          message: "Use Tailwind spacing scale or design tokens instead of hardcoded pixel values.",
        },
        {
          selector: "Literal[value=/[a-zA-Z0-9:-]+-\\[[^\\]]+\\]/]",
          message: "Avoid arbitrary Tailwind values in components; map them in styles/theme.css.",
        },
      ],
    },
  },
  {
    files: ["eslint.config.js"],
    languageOptions: { globals: { ...globals.node } },
  },
]);
