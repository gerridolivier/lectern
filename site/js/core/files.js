import { withoutTricks } from "./text.js";

// Course files. They are saved to the device, never opened on Lectern's
// origin: a blob page shares our origin, so an HTML or SVG file from a course
// could read the sign-in token.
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
