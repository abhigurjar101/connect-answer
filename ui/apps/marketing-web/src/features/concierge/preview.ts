/** True when the page is a static preview with no server behind it. */
export function isStaticPreview(): boolean {
  return (
    document.querySelector('meta[name="ca-preview"]')?.getAttribute("content") === "static"
  );
}
