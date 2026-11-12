import js from "@eslint/js";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "storybook-static", "coverage", "src/generated"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
);
