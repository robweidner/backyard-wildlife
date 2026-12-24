"""The printable card: one code, one address and a picture of both to scan."""

from html import escape

from .passes import grouped, tidy

SIZE = 29


def squares(text):
    """A QR code as rows of 0 and 1: version 3, level L, mask 0, up to 53 bytes.

    web/view/home.js draws the same one, and a test compares the two.
    """
    data = text.encode()
    if len(data) > 53:
        raise ValueError("Too long for the card")
    number, count = 4, 4
    for value, bits in ((len(data), 8), *((b, 8) for b in data), (0, 4)):
        number, count = number << bits | value, count + bits
    words = list(number.to_bytes(count // 8, "big"))
    words += [(0xEC, 0x11)[n % 2] for n in range(55 - len(words))]

    # Fifteen error correction bytes in the field GF(256).
    def times(a, b):
        out = 0
        while b:
            out ^= a if b & 1 else 0
            a = a << 1 ^ (0x11D if a & 128 else 0)
            b >>= 1
        return out

    divisor, root = [1], 1
    for _ in range(15):
        padded = [*divisor, 0]
        divisor = [
            x ^ (times(divisor[i - 1], root) if i else 0) for i, x in enumerate(padded)
        ]
        root = times(root, 2)
    rest = words + [0] * 15
    for n in range(55):
        lead = rest[n]
        for i, x in enumerate(divisor):
            rest[n + i] ^= times(x, lead)
    words += rest[55:]

    grid = [[None] * SIZE for _ in range(SIZE)]

    def ring(top, left, wide, light):
        middle = wide // 2
        for y in range(wide):
            for x in range(wide):
                if 0 <= top + y < SIZE and 0 <= left + x < SIZE:
                    away = max(abs(y - middle), abs(x - middle))
                    grid[top + y][left + x] = int(away != light and away <= 3)

    for top, left in ((-1, -1), (-1, 21), (21, -1)):
        ring(top, left, 9, 2)
    ring(20, 20, 5, 1)
    for n in range(8, 21):
        grid[6][n] = grid[n][6] = 1 - n % 2
    for n in range(15):
        bit = 0b111011111000100 >> n & 1
        y, x = (
            (n, 8) if n < 6 else (n + 1, 8) if n < 8 else (8, 7 if n == 8 else 14 - n)
        )
        grid[y][x] = bit
        y, x = (8, SIZE - 1 - n) if n < 8 else (SIZE - 15 + n, 8)
        grid[y][x] = bit
    grid[SIZE - 8][8] = 1
    stream = iter([w >> (7 - n) & 1 for w in words for n in range(8)])
    up, right = True, SIZE - 1
    while right > 0:
        if right == 6:
            right -= 1
        for step in range(SIZE):
            y = SIZE - 1 - step if up else step
            for x in (right, right - 1):
                if grid[y][x] is None:
                    grid[y][x] = next(stream, 0) ^ ((y + x) % 2 == 0)
        up, right = not up, right - 2
    return grid


def path(text):
    """The same drawing as an SVG path."""
    return "".join(
        f"M{x} {y}h1v1h-1z"
        for y, row in enumerate(squares(text))
        for x, dark in enumerate(row)
        if dark
    )


def page(address, code):
    """A page to print. It holds the secret, so it belongs in a private file."""
    code = tidy(code)
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Yard Chorus card</title>
    <style>
      body {{ font: 11pt/1.4 system-ui, sans-serif; color: #000; background: #fff; }}
      main {{ width: 86mm; padding: 5mm; border: 1px dashed #666; border-radius: 3mm; }}
      h1 {{ margin: 0; font-size: 15pt; }}
      svg {{ display: block; width: 46mm; margin: 2mm auto; }}
      .code {{ font: 600 14pt monospace; text-align: center; }}
      ol {{ padding-left: 5mm; }}
    </style>
  </head>
  <body>
    <main>
      <h1>Yard Chorus card</h1>
      <svg viewBox="-4 -4 {SIZE + 8} {SIZE + 8}" shape-rendering="crispEdges" role="img" aria-label="Code to scan with a phone"><path d="{path(address + "#" + code)}" /></svg>
      <p class="code">{grouped(code)}</p>
      <ol>
        <li>Plug in the microphone, then the power. Wait two minutes.</li>
        <li>Put your phone on the same Wi-Fi as the box and scan the picture.</li>
        <li>If it does not open, type {escape(address)} in the phone's browser, then the code.</li>
      </ol>
      <p><strong>Keep this card private and away from the box.</strong> Anyone who has it can change the box.</p>
    </main>
  </body>
</html>
"""
