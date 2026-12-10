r"""Make GiroWatch's app icon from web\assets\logo.png at high quality (standard library only).

  python make_icon.py OUT.ico [PNG_FOLDER]

The black logo sits on a white rounded tile, so it reads on light and dark taskbars. Every size is computed
exactly instead of being shrunk by an image scaler: each pixel gets the share of the logo that covers it (area
averaging), which is how a vector drawing would be rendered. Small sizes give the logo more of the tile and are
lightly sharpened so the ring and the petals stay distinct at 16-32 px.

Writes OUT.ico with 16, 20, 24, 32, 40, 48, 64, 96, 128 and 256 px images, and, with PNG_FOLDER,
app-icon-32.png, app-icon-192.png and app-icon-512.png, plus favicon-32.png and favicon-192.png (the logo
alone on a transparent background, for the browser tab).
"""
import math
from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[2]
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def read_png_alpha(path):
    """The alpha channel of an 8-bit RGBA or grey+alpha PNG, as rows of floats 0..1 (the logo is all black)."""
    data = Path(path).read_bytes()
    assert data[:8] == b'\x89PNG\r\n\x1a\n', 'not a PNG'
    position, idat = 8, b''
    while position < len(data):
        length, kind = struct.unpack('>I4s', data[position:position + 8])
        body = data[position + 8:position + 8 + length]
        if kind == b'IHDR':
            width, height, depth, colour, _, _, interlace = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT':
            idat += body
        position += 12 + length
    assert depth == 8 and interlace == 0 and colour in (4, 6), 'expected an 8-bit PNG with alpha'
    channels = 4 if colour == 6 else 2
    raw = zlib.decompress(idat)
    stride = width * channels
    previous = bytearray(stride)
    rows, offset = [], 0
    for _ in range(height):
        kind, line = raw[offset], bytearray(raw[offset + 1:offset + 1 + stride])
        offset += 1 + stride
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            up = previous[i]
            corner = previous[i - channels] if i >= channels else 0
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                line[i] = (line[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
        rows.append([line[i] / 255 for i in range(channels - 1, stride, channels)])
        previous = line
    return rows


def resample(rows, size):
    """Area-average a square coverage image down to size x size (exact box filter, separable)."""
    source = len(rows)
    scale = source / size

    def weights(index):
        start, end = index * scale, (index + 1) * scale
        result, cell = [], int(start)
        while cell < end and cell < source:
            result.append((cell, min(end, cell + 1) - max(start, cell)))
            cell += 1
        return result

    spans = [weights(i) for i in range(size)]
    across = [[sum(row[c] * w for c, w in span) / scale for span in spans] for row in rows]
    return [[sum(across[r][x] * w for r, w in spans[y]) / scale for x in range(size)] for y in range(size)]


def sharpen(image, amount):
    """Light unsharp mask, so thin parts of the logo keep their edges at small sizes."""
    size = len(image)
    out = []
    for y in range(size):
        row = []
        for x in range(size):
            total, count = 0.0, 0
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if 0 <= y + dy < size and 0 <= x + dx < size:
                        total += image[y + dy][x + dx]
                        count += 1
            value = image[y][x] + amount * (image[y][x] - total / count)
            row.append(min(1.0, max(0.0, value)))
        out.append(row)
    return out


def rounded_square(size, inset, radius, samples=4):
    """Coverage of a rounded square, 4 x 4 samples per pixel."""
    low, high = inset, size - inset
    out = []
    for y in range(size):
        row = []
        for x in range(size):
            hits = 0
            for sy in range(samples):
                for sx in range(samples):
                    px, py = x + (sx + 0.5) / samples, y + (sy + 0.5) / samples
                    cx = min(max(px, low + radius), high - radius)
                    cy = min(max(py, low + radius), high - radius)
                    if low <= px <= high and low <= py <= high and (px - cx) ** 2 + (py - cy) ** 2 <= radius ** 2:
                        hits += 1
            row.append(hits / samples ** 2)
        out.append(row)
    return out


def tile(alpha_rows, size):
    """RGBA bytes: white rounded tile, faint edge on larger sizes, black logo centred."""
    small = size <= 32
    fill = 0.86 if small else 0.76                       # small icons give the logo more of the tile
    inset = 0.0 if small else max(1.0, size * 0.03)
    edge = size - 2 * inset
    outer = rounded_square(size, inset, edge * 0.22)
    inner = rounded_square(size, inset + max(1.0, size / 128), edge * 0.22 - max(1.0, size / 128)) if size >= 48 else outer
    mark = max(1, round(size * fill))
    logo = resample(alpha_rows, mark)
    if size <= 48:
        logo = sharpen(logo, 0.6 if size <= 24 else 0.4)
    start = (size - mark) // 2
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            cover = outer[y][x]
            ink = logo[y - start][x - start] if 0 <= y - start < mark and 0 <= x - start < mark else 0.0
            ring = cover - inner[y][x]                    # faint grey edge (48 px and up)
            shade = 1.0 - 0.18 * (ring / cover if cover else 0)
            value = round(255 * shade * (1 - ink))
            pixels += bytes((value, value, value, round(255 * cover)))
    return pixels


def plain(alpha_rows, size):
    """RGBA bytes: the black logo alone on a transparent background, for the browser tab."""
    fill = 0.94 if size <= 32 else 0.9
    mark = max(1, round(size * fill))
    logo = resample(alpha_rows, mark)
    if size <= 48:
        logo = sharpen(logo, 0.6 if size <= 24 else 0.4)
    start = (size - mark) // 2
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            ink = logo[y - start][x - start] if 0 <= y - start < mark and 0 <= x - start < mark else 0.0
            pixels += bytes((0, 0, 0, round(255 * ink)))
    return pixels


def png(size, pixels):
    lines = b''.join(b'\x00' + bytes(pixels[y * size * 4:(y + 1) * size * 4]) for y in range(size))

    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(lines, 9)) + chunk(b'IEND', b''))


