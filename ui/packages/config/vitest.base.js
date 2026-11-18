/**
 * The Vitest base every workspace extends.
 *
 * @param {{ dom?: boolean }} [options] `dom: true` runs tests in jsdom, for React
 *   components. Globals stay on so Testing Library cleans up after each test.
 */
export function vitestBase(options = {}) {
  return {
    test: {
      globals: true,
      environment: options.dom ? "jsdom" : "node",
      include: ["src/**/*.test.{ts,tsx}"],
      css: false,
    },
  };
}
