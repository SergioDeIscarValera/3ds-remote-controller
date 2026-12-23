// Turns what the console sends of its screens into pixels a canvas shows.
// The display keeps a screen as columns from left to right, each from the bottom up.

const STRIPE_WIDTH = 8;
const PIXEL_SIZES = { RGBA8: 4, BGR8: 3, RGB565: 2, RGB5A1: 2, RGBA4: 2 };

const widen = (value, bits) => ((value << (8 - bits)) | (value >> (2 * bits - 8))) & 0xff;
const rgb = (red, green, blue) => 0xff000000 | (blue << 16) | (green << 8) | red;

const COLOURS = {
  RGBA8: (at, i) => rgb(at[i + 3], at[i + 2], at[i + 1]),
  BGR8: (at, i) => rgb(at[i + 2], at[i + 1], at[i]),
  RGB565: (at, i) => {
    const value = at[i] | (at[i + 1] << 8);
    return rgb(widen(value >> 11, 5), widen((value >> 5) & 63, 6), widen(value & 31, 5));
  },
  RGB5A1: (at, i) => {
    const value = at[i] | (at[i + 1] << 8);
    return rgb(widen(value >> 11, 5), widen((value >> 6) & 31, 5), widen((value >> 1) & 31, 5));
  },
  RGBA4: (at, i) => {
    const value = at[i] | (at[i + 1] << 8);
    return rgb(widen(value >> 12, 4), widen((value >> 8) & 15, 4), widen((value >> 4) & 15, 4));
  },
};

// The size bytes that one LZ4 block holds.
export function decompress(block, size) {
  const out = new Uint8Array(size);
  let from = 0;
  let to = 0;
  const length = (short) => {
    let total = short;
    for (let more = short === 15 ? 255 : 0; more === 255; total += more) more = block[from++];
    return total;
  };
  while (from < block.length) {
    const token = block[from++];
    const literals = length(token >> 4);
    out.set(block.subarray(from, from + literals), to);
    from += literals;
    to += literals;
    if (from >= block.length) break;
    const offset = block[from] | (block[from + 1] << 8);
    from += 2;
    for (let left = length(token & 15) + 4; left > 0; left--, to++) out[to] = out[to - offset];
  }
  if (to !== size) throw new Error(`a block held ${to} bytes instead of ${size}`);
  return out;
}

// Each byte had the same byte of the pixel before taken away.
export function undoDifference(bytes, pixelSize) {
  for (let i = pixelSize; i < bytes.length; i++) bytes[i] += bytes[i - pixelSize];
  return bytes;
}

export class Screen {
  constructor(width, height, format) {
    Object.assign(this, { width, height, format });
    this.pixelSize = PIXEL_SIZES[format];
    this.stripes = Math.ceil(width / STRIPE_WIDTH);
    this.rgba = new Uint8ClampedArray(width * height * 4).fill(255);
  }

  is(width, height, format) {
    return this.width === width && this.height === height && this.format === format;
  }

  columnsOf(stripe) {
    return Math.min(STRIPE_WIDTH, this.width - stripe * STRIPE_WIDTH);
  }

  // How many bytes these stripes take.
  room(stripes) {
    const columns = stripes.reduce((sum, stripe) => sum + this.columnsOf(stripe), 0);
    return columns * this.height * this.pixelSize;
  }

  // Draws the stripes, one after another in bytes.
  put(stripes, bytes) {
    const colourOf = COLOURS[this.format];
    const pixels = new Uint32Array(this.rgba.buffer);
    let from = 0;
    for (const stripe of stripes) {
      for (let column = 0; column < this.columnsOf(stripe); column++) {
        const x = stripe * STRIPE_WIDTH + column;
        for (let y = this.height - 1; y >= 0; y--, from += this.pixelSize) {
          pixels[y * this.width + x] = colourOf(bytes, from);
        }
      }
    }
  }
}

// Both screens, kept up to date with the pictures that come.
export class Screens {
  constructor() {
    this.top = this.bottom = new Screen(0, 0, "BGR8");
  }

  // Tells which of the screens changed.
  update(picture, block) {
    const { height } = picture;
    if (!this.top.is(...sizeOf(picture.top, height))) this.top = new Screen(...sizeOf(picture.top, height));
    if (!this.bottom.is(...sizeOf(picture.bottom, height)))
      this.bottom = new Screen(...sizeOf(picture.bottom, height));
    const changed = picture.stripes.flatMap((bits, byte) =>
      [0, 1, 2, 3, 4, 5, 6, 7].filter((bit) => (bits >> bit) & 1).map((bit) => byte * 8 + bit),
    );
    const ofTop = changed.filter((stripe) => stripe < this.top.stripes);
    const ofBottom = changed.slice(ofTop.length).map((stripe) => stripe - this.top.stripes);
    const topRoom = this.top.room(ofTop);
    const bytes = decompress(block, topRoom + this.bottom.room(ofBottom));
    this.top.put(ofTop, undoDifference(bytes.subarray(0, topRoom), this.top.pixelSize));
    this.bottom.put(ofBottom, undoDifference(bytes.subarray(topRoom), this.bottom.pixelSize));
    return { top: ofTop.length > 0, bottom: ofBottom.length > 0 };
  }
}

const sizeOf = ([width, format], height) => [width, height, format];
