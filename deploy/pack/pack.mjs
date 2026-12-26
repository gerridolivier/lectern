// Packs site/ into dist/, which is what gets published. The scripts in site/js
// become one file, so a visit makes about 10 requests instead of 65. Everything
// else is copied as it is. site/ still runs by itself, without this.
//   cd deploy/pack && npm ci --ignore-scripts && npm run pack
import { cp, mkdir, readdir, readFile, rm } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const at = (path) => fileURLToPath(new URL(`../../${path}`, import.meta.url));
const SITE = at("site");
const DIST = at("dist");
const NOT_PUBLISHED = new Set((await readFile(`${SITE}/.assetsignore`, "utf8")).split("\n").map((line) => line.trim()).filter(Boolean));

await rm(DIST, { recursive: true, force: true });
await mkdir(DIST);
for (const name of await readdir(SITE)) {
  if (name === "js" || name === ".DS_Store" || name === ".assetsignore" || NOT_PUBLISHED.has(name)) continue;
  await cp(`${SITE}/${name}`, `${DIST}/${name}`, { recursive: true });
}
const { metafile } = await build({
  entryPoints: [`${SITE}/js/main.js`],
  outfile: `${DIST}/js/main.js`,
  bundle: true,
  minify: true,
  format: "esm",
  target: "es2022",
  charset: "utf8",
  legalComments: "none",
  metafile: true,
  absWorkingDir: at("."),
  logLevel: "warning",
});

// A file nobody imports would be missing from the packed site without a word.
const packed = new Set(Object.keys(metafile.inputs));
const all = (await readdir(`${SITE}/js`, { recursive: true })).filter((name) => name.endsWith(".js"));
const missing = all.filter((name) => !packed.has(`site/js/${name}`));
if (missing.length || packed.size !== all.length) throw new Error(`Not packed as expected: ${missing.join(", ") || "extra files"}`);
console.log(`Packed ${all.length} scripts into one: ${Math.round(Object.values(metafile.outputs)[0].bytes / 1024)} KB`);
