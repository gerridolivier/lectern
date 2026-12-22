// Formulas written as TeX, such as \( x^{2} \), turned into MathML, which
// browsers draw themselves. This covers what school and university maths
// usually needs. Anything else gives null and is shown as written: in a quiz,
// a formula drawn wrongly is worse than one that isn't drawn.
const MATH_NS = "http://www.w3.org/1998/Math/MathML";
const MAX_LENGTH = 5000;
const MAX_NESTING = 40;

const table = (text) => Object.fromEntries(text.trim().split(/\s+/).map((pair) => pair.split("=")));
const LETTERS = table(`alpha=α beta=β gamma=γ delta=δ epsilon=ϵ varepsilon=ε zeta=ζ eta=η theta=θ vartheta=ϑ iota=ι kappa=κ
  lambda=λ mu=μ nu=ν xi=ξ omicron=ο pi=π varpi=ϖ rho=ρ varrho=ϱ sigma=σ varsigma=ς tau=τ upsilon=υ phi=ϕ varphi=φ chi=χ psi=ψ omega=ω
  ell=ℓ hbar=ℏ imath=ı jmath=ȷ partial=∂ wp=℘ Re=ℜ Im=ℑ aleph=ℵ`);
const UPRIGHT = table(`Gamma=Γ Delta=Δ Theta=Θ Lambda=Λ Xi=Ξ Pi=Π Sigma=Σ Upsilon=Υ Phi=Φ Psi=Ψ Omega=Ω
  infty=∞ emptyset=∅ varnothing=∅ nabla=∇ degree=° angle=∠ triangle=△ square=□ top=⊤ bot=⊥ ldots=… dots=… dotsc=… dotsb=⋯ cdots=⋯ vdots=⋮ ddots=⋱`);
const OPERATORS = table(`times=× cdot=⋅ div=÷ pm=± mp=∓ ast=∗ star=⋆ circ=∘ bullet=∙ oplus=⊕ ominus=⊖ otimes=⊗ odot=⊙ cup=∪ cap=∩ setminus=∖ wedge=∧ land=∧ vee=∨ lor=∨
  leq=≤ le=≤ geq=≥ ge=≥ leqslant=⩽ geqslant=⩾ neq=≠ ne=≠ equiv=≡ approx=≈ sim=∼ simeq=≃ cong=≅ propto=∝ ll=≪ gg=≫ prec=≺ succ=≻ doteq=≐
  in=∈ notin=∉ ni=∋ subset=⊂ supset=⊃ subseteq=⊆ supseteq=⊇ subsetneq=⊊ nsubseteq=⊈ mid=∣ nmid=∤ parallel=∥ perp=⟂ models=⊨ vdash=⊢
  to=→ rightarrow=→ leftarrow=← gets=← leftrightarrow=↔ Rightarrow=⇒ Leftarrow=⇐ Leftrightarrow=⇔ implies=⟹ impliedby=⟸ iff=⟺ mapsto=↦
  longrightarrow=⟶ longleftarrow=⟵ Longrightarrow=⟹ Longleftrightarrow=⟺ uparrow=↑ downarrow=↓ updownarrow=↕ nearrow=↗ searrow=↘ rightleftharpoons=⇌ hookrightarrow=↪
  forall=∀ exists=∃ nexists=∄ neg=¬ lnot=¬ therefore=∴ because=∵ colon=: prime=′`);
