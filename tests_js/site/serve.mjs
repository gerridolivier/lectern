// Local server for site/ that sends the real headers from site/_headers.
// SITE_DIR=dist serves the packed copy instead (see deploy/pack).
import { createServer } from "node:http";
import { readFileSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { extname, resolve, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = fileURLToPath(new URL(`../../${process.env.SITE_DIR || "site"}/`, import.meta.url));
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8" };

const readHeaders = () => Object.fromEntries(
  readFileSync(ROOT + "_headers", "utf8").split("\n").filter((l) => /^ {2}\S/.test(l))
    .map((l) => [l.slice(0, l.indexOf(":")).trim(), l.slice(l.indexOf(":") + 1).trim()]),
);
export const headers = readHeaders();

export function start(port = 0) {
  const server = createServer(async (req, res) => {
    let path = null;
    const headers = readHeaders(); // the pages change while this runs, so the rules must too
    try {
      const name = decodeURIComponent(new URL(req.url, "http://x").pathname);
      path = resolve(ROOT, "." + (name === "/" ? "/index.html" : name));
      if (!path.startsWith(resolve(ROOT) + sep) || !TYPES[extname(path)]) throw new Error();
      const body = await readFile(path);
      res.writeHead(200, { ...headers, "Content-Type": TYPES[extname(path)] }).end(body);
    } catch {
      res.writeHead(404, headers).end("Not found");
    }
  });
  return new Promise((done) => server.listen(port, "127.0.0.1", () => done(server)));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const server = await start(Number(process.env.PORT) || 8820);
  console.log(`Lectern site: http://127.0.0.1:${server.address().port}`);
}
