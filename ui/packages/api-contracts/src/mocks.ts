/**
 * MSW handlers Orval generates for every operation, for main-web's mock mode
 * (`VITE_API_MOCKS=1`). Import only from mock-only code: production must never bundle this.
 */
export * from "./generated/operations.msw";
