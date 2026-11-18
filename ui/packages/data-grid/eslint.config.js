import config from "@connect/config/eslint.config.js";

// data-grid is the one place TanStack Table and Virtual may be imported (decision 005).
export default [
  ...config,
  {
    files: ["src/**/*.{ts,tsx}"],
    rules: { "no-restricted-imports": "off" },
  },
];
