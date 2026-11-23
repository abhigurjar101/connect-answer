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
      override: {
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
