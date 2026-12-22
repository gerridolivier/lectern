import { showable } from "./errors.js";
import { withoutTricks } from "./text.js";

// Course files. They are saved to the device, never opened on Lectern's
// origin: a blob page shares our origin, so an HTML or SVG file from a course
// could read the sign-in token. PDFs are the one exception, see previewPdf.
// No SVG: opened on its own, an SVG is a page on our origin.
const IMAGE = /^image\/(png|jpeg|gif|webp|avif|bmp)$/i;
const MAX_IMAGES = 200; // different images per page
const MAX_LOADING = 3; // leaves room for the pages' own requests

const newPage = () => ({ urls: new Map(), waiting: [], loading: 0, over: false });
let page = newPage();

// Shortens the name but never the ending, so ".html.pdf" can't become ".html".
export function safeFileName(name) {
  const clean = withoutTricks(name || "file").replace(/[/\\:*?"<>|]/g, "_").trim() || "file";
  const dot = clean.lastIndexOf(".");
  const ending = dot > 0 && clean.length - dot <= 20 ? clean.slice(dot) : "";
  return clean.slice(0, clean.length - ending.length).slice(0, 180) + ending;
}

export async function downloadFile(client, file) {
  const blob = await client.file(file.url);
  const url = URL.createObjectURL(new Blob([blob], { type: "application/octet-stream" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = safeFileName(file.name);
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

// Shows a PDF inside the page. The type is always set to PDF here, whatever
// Moodle called it, so the browser hands it to its PDF viewer and never reads
// it as a web page. Files that don't start like a PDF are refused.
export const canPreviewPdf = () => navigator.pdfViewerEnabled === true;

export async function previewPdf(client, file) {
  const mine = page;
  const blob = await client.file(file.url);
  if (!(await blob.slice(0, 1024).text()).includes("%PDF-")) throw showable("That file isn't a readable PDF. Download it instead.");
  const url = URL.createObjectURL(new Blob([blob], { type: "application/pdf" }));
  if (mine.over) {
    URL.revokeObjectURL(url);
    throw new Error("page closed");
  }
  mine.urls.set(url, Promise.resolve(url)); // released with the page
  const frame = document.createElement("iframe");
  frame.className = "pdf";
  frame.title = `Preview: ${withoutTricks(file.name)}`;
  frame.src = url;
  return frame;
}

async function loadImage(mine, client, fileUrl) {
  if (mine.loading >= MAX_LOADING) await new Promise((resolve) => mine.waiting.push(resolve));
  else mine.loading++;
  try {
    if (mine.over) throw new Error("page closed");
    const blob = await client.file(fileUrl);
    if (mine.over || !IMAGE.test(blob.type)) throw new Error("not shown");
    return URL.createObjectURL(blob);
  } finally {
    const next = mine.waiting.shift();
    if (next) next();
    else mine.loading--;
  }
}

// The same image used many times on a page is fetched once.
export async function showImage(client, fileUrl, img) {
  const mine = page;
  if (!mine.urls.has(fileUrl)) {
    if (mine.urls.size >= MAX_IMAGES) throw new Error("too many images");
    mine.urls.set(fileUrl, loadImage(mine, client, fileUrl));
  }
  img.src = await mine.urls.get(fileUrl);
}

export function releasePageImages() {
  page.over = true;
  for (const url of page.urls.values()) url.then(URL.revokeObjectURL, () => {});
  page = newPage();
}
