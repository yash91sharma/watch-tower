import js from "@eslint/js";
import type { Linter } from "eslint";
import reactHooks from "eslint-plugin-react-hooks";
import { defineConfig, globalIgnores } from "eslint/config";
import globals from "globals";
import tseslint from "typescript-eslint";

/** Stops an import from a higher layer. The layers are: pages > components > lib and api. */
function noImportsFrom(...folders: string[]): Linter.RulesRecord {
  return {
    "no-restricted-imports": [
      "error",
      { patterns: [{ group: folders.map((folder) => `@/${folder}/*`), message: "This layer must not import from it." }] },
    ],
  };
}

const tests = ["src/**/*.test.{ts,tsx}"];

export default defineConfig([
  globalIgnores(["dist", "coverage", "src/api/schema.d.ts"]),
  {
    files: ["**/*.{ts,tsx}"],
    extends: [
      js.configs.recommended,
      tseslint.configs.strictTypeChecked,
      tseslint.configs.stylisticTypeChecked,
      reactHooks.configs.flat.recommended,
    ],
    languageOptions: {
      globals: globals.browser,
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
    rules: {
      "@typescript-eslint/consistent-type-imports": ["error", { fixStyle: "inline-type-imports" }],
    },
  },
  { files: ["src/{lib,api}/**"], ignores: tests, rules: noImportsFrom("components", "pages") },
  { files: ["src/components/**"], ignores: tests, rules: noImportsFrom("pages") },
]);
