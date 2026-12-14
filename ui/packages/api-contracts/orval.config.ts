import { defineConfig } from "orval";

/**
 * Generates typed operations and schemas from the FastAPI OpenAPI document
 * (`contracts/openapi.json`, kept in sync by `scripts/build/export_openapi.py`).
 * Run `pnpm --filter @connect/api-contracts generate` after the API contract changes.
 */
export default defineConfig({
  connect: {
    input: {
      target: "../../../contracts/openapi.json",
    },
    output: {
      mode: "single",
      target: "src/generated/operations.ts",
      schemas: "src/generated/model",
      client: "fetch",
      clean: true,
      // MSW handlers for main-web's mock mode (`operations.msw.ts`), reached only through the
      // `./mocks` export so production code never imports them. Examples from the contract win.
      mock: { generators: [{ type: "msw", useExamples: true, delay: false }] },
      override: {
        // Small counts and short lists instead of faker's extremes. Strings stay random: overrides
        // by field name ignore types (`email` is a boolean in consent), so screens that need
        // realistic data get typed fixtures in main-web's src/mocks instead.
        mock: {
          numberMin: 0,
          numberMax: 40,
          arrayMin: 1,
          arrayMax: 5,
        },
        mutator: {
          path: "./src/mutator.ts",
          name: "contractFetch",
        },
        fetch: {
          includeHttpResponseReturnType: false,
        },
      },
    },
  },
});
