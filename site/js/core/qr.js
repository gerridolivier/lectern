// Draws a QR code (ISO/IEC 18004) as rows of true (dark) and false. Only what
// Lectern needs: bytes, error correction level L, versions 1 to 20. Written
// here so a sign-in never passes through somebody else's code.
const CHECK = [7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28, 28]; // check bytes in each block
const BLOCKS = [1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 6, 6, 6, 6, 7, 8];

const EXP = [];
const LOG = [];
for (let i = 0, x = 1; i < 255; i++) {
  EXP[i] = x;
  LOG[x] = i;
  x = (x << 1) ^ (x & 128 ? 0x11d : 0);
}
const times = (a, b) => (a && b ? EXP[(LOG[a] + LOG[b]) % 255] : 0);

function checkBytes(data, count) {
  let factor = [1];
  for (let i = 0; i < count; i++) {
    factor = [...factor, 0].map((value, at) => value ^ (at ? times(factor[at - 1], EXP[i]) : 0));
  }
  const rest = Array(count).fill(0);
  for (const byte of data) {
    const lead = byte ^ rest.shift();
    rest.push(0);
    for (let i = 0; i < count; i++) rest[i] ^= times(factor[i + 1], lead);
  }
  return rest;
}

// How many bytes a version holds, before error correction is taken off.
function totalBytes(version) {
  const lines = version > 1 ? Math.floor(version / 7) + 2 : 0;
  let bits = (16 * version + 128) * version + 64;
  if (lines) bits -= (25 * lines - 10) * lines - 55;
  if (version >= 7) bits -= 36;
  return bits >> 3;
}

function centres(version) {
  if (version === 1) return [];
  const count = Math.floor(version / 7) + 2;
  const step = Math.ceil((version * 4 + 4) / (count * 2 - 2)) * 2;
  return [6, ...Array.from({ length: count - 1 }, (_, i) => version * 4 + 10 - (count - 2 - i) * step)];
}

// Appends the check bits of a cyclic code, for the format and version marks.
function withCheck(value, bits, generator) {
  let rest = value;
  for (let i = 0; i < bits; i++) rest = (rest << 1) ^ ((rest >> (bits - 1)) & 1 ? generator : 0);
  return (value << bits) | rest;
}

function codewords(bytes, version) {
  const total = totalBytes(version);
  const [check, blocks] = [CHECK[version - 1], BLOCKS[version - 1]];
  const room = total - check * blocks;
  const bits = [];
  const put = (value, length) => { for (let i = length - 1; i >= 0; i--) bits.push((value >> i) & 1); };
  put(4, 4);
  put(bytes.length, version < 10 ? 8 : 16);
  for (const byte of bytes) put(byte, 8);
  put(0, Math.min(4, room * 8 - bits.length));
  while (bits.length % 8) bits.push(0);
  const data = [];
  for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(""), 2));
  for (let pad = 0xec; data.length < room; pad ^= 0xec ^ 0x11) data.push(pad);

  const short = Math.floor(room / blocks);
  const longer = room % blocks;
  const parts = [];
  for (let i = 0, at = 0; i < blocks; i++) {
    const size = short + (i >= blocks - longer ? 1 : 0);
    parts.push(data.slice(at, at + size));
    at += size;
  }
  const checks = parts.map((part) => checkBytes(part, check));
  const out = [];
  for (let i = 0; i <= short; i++) for (const part of parts) if (i < part.length) out.push(part[i]);
  for (let i = 0; i < check; i++) for (const part of checks) out.push(part[i]);
  return out;
}

const MASKS = [
  (x, y) => (x + y) % 2, (x, y) => y % 2, (x) => x % 3, (x, y) => (x + y) % 3,
  (x, y) => (Math.floor(x / 3) + Math.floor(y / 2)) % 2, (x, y) => ((x * y) % 2) + ((x * y) % 3),
  (x, y) => (((x * y) % 2) + ((x * y) % 3)) % 2, (x, y) => (((x + y) % 2) + ((x * y) % 3)) % 2,
];