const BIG = table("sum=∑ prod=∏ coprod=∐ bigcup=⋃ bigcap=⋂ bigoplus=⨁ bigotimes=⨂ bigvee=⋁ bigwedge=⋀");
const INTEGRALS = table("int=∫ iint=∬ iiint=∭ oint=∮");
const FUNCTIONS = new Set(("sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh coth log ln lg exp arg deg dim ker hom").split(" "));
const LIMITS = new Set("lim limsup liminf max min sup inf det gcd Pr".split(" "));
const DELIMITERS = { ...table("lbrace={ rbrace=} langle=⟨ rangle=⟩ lvert=| rvert=| vert=| lVert=‖ rVert=‖ Vert=‖ lfloor=⌊ rfloor=⌋ lceil=⌈ rceil=⌉ lbrack=[ rbrack=] backslash=\\ uparrow=↑ downarrow=↓"), "{": "{", "}": "}", "|": "‖" };
const ACCENTS = table("hat=^ widehat=^ bar=¯ overline=¯ vec=→ overrightarrow=→ overleftarrow=← dot=˙ ddot=¨ tilde=~ widetilde=~ check=ˇ breve=˘ overbrace=⏞");
const WIDE = new Set("widehat overline overrightarrow overleftarrow widetilde overbrace underline underbrace".split(" "));
const SPACES = { ",": "0.167em", ":": "0.222em", ">": "0.222em", ";": "0.278em", " ": "0.25em", "!": "", quad: "1em", qquad: "2em", enspace: "0.5em", thinspace: "0.167em" };
const SIZES = { big: "1.2em", Big: "1.8em", bigg: "2.4em", Bigg: "3em" };
const FENCES = { matrix: "", smallmatrix: "", pmatrix: "()", bmatrix: "[]", Bmatrix: "{}", vmatrix: "||", Vmatrix: "‖‖" };
const ALIGNED = new Set("aligned align align* split eqnarray eqnarray*".split(" "));
const PLAIN = new Set("equation equation* gathered gather gather*".split(" "));

// Bold, double-struck and script letters are characters of their own.
const STYLES = { bold: [0x1d400, 0x1d41a, 0x1d7ce], italicBold: [0x1d468, 0x1d482, 0x1d7ce], double: [0x1d538, 0x1d552, 0x1d7d8], script: [0x1d49c, 0x1d4b6], sans: [0x1d5a0, 0x1d5ba, 0x1d7e2], mono: [0x1d670, 0x1d68a, 0x1d7f6], fraktur: [0x1d504, 0x1d51e] };
const HOLES = { double: table("C=ℂ H=ℍ N=ℕ P=ℙ Q=ℚ R=ℝ Z=ℤ"), script: table("B=ℬ E=ℰ F=ℱ H=ℋ I=ℐ L=ℒ M=ℳ R=ℛ e=ℯ g=ℊ o=ℴ"), fraktur: table("C=ℭ H=ℌ I=ℑ R=ℜ Z=ℨ") };
const COMMAND_STYLES = { mathbf: "bold", textbf: "bold", boldsymbol: "italicBold", bm: "italicBold", mathbb: "double", mathcal: "script", mathscr: "script", mathsf: "sans", mathtt: "mono", mathfrak: "fraktur" };

function styled(char, style) {
  if (HOLES[style]?.[char]) return HOLES[style][char];
  const [upper, lower, digit] = STYLES[style];
  if (/[A-Z]/.test(char)) return String.fromCodePoint(upper + char.charCodeAt(0) - 65);
  if (/[a-z]/.test(char)) return String.fromCodePoint(lower + char.charCodeAt(0) - 97);
  if (/[0-9]/.test(char) && digit) return String.fromCodePoint(digit + Number(char));
  return null;
}

const node = (tag, children, attributes = {}) => ({ tag, children, attributes });
const mo = (text, attributes) => node("mo", text, attributes);
const row = (children) => (children.length === 1 ? children[0] : node("mrow", children));
const space = (width) => node("mspace", [], { width });
const fence = (text) => (text ? mo(text, { fence: "true", stretchy: "true", symmetric: "true" }) : null);

class Unsupported extends Error {}
const refuse = () => { throw new Unsupported(); };

class Parser {
  constructor(source) {
    this.source = source.replace(/[\u00a0\s]+/g, " ");
    this.at = 0;
    this.nesting = 0;
  }

  skip() {
    while (this.source[this.at] === " ") this.at++;
  }