def dib(size, pixels):
    """Classic icon image (32-bit BGRA bitmap plus an empty AND mask). .NET's Icon class, which GiroWatch.exe uses
    for its window and tray icon, cannot read PNG images below 256 px, so smaller sizes are stored this way."""
    header = struct.pack('<IiiHHIIiiII', 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    rows = []
    for y in range(size - 1, -1, -1):  # bottom-up
        line = bytearray()
        for x in range(size):
            r, g, b, a = pixels[(y * size + x) * 4:(y * size + x) * 4 + 4]
            line += bytes((b, g, r, a))
        rows.append(bytes(line))
    mask_stride = ((size + 31) // 32) * 4
    return header + b''.join(rows) + bytes(mask_stride * size)


def main():
    ico_path = Path(sys.argv[1])
    png_folder = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    alpha = read_png_alpha(ROOT / 'web' / 'assets' / 'logo.png')
    images = [png(size, tile(alpha, size)) if size >= 256 else dib(size, tile(alpha, size)) for size in SIZES]
    header = struct.pack('<HHH', 0, 1, len(SIZES))
    offset = 6 + 16 * len(SIZES)
    entries = b''
    for size, image in zip(SIZES, images):
        side = 0 if size >= 256 else size
        entries += struct.pack('<BBBBHHII', side, side, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    ico_path.parent.mkdir(parents=True, exist_ok=True)
    ico_path.write_bytes(header + entries + b''.join(images))
    if png_folder:
        for size in (32, 192, 512):
            (png_folder / f'app-icon-{size}.png').write_bytes(png(size, tile(alpha, size)))
        for size in (32, 192):
            (png_folder / f'favicon-{size}.png').write_bytes(png(size, plain(alpha, size)))
    print(f'Wrote {ico_path} ({len(SIZES)} sizes)')


if __name__ == '__main__':
    main()
