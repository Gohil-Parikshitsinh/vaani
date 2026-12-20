import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "src-tauri/target"] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommendedTypeChecked],
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
    plugins: {
      "react-hooks": reactHooks,
      "react-refresh": reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
    },
  },
  {
    // Test files run under Vitest/Node, not the browser. Vitest/jest-dom's own types (`vi.fn()`,
    // `expect.objectContaining()`) are intentionally loose (`any`), which the type-checked rules
    // below would otherwise flag throughout every mock in the test suite for no real benefit.
    files: ["**/*.test.{ts,tsx}", "src/test/**"],
    languageOptions: {
      globals: { ...globals.browser, ...globals.node },
    },
    rules: {
      "@typescript-eslint/no-unsafe-assignment": "off",
      "@typescript-eslint/no-unsafe-member-access": "off",
      "@typescript-eslint/no-unsafe-argument": "off",
      "@typescript-eslint/no-unsafe-call": "off",
      // `expect(fakeClient.someMethod).toHaveBeenCalledWith(...)` is the standard vitest mock
      // assertion shape; `fakeClient.someMethod` is a `vi.fn()`, never a real bound instance
      // method, so there is no real "lost `this`" risk here for this rule to catch.
      "@typescript-eslint/unbound-method": "off",
    },
  },
);
