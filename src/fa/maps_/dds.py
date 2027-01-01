import struct

lazy import numpy as np

from src.fa.maps_.native import zigmaps

HEADER_SIZE = 128
FOURCC_FLAG = 0x4
ALPHA_FLAG = 0x1
MAX_PIXELS = 4096 * 4096


def decode_dds(
    data: bytes,
    min_size: tuple[int, int] | None = None,
    face: int = 0,
) -> np.ndarray:
    """
    RGBA array of shape (height, width, 4) of the full image, or of its smallest
    mipmap level still at least min_size (width, height) large. A cubemap's faces
    are +x, -x, +y (up), -y, +z and -z.
    """
    if len(data) < HEADER_SIZE or data[:4] != b"DDS ":
        raise ValueError("Not a DDS image")
    height, width = struct.unpack_from("<II", data, 12)
    levels, = struct.unpack_from("<I", data, 28)
    flags, = struct.unpack_from("<I", data, 80)
    fourcc = data[84:88]
    if not 0 < width <= 16384 or not 0 < height <= 16384:
        raise ValueError(f"Unsupported DDS size {width}x{height}")
    if flags & FOURCC_FLAG:
        decoders = {
            b"DXT1": (_decode_bc1, 8, 1),
            b"DXT3": (_decode_bc2, 16, 2),
            b"DXT5": (_decode_bc3, 16, 3),
        }
        if fourcc not in decoders:
            raise ValueError(f"Unsupported DDS format {fourcc!r}")
        numpy_decoder, block_size, kind = decoders[fourcc]

        def decoder(body: memoryview, w: int, h: int) -> np.ndarray:
            if zigmaps is None:
                return numpy_decoder(body, w, h)
            out = np.empty((h, w, 4), np.uint8)
            zigmaps.decode_bc(body, 0, w, h, kind, out)
            return out

        def level_size(w: int, h: int) -> int:
            return ((w + 3) // 4) * ((h + 3) // 4) * block_size
    else:
        bits, *masks = struct.unpack_from("<IIIII", data, 88)
        if not flags & ALPHA_FLAG:
            masks[3] = 0

        def decoder(body: memoryview, w: int, h: int) -> np.ndarray:
            return _decode_uncompressed(body, w, h, bits, masks)

        def level_size(w: int, h: int) -> int:
            return w * h * (bits // 8)

    levels = min(max(1, levels), max(width, height).bit_length())
    face_size, level_width, level_height = 0, width, height
    for _ in range(levels):
        face_size += level_size(level_width, level_height)
        level_width, level_height = max(1, level_width // 2), max(1, level_height // 2)
    offset = HEADER_SIZE + face * face_size
    if offset + level_size(width, height) > len(data):
        raise ValueError(f"No face {face} in DDS image")
    min_width, min_height = min_size or (width, height)
    for _ in range(levels - 1):
        next_width, next_height = max(1, width // 2), max(1, height // 2)
        next_offset = offset + level_size(width, height)
        smaller_than_asked = next_width < min_width or next_height < min_height
        if (
            (smaller_than_asked and width * height <= MAX_PIXELS)
            or next_offset + level_size(next_width, next_height) > len(data)
        ):
            break
        width, height, offset = next_width, next_height, next_offset
    if width * height > MAX_PIXELS:
        raise ValueError(f"DDS image of {width}x{height} is too large")
    return decoder(memoryview(data)[offset:], width, height)


def _decode_uncompressed(
    body: memoryview,
    width: int,
    height: int,
    bits: int,
    masks: list[int],
) -> np.ndarray:
    if bits not in (8, 16, 24, 32):
        raise ValueError(f"Unsupported DDS bit count {bits}")
    size = bits // 8
    raw = np.frombuffer(body, np.uint8, width * height * size).reshape(-1, size)
    values = np.zeros(len(raw), np.uint32)
    for byte in range(size):
        values |= raw[:, byte].astype(np.uint32) << (8 * byte)
    rgba = np.full((len(raw), 4), 255, np.uint8)
    for channel, mask in enumerate(masks):
        if mask:
            shift = (mask & -mask).bit_length() - 1
            top = mask >> shift
            rgba[:, channel] = ((values & mask) >> shift) * 255 // top
    return rgba.reshape(height, width, 4)


def _blocks(body: memoryview, width: int, height: int, block_size: int) -> np.ndarray:
    count = ((width + 3) // 4) * ((height + 3) // 4)
    if len(body) < count * block_size:
        raise ValueError("Truncated DDS image")
    return np.frombuffer(body, np.uint8, count * block_size).reshape(count, block_size)


def _colors(blocks: np.ndarray, four_colors: bool) -> np.ndarray:
    c0 = blocks[:, 0].astype(np.uint16) | blocks[:, 1].astype(np.uint16) << 8
    c1 = blocks[:, 2].astype(np.uint16) | blocks[:, 3].astype(np.uint16) << 8
    palette = np.zeros((len(blocks), 4, 4), np.uint16)
    for i, color in enumerate((c0, c1)):
        palette[:, i, 0] = (color >> 11 & 31) * 255 // 31
        palette[:, i, 1] = (color >> 5 & 63) * 255 // 63
        palette[:, i, 2] = (color & 31) * 255 // 31
        palette[:, i, 3] = 255
    p0, p1 = palette[:, 0], palette[:, 1]
    opaque = (c0 > c1)[:, None] | four_colors
    palette[:, 2] = np.where(opaque, (2 * p0 + p1) // 3, (p0 + p1) // 2)
    palette[:, 3] = np.where(opaque, (p0 + 2 * p1) // 3, 0)
    indices = blocks[:, 4:8].copy().view("<u4")[:, 0]
    pixels = (indices[:, None] >> np.arange(0, 32, 2, dtype=np.uint32)) & 3
    return np.take_along_axis(palette, pixels[:, :, None].astype(np.intp), axis=1).astype(np.uint8)


def _alpha_bc3(blocks: np.ndarray) -> np.ndarray:
    a0 = blocks[:, 0].astype(np.uint16)
    a1 = blocks[:, 1].astype(np.uint16)
    steps = np.arange(1, 7, dtype=np.uint16)
    eight = (a0 > a1)[:, None]
    interpolated = np.where(
        eight,
        ((7 - steps) * a0[:, None] + steps * a1[:, None]) // 7,
        np.hstack((
            ((5 - steps[:4]) * a0[:, None] + steps[:4] * a1[:, None]) // 5,
            np.zeros((len(blocks), 1), np.uint16),
            np.full((len(blocks), 1), 255, np.uint16),
        )),
    )
    palette = np.hstack((a0[:, None], a1[:, None], interpolated))
    bits = np.zeros(len(blocks), np.uint64)
    for byte in range(6):
        bits |= blocks[:, 2 + byte].astype(np.uint64) << np.uint64(8 * byte)
    pixels = (bits[:, None] >> np.arange(0, 48, 3, dtype=np.uint64)) & np.uint64(7)
    return np.take_along_axis(palette, pixels.astype(np.intp), axis=1).astype(np.uint8)


def _alpha_bc2(blocks: np.ndarray) -> np.ndarray:
    nibbles = np.stack((blocks[:, :8] & 15, blocks[:, :8] >> 4), axis=2).reshape(-1, 16)
    return nibbles * 17


def _assemble(pixels: np.ndarray, width: int, height: int) -> np.ndarray:
    rows, cols = (height + 3) // 4, (width + 3) // 4
    blocks = pixels.reshape(rows, cols, 4, 4, 4).transpose(0, 2, 1, 3, 4)
    image = blocks.reshape(4 * rows, 4 * cols, 4)
    return np.ascontiguousarray(image[:height, :width])


def _decode_bc1(body: memoryview, width: int, height: int) -> np.ndarray:
    return _assemble(_colors(_blocks(body, width, height, 8), False), width, height)


def _decode_bc2(body: memoryview, width: int, height: int) -> np.ndarray:
    blocks = _blocks(body, width, height, 16)
    pixels = _colors(blocks[:, 8:], True)
    pixels[:, :, 3] = _alpha_bc2(blocks)
    return _assemble(pixels, width, height)


def _decode_bc3(body: memoryview, width: int, height: int) -> np.ndarray:
    blocks = _blocks(body, width, height, 16)
    pixels = _colors(blocks[:, 8:], True)
    pixels[:, :, 3] = _alpha_bc3(blocks)
    return _assemble(pixels, width, height)
