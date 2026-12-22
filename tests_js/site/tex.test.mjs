import assert from "node:assert/strict";
import { test } from "node:test";
import { readTex, splitTex } from "../../site/js/core/tex.js";

const show = (n) => (typeof n.children === "string" ? n.children : `${n.tag}[${n.children.map(show).join(" ")}]`);
const read = (source) => readTex(source)?.map(show).join(" ") ?? null;

test("formulas students meet are understood", () => {
  for (const [source, expected] of [
    [" f(x) = 10^{(x + 3)} ", "f ( x ) = msup[10 mrow[( x + 3 )]]"],
    [String.raw`\left( 10^{x} \right) \left(1000 \right)`, "mrow[( msup[10 x] )] mrow[( 1000 )]"],
    ["x^12", "msup[x 1] 2"],
    [String.raw`\frac12`, "mfrac[1 2]"],
    [String.raw`\frac{a}{b}`, "mfrac[a b]"],
    [String.raw`\sqrt[3]{x}`, "mroot[x 3]"],
    [String.raw`x_1^2`, "msubsup[x 1 2]"],
    [String.raw`x\in\mathbb{R}`, "x ∈ ℝ"],
    [String.raw`\begin{pmatrix}1&2\\3&4\end{pmatrix}`, "mrow[( mtable[mtr[mtd[1] mtd[2]] mtr[mtd[3] mtd[4]]] )]"],
  ]) assert.equal(read(source), expected, source);
});

test("a formula that isn't fully understood is left as written", () => {
  for (const source of [String.raw`\foo{x}`, "x^", "{", "}", "x^2^3", String.raw`a\\b`, String.raw`\left( x`, String.raw`\href{javascript:alert(1)}{x}`, String.raw`\begin{array}{c|c}1&2\end{array}`, "x".repeat(6000)]) assert.equal(readTex(source), null, source.slice(0, 40));
});

test("only marked formulas count, and money doesn't", () => {
  assert.deepEqual(splitTex(String.raw`a \(x\) b`).map((p) => p.tex ?? p.text), ["a ", "x", " b"]);
  assert.equal(splitTex("R5, $5 or $6").length, 1);
  assert.equal(splitTex(String.raw`never \( closed`).map((p) => p.text).join(""), String.raw`never \( closed`);
});

test("hostile input ends quickly", () => {
  const from = Date.now();
  splitTex("\\(".repeat(500000));
  readTex("{".repeat(5000));
  readTex("\\frac".repeat(1000));
  assert.ok(Date.now() - from < 2000);
});