  // The next token without taking it: "\name", "\," or one character.
  peek() {
    this.skip();
    if (this.at >= this.source.length) return null;
    if (this.source[this.at] !== "\\") return String.fromCodePoint(this.source.codePointAt(this.at));
    const word = /^\\(?:[a-zA-Z]+|.)/.exec(this.source.slice(this.at, this.at + 30));
    return word ? word[0] : refuse();
  }

  take() {
    const token = this.peek() ?? refuse();
    this.at += token.length;
    return token;
  }

  expect(token) {
    if (this.take() !== token) refuse();
  }

  // {…} exactly as written, for text and names.
  raw() {
    this.expect("{");
    let depth = 1;
    const from = this.at;
    for (; this.at < this.source.length; this.at++) {
      const char = this.source[this.at];
      if (char === "\\") this.at++;
      else if (char === "{") depth++;
      else if (char === "}" && --depth === 0) return this.source.slice(from, this.at++);
    }
    return refuse();
  }

  words() {
    const text = this.raw().replace(/\\([%$#&_{} ])/g, "$1");
    return /[\\$]/.test(text) ? refuse() : text.replace(/[{}]/g, "").replace(/ /g, "\u00a0");
  }

  // A sequence up to one of `stops`, which is left for the caller.
  sequence(stops) {
    if (++this.nesting > MAX_NESTING) refuse();
    const out = [];
    for (;;) {
      const token = this.peek();
      if (token === null || stops.includes(token)) break;
      if (token === "\\over" || token === "\\choose") {
        this.take();
        const above = row(out.splice(0));
        const below = row(this.sequence(stops));
        out.push(token === "\\over" ? node("mfrac", [above, below]) : this.binomial(above, below));
        break;
      }
      const item = this.scripted(out);
      if (item) out.push(item);
    }
    this.nesting--;
    return out;
  }

  group(stops) {
    return row(this.sequence(stops));
  }

  // One argument: {…}, or a single symbol.
  argument() {
    if (this.peek() === "{") {
      this.take();
      const inside = this.group(["}"]);
      this.expect("}");
      return inside;
    }
    if (["}", "^", "_", "&", "\\\\", "\\right", "\\end", null].includes(this.peek())) refuse();
    // Without braces only one digit counts: x^12 is x¹2, and \frac12 is ½.
    if (/[0-9]/.test(this.peek())) return node("mn", this.take());
    if (++this.nesting > MAX_NESTING) refuse();
    const item = this.atom([]) ?? refuse();
    this.nesting--;
    return item;
  }

  // A symbol with whatever stands above and below it.
  scripted(before) {
    const token = this.peek();
    let base = token === "^" || token === "_" || token === "'" ? node("mrow", []) : this.atom(before);
    if (!base) return null;
    let below = null;
    const above = [];
    let raised = false;
    let stacked = Boolean(base.limits);
    for (;;) {
      const next = this.peek();
      if (next === "\\limits" || next === "\\nolimits") {
        this.take();
        stacked = next === "\\limits";
      } else if (next === "'") {
        this.take();
        if (raised) refuse();
        above.push(mo("′"));
      } else if (next === "^") {
        this.take();
        if (raised) refuse();
        raised = true;
        above.push(this.argument());
      } else if (next === "_") {
        this.take();
        if (below) refuse();
        below = this.argument();
      } else break;
    }
    const isFunction = base.isFunction;
    if (above.length || below) {
      const top = above.length ? row(above) : null;
      if (stacked) base = top && below ? node("munderover", [base, below, top]) : top ? node("mover", [base, top]) : node("munder", [base, below]);
      else base = top && below ? node("msubsup", [base, below, top]) : top ? node("msup", [base, top]) : node("msub", [base, below]);
    }
    // "sin x" needs a gap, "sin(x)" doesn't.
    const next = this.peek();
    if (isFunction && next !== null && !["(", "[", "{", "}", ")", "\\left", ",", "=", "+", "-", "&", "\\right", "\\\\", "\\end"].includes(next)) return node("mrow", [base, space("0.167em")]);
    return base;
  }

  delimiter() {
    const token = this.take();
    if (token === ".") return "";
    if ("()[]|/".includes(token)) return token;
    if (token === "<") return "⟨";
    if (token === ">") return "⟩";
    return token[0] === "\\" && Object.hasOwn(DELIMITERS, token.slice(1)) ? DELIMITERS[token.slice(1)] : refuse();
  }

  binomial(above, below) {
    return node("mrow", [fence("("), node("mfrac", [above, below], { linethickness: "0" }), fence(")")]);
  }

  atom(before) {
    const token = this.take();
    if (token === "{") {
      const inside = this.group(["}"]);
      this.expect("}");
      return inside.tag === "mrow" ? inside : node("mrow", [inside]);
    }
    if (/[0-9]/.test(token) || (token === "." && /[0-9]/.test(this.source[this.at] ?? ""))) {
      const rest = /^[0-9]*(?:\.[0-9]+)?/.exec(this.source.slice(this.at))[0];
      this.at += rest.length;
      return node("mn", token + rest);
    }
    if (/^\p{L}$/u.test(token)) return node("mi", token);
    if (token[0] !== "\\") return this.symbol(token, before);
    return this.command(token.slice(1), before);
  }

  // After nothing, or after another operator, + and − belong to what follows.
  sign(text, before) {
    const last = before.at(-1);
    const unary = !last || (last.tag === "mo" && !/^[)\]}|‖⟩!′]$/.test(last.children));
    return mo(text, unary ? { form: "prefix", lspace: "0em", rspace: "0em" } : { form: "infix" });
  }