// The standard's score for patterns that are hard to scan. Lower is better.
function penalty(cells) {
  const size = cells.length;
  let score = 0;
  let dark = 0;
  for (const lines of [cells, cells.map((_, x) => cells.map((row) => row[x]))]) {
    for (const line of lines) {
      const text = line.map(Number).join("");
      for (const run of text.match(/0{5,}|1{5,}/g) || []) score += run.length - 2;
      for (let i = 0; i + 11 <= size; i++) if (["10111010000", "00001011101"].includes(text.slice(i, i + 11))) score += 40;
    }
  }
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    dark += cells[y][x];
    if (x && y && cells[y][x] === cells[y - 1][x] && cells[y][x] === cells[y][x - 1] && cells[y][x] === cells[y - 1][x - 1]) score += 3;
  }
  return score + Math.floor(Math.abs((dark * 20) / (size * size) - 10)) * 10;
}

export function qrCode(text) {
  const bytes = new TextEncoder().encode(text);
  let version = 1;
  while (totalBytes(version) - CHECK[version - 1] * BLOCKS[version - 1] < bytes.length + (version < 10 ? 2 : 3)) {
    if (++version > CHECK.length) throw new RangeError("too long for a QR code");
  }
  const size = version * 4 + 17;
  const cells = Array.from({ length: size }, () => Array(size).fill(null)); // null: still free for data
  const set = (x, y, dark) => { if (x >= 0 && y >= 0 && x < size && y < size) cells[y][x] = Boolean(dark); };

  for (let i = 0; i < size; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
  for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]]) {
    for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) {
      const ring = Math.max(Math.abs(dx), Math.abs(dy));
      set(cx + dx, cy + dy, ring !== 2 && ring !== 4);
    }
  }
  const at = centres(version);
  const last = at.length - 1;
  at.forEach((cx, i) => at.forEach((cy, j) => {
    if ((i === 0 && j === 0) || (i === 0 && j === last) || (i === last && j === 0)) return;
    for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) set(cx + dx, cy + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
  }));
  if (version >= 7) {
    const mark = withCheck(version, 12, 0x1f25);
    for (let i = 0; i < 18; i++) {
      const [a, b] = [size - 11 + (i % 3), Math.floor(i / 3)];
      set(a, b, (mark >> i) & 1);
      set(b, a, (mark >> i) & 1);
    }
  }
  const format = (mask) => {
    const mark = withCheck((1 << 3) | mask, 10, 0x537) ^ 0x5412; // 1 means level L
    const bit = (i) => (mark >> i) & 1;
    for (let i = 0; i < 6; i++) set(8, i, bit(i));
    set(8, 7, bit(6));
    set(8, 8, bit(7));
    set(7, 8, bit(8));
    for (let i = 9; i < 15; i++) set(14 - i, 8, bit(i));
    for (let i = 0; i < 8; i++) set(size - 1 - i, 8, bit(i));
    for (let i = 8; i < 15; i++) set(8, size - 15 + i, bit(i));
    set(8, size - 8, true);
  };
  format(0);

  // Data zigzags up and down in pairs of columns, from the right.
  const data = codewords(bytes, version);
  const free = [];
  for (let right = size - 1, up = true; right > 0; right -= 2, up = !up) {
    if (right === 6) right = 5;
    for (let i = 0; i < size; i++) for (const x of [right, right - 1]) {
      const y = up ? size - 1 - i : i;
      if (cells[y][x] === null) free.push([x, y]);
    }
  }
  let best = null;
  MASKS.forEach((mask, number) => {
    free.forEach(([x, y], i) => { cells[y][x] = Boolean(((data[i >> 3] ?? 0) >> (7 - (i % 8))) & 1) !== (mask(x, y) === 0); });
    format(number);
    const score = penalty(cells);
    if (!best || score < best.score) best = { score, cells: cells.map((row) => [...row]) };
  });
  return best.cells;
}
