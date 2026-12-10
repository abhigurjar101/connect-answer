/**
 * The old upload table's "Save As PDF" and "Compress", done in the browser before the file
 * is sent: a picture is drawn again as a JPEG (smaller when compressed), and "Save As PDF"
 * wraps that JPEG in a one-page PDF of the picture's size. Files that are not pictures go
 * as they are.
 */

export interface Prepared {
  name: string;
  type: string;
  bytes: Uint8Array;
}

export const isPicture = (file: { type: string; name: string }) => /^image\/(png|jpe?g|gif|bmp|webp)$/i.test(file.type) || /\.(png|jpe?g|gif|bmp|webp)$/i.test(file.name);

export const isPdf = (file: { type: string; name: string }) => file.type === "application/pdf" || /\.pdf$/i.test(file.name);

const ascii = (text: string) => new TextEncoder().encode(text);

/** A one-page PDF showing a JPEG at its own size (72 points to the inch, one point a pixel). */
export function jpegToPdf(jpeg: Uint8Array, width: number, height: number): Uint8Array {
  const parts: Uint8Array[] = [];
  const offsets: number[] = [];
  let length = 0;
  const push = (part: Uint8Array) => {
    parts.push(part);
    length += part.length;
  };
  const object = (number: number, body: Uint8Array[] | string) => {
    offsets[number] = length;
    push(ascii(`${number} 0 obj\n`));
    if (typeof body === "string") push(ascii(body));
    else for (const piece of body) push(piece);
    push(ascii("\nendobj\n"));
  };
  const drawing = `q ${width} 0 0 ${height} 0 0 cm /Im0 Do Q`;
  push(ascii("%PDF-1.4\n"));
  object(1, "<< /Type /Catalog /Pages 2 0 R >>");
  object(2, "<< /Type /Pages /Kids [3 0 R] /Count 1 >>");
  object(3, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${width} ${height}] /Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>`);
  object(4, [
    ascii(`<< /Type /XObject /Subtype /Image /Width ${width} /Height ${height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.length} >>\nstream\n`),
    jpeg,
    ascii("\nendstream"),
  ]);
  object(5, `<< /Length ${drawing.length} >>\nstream\n${drawing}\nendstream`);
  const xref = length;
  const rows = offsets.slice(1).map((offset) => `${String(offset).padStart(10, "0")} 00000 n \n`);
  push(ascii(`xref\n0 ${offsets.length}\n0000000000 65535 f \n${rows.join("")}trailer\n<< /Size ${offsets.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`));
  const out = new Uint8Array(length);
  let at = 0;
  for (const part of parts) {
    out.set(part, at);
    at += part.length;
  }
  return out;
}

/** The file's name with another extension. */
export const renamed = (name: string, extension: string) => `${name.replace(/\.[^.]+$/, "")}.${extension}`;

/** Draws a picture again as a JPEG; compressed pictures are at most 1600 pixels wide and of lower quality. */
async function redraw(file: File, compress: boolean): Promise<{ jpeg: Uint8Array; width: number; height: number }> {
  const bitmap = await createImageBitmap(file);
  const scale = compress ? Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height)) : 1;
  const width = Math.max(1, Math.round(bitmap.width * scale));
  const height = Math.max(1, Math.round(bitmap.height * scale));
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("This browser cannot convert pictures.");
  context.fillStyle = "#ffffff";
  context.fillRect(0, 0, width, height);
  context.drawImage(bitmap, 0, 0, width, height);
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", compress ? 0.6 : 0.92));
  if (!blob) throw new Error("This browser cannot convert pictures.");
  return { jpeg: new Uint8Array(await blob.arrayBuffer()), width, height };
}

/** The file as it is sent, after "Save As PDF" and "Compress". */
export async function prepareFile(file: File, options: { pdf: boolean; compress: boolean }): Promise<Prepared> {
  if (isPicture(file) && (options.pdf || options.compress)) {
    const { jpeg, width, height } = await redraw(file, options.compress);
    if (options.pdf) return { name: renamed(file.name, "pdf"), type: "application/pdf", bytes: jpegToPdf(jpeg, width, height) };
    return { name: renamed(file.name, "jpg"), type: "image/jpeg", bytes: jpeg };
  }
  return { name: file.name, type: file.type || "application/pdf", bytes: new Uint8Array(await file.arrayBuffer()) };
}

export function base64Of(bytes: Uint8Array): string {
  let text = "";
  for (let at = 0; at < bytes.length; at += 0x8000) text += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
  return btoa(text);
}
