declare module "*.svg" {
  const src: string;
  export default src;
}

declare module "*.css";

/** Vite: the URL of a bundled file (the PDF.js worker). */
declare module "*?url" {
  const url: string;
  export default url;
}
