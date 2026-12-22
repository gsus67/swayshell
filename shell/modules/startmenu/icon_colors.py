"""Classify bounded favicon pixels and SVG paints without image dependencies."""

from itertools import islice
import re
import struct
from xml.etree import ElementTree
from xml.parsers import expat
import zlib


MAX_EDGE = 512
MAX_ICO_IMAGES = 32
# What bounds the cost of validating and classifying an ICO: several entries may name the same few bytes,
# so the pixels of every entry add up. Room for each size up to 256 px in three color depths, or for two
# images of 512 px.
MAX_ICO_PIXELS = 2 * MAX_EDGE * MAX_EDGE
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
         (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def _tone(pixels):
    tone = None
    for red, green, blue in pixels:
        if red != green or red != blue:
            return "color"
        shade = "dark" if red < 128 else "light"
        if tone is not None and tone != shade:
            return "color"
        tone = shade
    return tone or "color"


def _paeth(left, above, corner):
    prediction = left + above - corner
    return min((left, above, corner), key=lambda value: abs(prediction - value))


def _scanline(raw, previous, step, filter_type):
    row = bytearray(raw)
    if filter_type == 0:
        return row
    for index in range(len(row)):
        left = row[index - step] if index >= step else 0
        above = previous[index]
        if filter_type == 1:
            prediction = left
        elif filter_type == 2:
            prediction = above
        elif filter_type == 3:
            prediction = (left + above) // 2
        else:
            corner = previous[index - step] if index >= step else 0
            prediction = _paeth(left, above, corner)
        row[index] = (row[index] + prediction) & 255
    return row


def _samples(row, depth):
    if depth == 16:
        yield from (value for value, in struct.iter_unpack(">H", row))
    elif depth == 8:
        yield from row
    else:
        mask = (1 << depth) - 1
        for value in row:
            for shift in range(8 - depth, -1, -depth):
                yield (value >> shift) & mask


def _png_row_pixels(row, width, depth, kind, palette, transparent):
    values = _samples(row, depth)
    scale = (1 << depth) - 1
    # Color and alpha are seen in 8 bits, rounded as Qt does: a 16-bit alpha of 128 or less is nothing.
    half = scale // 2
    for _ in range(width):
        sample = tuple(next(values) for _ in range(PNG_CHANNELS[kind]))
        if kind == 3:
            index = sample[0]
            if index >= len(transparent) or transparent[index]:
                yield palette[index]
            continue
        if (kind in (4, 6) and (sample[-1] * 255 + half) // scale == 0) or sample == transparent:
            continue
        rgb = sample[:1] * 3 if kind in (0, 4) else sample[:3]
        yield tuple((value * 255 + half) // scale for value in rgb)


def _png_image(data, check_indices=True):
    """What a PNG needs to be drawn; raises unless it is whole, from IHDR to IEND, and undamaged."""
    width, height, depth, kind, compression, filtering, interlace = struct.unpack_from(">IIBBBBB", data, 16)
    if (data[8:16] != b"\0\0\0\x0dIHDR" or not 0 < width <= MAX_EDGE or not 0 < height <= MAX_EDGE
            or depth not in PNG_DEPTHS.get(kind, ()) or compression or filtering or interlace not in (0, 1)):
        raise ValueError("unsupported PNG header")
    palette = None
    transparent = None
    compressed = bytearray()
    previous = b""
    has_data = False
    offset = 8
    # The first chunk has been checked above to be the header.
    while True:
        if offset + 12 > len(data):
            raise ValueError("PNG without IEND")
        length, tag = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        if end + 4 > len(data) or zlib.crc32(data[offset + 4:end]) != struct.unpack_from(">I", data, end)[0]:
            raise ValueError("damaged PNG chunk")
        chunk = data[offset + 8:end]
        # What is refused below is not an icon: it breaks the PNG specification, although Qt draws some of it,
        # or, only for a 16-bit color image with transparency, it is valid but Qt draws it corrupted.
        if tag == b"PLTE":
            if palette is not None or has_data or not 0 < len(chunk) <= 3 * 256:
                raise ValueError("invalid PNG palette")
            palette = tuple(struct.iter_unpack("BBB", chunk))
        elif tag == b"tRNS":
            # As in Qt, only the first usable one before the image data counts; any other is ignored, as is
            # one in an image with an alpha channel.
            if transparent is None and not has_data:
                if kind == 3 and palette is not None and 0 < len(chunk) <= len(palette):
                    transparent = chunk
                elif kind in (0, 2) and len(chunk) == 2 * PNG_CHANNELS[kind]:
                    transparent = struct.unpack(f">{PNG_CHANNELS[kind]}H", chunk)
                    if kind == 2:
                        # Qt draws a 16-bit color image with transparency corrupted, and in an 8-bit
                        # one compares only the low byte of each sample.
                        if depth == 16:
                            raise ValueError("16-bit color PNG with transparency")
                        transparent = tuple(value & 0xff for value in transparent)
        elif tag == b"IDAT":
            if has_data and previous != b"IDAT":
                raise ValueError("split PNG image data")
            has_data = True
            compressed.extend(chunk)
        elif tag == b"IEND":
            break
        # A lowercase first letter marks the chunks a reader may skip, and the third one is reserved as
        # uppercase; the header comes only once.
        elif offset != 8 and not (tag.isalpha() and tag[:1].islower() and tag[2:3].isupper()):
            raise ValueError("unknown critical or misnamed PNG chunk")
        previous = tag
        offset = end + 4
    palette = palette or ()
    transparent = transparent or ()
    if kind == 3 and not 0 < len(palette) <= 1 << depth:
        raise ValueError("invalid PNG palette")

    bits = PNG_CHANNELS[kind] * depth
    step = (bits + 7) // 8
    passes = []
    for x, y, dx, dy in ADAM7 if interlace else ((0, 0, 1, 1),):
        if width > x and height > y:
            columns, rows = (width - x + dx - 1) // dx, (height - y + dy - 1) // dy
            passes.append((columns, rows, (columns * bits + 7) // 8))
    expected = sum(rows * (stride + 1) for _, rows, stride in passes)
    inflater = zlib.decompressobj()
    inflated = inflater.decompress(compressed, expected + 1)
    # Stricter than Qt on purpose: rows to spare, like the indices outside the palette refused below, make
    # an image that is not an icon.
    if len(inflated) != expected or not inflater.eof:
        raise ValueError("invalid PNG image data")
    offset = 0
    for _, rows, stride in passes:
        end = offset + rows * (stride + 1)
        # Each row starts with the number of its filter.
        if max(inflated[offset:end:stride + 1]) > 4:
            raise ValueError("invalid PNG filter")
        offset = end
    # Only a palette shorter than its depth allows can be overrun, and the indices are behind the filters.
    if check_indices and kind == 3 and len(palette) < 1 << depth:
        for columns, row in _png_rows(step, passes, inflated):
            _check_indices(row, depth, columns, len(palette))
    return depth, kind, step, palette, transparent, passes, inflated


def _png_rows(step, passes, inflated):
    """Every row of the image data with its filter undone, after the number of pixels it holds."""
    offset = 0
    for columns, rows, stride in passes:
        previous = bytes(stride)
        for _ in range(rows):
            end = offset + stride + 1
            previous = _scanline(inflated[offset + 1:end], previous, step, inflated[offset])
            offset = end
            yield columns, previous


def _check_indices(row, depth, width, colors):
    """Raises unless the pixels of a row, without its padding, are all inside the palette."""
    if max(islice(_samples(row, depth), width)) >= colors:
        raise ValueError("palette index out of range")


def whole_png(data):
    try:
        _png_image(data)
    except (ValueError, struct.error, zlib.error):
        return False
    return True


def _dib_layout(data, width, height, compressions=(0,), check_indices=True):
    """Offsets inside the bitmap of an ICO image; raises unless its header is sound and its pixels are there."""
    header, dib_width, dib_height, planes, depth, compression = struct.unpack_from("<IiiHHI", data)
    if (not 40 <= header <= len(data) or dib_width != width or abs(dib_height) not in (height, 2 * height)
            or planes != 1 or compression not in compressions or depth not in (1, 4, 8, 16, 24, 32)
            or (compression == 3 and depth not in (16, 32))):
        raise ValueError("unsupported ICO bitmap")
    colors = 0
    if depth <= 8:
        colors = struct.unpack_from("<I", data, 32)[0] or (1 << depth)
        if colors > 1 << depth:
            raise ValueError("invalid ICO palette")
    # A 40-byte header with channel masks (compression 3) keeps them right after it.
    palette_end = header + colors * 4 + (12 if compression == 3 and header == 40 else 0)
    stride = ((width * depth + 31) // 32) * 4
    pixel_end = palette_end + stride * height
    if pixel_end > len(data):
        raise ValueError("incomplete ICO bitmap")
    if check_indices and depth <= 8 and colors < 1 << depth:
        for start in range(palette_end, pixel_end, stride):
            _check_indices(data[start:start + stride], depth, width, colors)
    return header, depth, palette_end, stride, pixel_end


def whole_ico(data):
    """Whether the ICO directory names at least one image and every one of them is complete and drawable."""
    count = int.from_bytes(data[4:6], "little")
    end = 6 + 16 * count
    if not 0 < count <= MAX_ICO_IMAGES or end > len(data):
        return False
    pixels = 0
    try:
        for width, height, size, offset in struct.iter_unpack("<BB6xII", data[6:end]):
            if offset < end or offset + size > len(data):
                return False
            frame = data[offset:offset + size]
            png = frame.startswith(PNG_SIGNATURE)
            # A PNG is as large as its own header says, whatever the directory says.
            width, height = struct.unpack_from(">II", frame, 16) if png else (width or 256, height or 256)
            pixels += width * height
            if pixels > MAX_ICO_PIXELS:
                return False
            if png:
                _png_image(frame)
            else:
                _dib_layout(frame, width, height, compressions=(0, 3))
    except (ValueError, struct.error, zlib.error):
        return False
    return True


def _png_pixels(data):
    # Only accepted images are classified: their indices are not checked a second time, and one outside
    # the palette would still raise while the pixels are read.
    depth, kind, step, palette, transparent, passes, inflated = _png_image(data, check_indices=False)
    for columns, row in _png_rows(step, passes, inflated):
        yield from _png_row_pixels(row, columns, depth, kind, palette, transparent)


def _dib_pixels(data, width, height):
    header, depth, palette_end, stride, pixel_end = _dib_layout(data, width, height, check_indices=False)
    mask_stride = ((width + 31) // 32) * 4
    palette = tuple((r, g, b) for b, g, r, _ in struct.iter_unpack("BBBB", data[header:palette_end]))
    alpha = depth == 32 and any(data[palette_end + 3:pixel_end:4])
    mask = not alpha and len(data) >= pixel_end + mask_stride * height
    for y in range(height):
        offset = palette_end + stride * y
        row = data[offset:offset + stride]
        indices = _samples(row, depth) if palette else ()
        for x in range(width):
            if palette:
                rgb = palette[next(indices)]
            elif depth == 16:
                value = struct.unpack_from("<H", row, x * 2)[0]
                rgb = tuple(((value >> shift) & 31) * 255 // 31 for shift in (10, 5, 0))
            else:
                start = x * (depth // 8)
                blue, green, red = row[start:start + 3]
                rgb = (red, green, blue)
                if alpha and not row[start + 3]:
                    continue
            if not mask or not data[pixel_end + mask_stride * y + x // 8] & (128 >> (x % 8)):
                yield rgb


def _ico_tone(data):
    count = struct.unpack_from("<H", data, 4)[0]
    directory_end = 6 + 16 * count
    if not 0 < count <= MAX_ICO_IMAGES or directory_end > len(data):
        return "color"
    tones = set()
    for index in range(count):
        width, height, _, _, _, _, size, offset = struct.unpack_from("<BBBBHHII", data, 6 + index * 16)
        if offset < directory_end or offset + size > len(data):
            return "color"
        frame = data[offset:offset + size]
        pixels = _png_pixels(frame) if frame.startswith(PNG_SIGNATURE) else _dib_pixels(frame, width or 256, height or 256)
        tones.add(_tone(pixels))
        if "color" in tones or len(tones) > 1:
            return "color"
    return tones.pop()


SVG_SHAPES = {"circle", "ellipse", "line", "path", "polygon", "polyline", "rect", "text", "tspan"}
SVG_COMPLEX = {"animate", "animatecolor", "filter", "image", "set", "style", "use"}
SVG_PAINTS = {"black": "#000", "white": "#fff", "gray": "#808080", "grey": "#808080",
              "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9", "lightgray": "#d3d3d3", "lightgrey": "#d3d3d3",
              "silver": "#c0c0c0", "dimgray": "#696969", "dimgrey": "#696969"}


def _svg_rgb(paint):
    paint = SVG_PAINTS.get(paint, paint)
    if re.fullmatch(r"#[0-9a-f]{3}|#[0-9a-f]{6}", paint):
        components = paint[1:]
        if len(components) == 3:
            return tuple(int(value * 2, 16) for value in components)
        return tuple(bytes.fromhex(components))
    match = re.fullmatch(r"rgb\(\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*[, ]\s*(\d{1,3})\s*\)", paint)
    if match:
        return tuple(min(255, int(value)) for value in match.groups())
    raise ValueError("unsupported SVG paint")


def _refuse_doctype(*_declaration):
    raise ValueError("SVG with a DOCTYPE")


def _svg_pixels(data):
    # The caller has bounded the input size. Expat reads the encoding here as ElementTree does (UTF-16
    # too), so a DOCTYPE cannot hide in it, and entities can only be declared inside one.
    checker = expat.ParserCreate()
    checker.StartDoctypeDeclHandler = _refuse_doctype
    checker.Parse(data, True)
    root = ElementTree.fromstring(data)  # noqa: S314 - expat has just refused any DOCTYPE, so no entity is declared
    if any(element.tag.rsplit("}", 1)[-1].lower() in SVG_COMPLEX for element in root.iter()):
        raise ValueError("unsupported SVG element")
    stack = [(root, "black", "none", "black")]
    while stack:
        element, fill, stroke, color = stack.pop()
        tag = element.tag.rsplit("}", 1)[-1].lower()
        if tag == "defs":
            continue
        props = dict(element.attrib)
        for declaration in props.get("style", "").split(";"):
            name, colon, value = declaration.partition(":")
            if colon:
                props[name.strip().lower()] = value.strip()
        if any(props.get(name) not in (None, "none") for name in ("marker", "marker-start", "marker-mid", "marker-end")):
            raise ValueError("unsupported SVG marker")
        if props.get("display") == "none" or props.get("opacity") in ("0", "0.0"):
            continue
        fill, stroke, color = (props.get(name, inherited).strip().lower()
                               for name, inherited in (("fill", fill), ("stroke", stroke), ("color", color)))
        if tag in SVG_SHAPES and props.get("visibility") != "hidden":
            for name, paint in (("fill", fill if tag != "line" else "none"), ("stroke", stroke)):
                if paint in ("none", "transparent") or props.get(name + "-opacity") in ("0", "0.0"):
                    continue
                yield _svg_rgb(color if paint == "currentcolor" else paint)
        stack.extend((child, fill, stroke, color) for child in element)


def classify_icon(extension, data):
    try:
        if extension == ".png":
            return _tone(_png_pixels(data))
        if extension == ".ico":
            return _ico_tone(data)
        if extension == ".svg":
            return _tone(_svg_pixels(data))
    # LookupError covers IndexError and an XML declaration naming an unknown encoding.
    except (ElementTree.ParseError, expat.ExpatError, LookupError, RuntimeError, ValueError,
            struct.error, zlib.error):
        pass
    return "color"