  symbol(token, before) {
    if (token === "+") return this.sign("+", before);
    if (token === "-" || token === "−") return this.sign("−", before);
    if ("()[]".includes(token)) return mo(token, { stretchy: "false" });
    if (token === "|") return mo("|", { stretchy: "false", lspace: "0em", rspace: "0em" });
    if (token === "/") return mo("/", { lspace: "0em", rspace: "0em" });
    if (token === "*") return mo("∗");
    if (token === "~") return space("0.25em");
    if ("=<>,;:!.?".includes(token)) return mo(token);
    // Symbols typed directly, such as ≤ or π.
    if (/^[\p{Sm}\p{So}°…·×÷±′]$/u.test(token)) return mo(token);
    return refuse();
  }

  command(name, before) {
    const has = (list) => Object.hasOwn(list, name);
    if (has(LETTERS)) return node("mi", LETTERS[name]);
    if (has(UPRIGHT)) return node("mi", UPRIGHT[name], { mathvariant: "normal" });
    if (name === "pm" || name === "mp") return this.sign(OPERATORS[name], before);
    if (has(OPERATORS)) return mo(OPERATORS[name]);
    if (has(BIG)) return { ...mo(BIG[name], { largeop: "true", movablelimits: "true" }), limits: true };
    if (has(INTEGRALS)) return mo(INTEGRALS[name], { largeop: "true" });
    if (FUNCTIONS.has(name)) return { ...node("mi", name), isFunction: true };
    if (LIMITS.has(name)) return { ...mo(name.replace(/^lim(?=.)/, "lim\u2009"), { movablelimits: "true", lspace: "0em", rspace: "0.167em" }), limits: true };
    if (has(SPACES)) return SPACES[name] ? space(SPACES[name]) : null;
    if (has(DELIMITERS)) return mo(DELIMITERS[name], { stretchy: "false" });
    if ("%$#&_".includes(name)) return node("mi", name, { mathvariant: "normal" });
    if (has(COMMAND_STYLES)) return this.restyle(COMMAND_STYLES[name]);
    if (has(ACCENTS)) return node("mover", [this.argument(), mo(ACCENTS[name], { stretchy: String(WIDE.has(name)) })], { accent: "true" });
    if (/^(?:big|Big|bigg|Bigg)[lrm]?$/.test(name)) {
      const size = SIZES[name.replace(/[lrm]$/, "")];
      const text = this.delimiter();
      return text ? mo(text, { stretchy: "true", symmetric: "true", minsize: size, maxsize: size, lspace: "0em", rspace: "0em" }) : null;
    }
    switch (name) {
      case "frac": case "cfrac": return node("mfrac", [this.argument(), this.argument()]);
      case "dfrac": return node("mstyle", [node("mfrac", [this.argument(), this.argument()])], { displaystyle: "true" });
      case "tfrac": return node("mstyle", [node("mfrac", [this.argument(), this.argument()])], { displaystyle: "false", scriptlevel: "0" });
      case "binom": case "dbinom": case "tbinom": return this.binomial(this.argument(), this.argument());
      case "sqrt": {
        if (this.peek() !== "[") return node("msqrt", [this.argument()]);
        this.take();
        const index = this.group(["]"]);
        this.expect("]");
        return node("mroot", [this.argument(), index]);
      }
      case "text": case "textrm": case "textnormal": case "mbox": case "textit": case "textsf": return node("mtext", this.words());
      case "mathrm": case "mathit": case "operatorname": {
        const text = this.raw();
        if (/^[A-Za-z0-9 ]+$/.test(text)) {
          const item = node("mi", text.replace(/ /g, ""), name === "mathit" ? { mathvariant: "italic" } : { mathvariant: "normal" });
          return name === "operatorname" ? { ...item, isFunction: true } : name === "mathit" && text.length > 1 ? refuse() : item;
        }
        return refuse();
      }
      case "left": return this.fenced();
      case "underline": return node("munder", [this.argument(), mo("_", { stretchy: "true" })], { accentunder: "true" });
      case "underbrace": return { ...node("munder", [this.argument(), mo("⏟", { stretchy: "true" })]), limits: true };
      case "overset": case "stackrel": { const top = this.argument(); return node("mover", [this.argument(), top]); }
      case "underset": { const below = this.argument(); return node("munder", [this.argument(), below]); }
      case "phantom": return node("mphantom", [this.argument()]);
      case "bmod": return mo("mod", { lspace: "0.222em", rspace: "0.222em" });
      case "pmod": return node("mrow", [space("1em"), mo("(", { stretchy: "false" }), node("mi", "mod"), space("0.333em"), this.argument(), mo(")", { stretchy: "false" })]);
      case "not": {
        const text = { "=": "≠", "<": "≮", ">": "≯", "\\in": "∉", "\\subset": "⊄", "\\subseteq": "⊈", "\\equiv": "≢", "\\exists": "∄", "\\mid": "∤", "\\parallel": "∦", "\\approx": "≉" }[this.take()];
        return text ? mo(text) : refuse();
      }
      case "displaystyle": case "textstyle": {
        const rest = this.sequence(["}", "&", "\\\\", "\\right", "\\end", "]"]);
        return node("mstyle", rest, { displaystyle: String(name === "displaystyle"), scriptlevel: "0" });
      }
      case "begin": return this.environment(this.raw());
      default: return refuse();
    }
  }

