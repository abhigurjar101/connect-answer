import babel from "@rolldown/plugin-babel";
import tailwindcss from "@tailwindcss/vite";
import react, { reactCompilerPreset } from "@vitejs/plugin-react";

/**
 * The Vite 8 base for every web app: React with the React Compiler (through Babel,
 * the stable path), Tailwind 4, and one port for both `dev` and `preview` so the
 * cross-app links (marketing 4173, main 4174, admin 4175) work in either.
 *
 * Note for this repository's Windows checkout: the folder name contains a literal
 * `%20`, which breaks Vite's dev server. Use `build` + `preview` there.
 *
 * @param {{ port: number }} options
 */
export function webApp(options) {
  return {
    plugins: [react(), babel({ presets: [reactCompilerPreset()] }), tailwindcss()],
    server: { port: options.port, strictPort: true },
    preview: { port: options.port, strictPort: true },
    build: {
      // Entry-chunk budget (blueprint 12 §5): feature routes are lazy, so the entry
      // stays small. Vite warns above this size.
      chunkSizeWarningLimit: 400,
      sourcemap: false,
    },
  };
}
