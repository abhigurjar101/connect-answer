import config from "@connect/config/eslint.config.js";

// ui-web is the one place Base UI may be imported (blueprint decision 010).
export default [
  ...config,
  {
    files: ["src/**/*.{ts,tsx}"],
    rules: { "no-restricted-imports": "off" },
  },
];