  restyle(style) {
    const change = (item) => {
      if (Array.isArray(item.children)) return { ...item, children: item.children.map(change) };
      if (item.tag !== "mi" && item.tag !== "mn") return item;
      const text = [...item.children].map((char) => styled(char, style));
      // Greek and other symbols have no simple bold form here.
      return text.includes(null) ? refuse() : { ...item, children: text.join(""), attributes: { ...item.attributes, mathvariant: "normal" } };
    };
    return change(this.argument());
  }

  fenced() {
    const parts = [fence(this.delimiter())];
    for (;;) {
      parts.push(...this.sequence(["\\right", "\\middle"]));
      const end = this.take();
      if (end !== "\\right" && end !== "\\middle") refuse();
      parts.push(fence(this.delimiter()));
      if (end === "\\right") return node("mrow", parts.filter(Boolean));
    }
  }

  environment(name) {
    const isArray = name === "array";
    const isCases = name === "cases";
    if (!isArray && !isCases && !Object.hasOwn(FENCES, name) && !ALIGNED.has(name) && !PLAIN.has(name)) refuse();
    let columns = "";
    if (isArray) {
      columns = this.raw().replace(/ /g, "");
      if (!/^[lcr]+$/.test(columns)) refuse(); // lines between columns carry meaning
    }
    const side = (i) => (isArray ? columns[i] ?? "c" : isCases ? "l" : ALIGNED.has(name) ? "rl"[i % 2] : "c");
    const rows = [[]];
    for (;;) {
      const cells = rows.at(-1);
      const align = { l: "left", c: "center", r: "right" }[side(cells.length)];
      cells.push(node("mtd", this.sequence(["&", "\\\\", "\\end"]), { columnalign: align, class: align }));
      const end = this.take();
      if (end === "\\\\") {
        const gap = /^ ?\[-?[0-9.]+ ?[a-z]{2}\]/.exec(this.source.slice(this.at));
        if (gap) this.at += gap[0].length;
        rows.push([]);
      } else if (end === "\\end") break;
      else if (end !== "&") refuse();
    }
    if (this.raw() !== name) refuse();
    const last = rows.at(-1);
    if (rows.length > 1 && last.length === 1 && !last[0].children.length) rows.pop();
    const body = node("mtable", rows.map((cells) => node("mtr", cells)), ALIGNED.has(name) || PLAIN.has(name) ? { displaystyle: "true", class: "aligned" } : {});
    const [open, close] = isCases ? ["{", ""] : [...(FENCES[name] ?? "")];
    return open ? node("mrow", [fence(open), body, fence(close)].filter(Boolean)) : body;
  }
}

