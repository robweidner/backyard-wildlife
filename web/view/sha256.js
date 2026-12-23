// SHA-256 and HMAC for pages on plain HTTP, where browsers leave out their own.
// Strings are read as UTF-8. Results are Uint8Array; use hex() to print them.
const K = new Uint32Array(64);
const START = new Uint32Array(8);
{
  // The constants are the fractional bits of roots of the first primes.
  const frac = (x) => ((x - Math.floor(x)) * 2 ** 32) >>> 0;
  let count = 0;
  for (let n = 2; count < 64; n++) {
    let prime = true;
    for (let d = 2; d * d <= n; d++) if (n % d === 0) prime = false;
    if (!prime) continue;
    if (count < 8) START[count] = frac(Math.sqrt(n));
    K[count++] = frac(Math.cbrt(n));
  }
}
const bytes = (x) =>
  typeof x === "string" ? new TextEncoder().encode(x) : new Uint8Array(x);
const turn = (x, n) => (x >>> n) | (x << (32 - n));

export function sha256(input) {
  const data = bytes(input);
  const padded = new Uint8Array((((data.length + 8) >> 6) + 1) << 6);
  padded.set(data);
  padded[data.length] = 0x80;
  const view = new DataView(padded.buffer);
  view.setUint32(padded.length - 8, Math.floor(data.length / 2 ** 29));
  view.setUint32(padded.length - 4, (data.length << 3) >>> 0);
  const h = START.slice();
  const w = new Uint32Array(64);
  for (let at = 0; at < padded.length; at += 64) {
    for (let i = 0; i < 16; i++) w[i] = view.getUint32(at + i * 4);
    for (let i = 16; i < 64; i++) {
      const a = w[i - 15];
      const b = w[i - 2];
      w[i] =
        w[i - 16] +
        (turn(a, 7) ^ turn(a, 18) ^ (a >>> 3)) +
        w[i - 7] +
        (turn(b, 17) ^ turn(b, 19) ^ (b >>> 10));
    }
    let [a, b, c, d, e, f, g, i] = h;
    for (let n = 0; n < 64; n++) {
      const t1 =
        i +
        (turn(e, 6) ^ turn(e, 11) ^ turn(e, 25)) +
        ((e & f) ^ (~e & g)) +
        K[n] +
        w[n];
      const t2 =
        (turn(a, 2) ^ turn(a, 13) ^ turn(a, 22)) +
        ((a & b) ^ (a & c) ^ (b & c));
      i = g;
      g = f;
      f = e;
      e = (d + t1) | 0;
      d = c;
      c = b;
      b = a;
      a = (t1 + t2) | 0;
    }
    [a, b, c, d, e, f, g, i].forEach((x, n) => (h[n] += x));
  }
  const out = new DataView(new ArrayBuffer(32));
  h.forEach((x, n) => out.setUint32(n * 4, x));
  return new Uint8Array(out.buffer);
}

export function hmac(key, message) {
  let k = bytes(key);
  if (k.length > 64) k = sha256(k);
  const pad = (x) => {
    const block = new Uint8Array(64).fill(x);
    k.forEach((b, n) => (block[n] ^= b));
    return block;
  };
  const join = (a, b) => {
    const both = new Uint8Array(a.length + b.length);
    both.set(a);
    both.set(b, a.length);
    return both;
  };
  return sha256(join(pad(0x5c), sha256(join(pad(0x36), bytes(message)))));
}

export const hex = (data) =>
  Array.from(data, (b) => b.toString(16).padStart(2, "0")).join("");