// A tree of {tag, children, attributes}, or null when it isn't understood.
export function readTex(source) {
  if (source.length > MAX_LENGTH) return null;
  const parser = new Parser(source);
  try {
    const items = parser.sequence([]);
    return items.length ? items : null;
  } catch (error) {
    if (error instanceof Unsupported) return null;
    throw error;
  }
}

function build({ tag, children, attributes }) {
  const element = document.createElementNS(MATH_NS, tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  if (typeof children === "string") element.textContent = children;
  else element.append(...children.map(build));
  return element;
}

// Splits text at \(…\), \[…\], $$…$$ and \begin{…}…\end{…}. A single $ is
// left alone, because it is usually money.
export function splitTex(text) {
  const parts = [];
  const never = new Set(); // endings that don't come any more
  let from = 0;
  for (const match of text.matchAll(/\\\(|\\\[|\$\$|\\begin\{([a-z]+\*?)\}/g)) {
    if (match.index < from) continue;
    const [open, name] = match;
    const close = open === "\\(" ? "\\)" : open === "\\[" ? "\\]" : open === "$$" ? "$$" : `\\end{${name}}`;
    if (never.has(close)) continue;
    const start = match.index + open.length;
    const end = text.indexOf(close, start);
    if (end < 0) {
      never.add(close);
      continue;
    }
    if (match.index > from) parts.push({ text: text.slice(from, match.index) });
    from = end + close.length;
    const whole = text.slice(match.index, from);
    parts.push({ text: whole, tex: name ? whole : text.slice(start, end), block: open !== "\\(" });
  }
  if (from < text.length) parts.push({ text: text.slice(from) });
  return parts;
}

// Adds text to a page, with the formulas in it drawn.
export function appendText(into, text) {
  if (!/\\[([b]|\$\$/.test(text)) return into.append(text);
  for (const part of splitTex(text)) {
    const tree = part.tex === undefined ? null : readTex(part.tex);
    if (!tree) into.append(part.text);
    else into.append(build(node("math", [node("mrow", tree)], part.block ? { display: "block" } : {})));
  }
}
