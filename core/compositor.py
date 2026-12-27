import io
from PIL import Image, ImageOps


def apply_background(cutout_bytes, mode="transparent", color="#FFFFFF", bg_path=None):
    cutout = Image.open(io.BytesIO(cutout_bytes)).convert("RGBA")
    bg = None

    if mode == "color":
        bg = Image.new("RGB", cutout.size, _parse_hex(color))
    elif mode == "image" and bg_path:
        width, height = cutout.size
        with Image.open(bg_path) as src:
            upload = src.convert("RGBA")
        upload.thumbnail((width, height), Image.LANCZOS)
        left = (width - upload.width) // 2
        top = (height - upload.height) // 2
        bg = Image.new("RGBA", cutout.size, (255, 255, 255, 255))
        bg.paste(upload, (left, top), upload)
    else:
        return _as_bytes(cutout, "PNG")

    # Mode color/image background-nya selalu solid (putih menembus bagian
    # transparan gambar yang diunggah) sehingga hasil akhir wajib opak penuh.
    bg = bg.convert("RGBA")
    bg.putalpha(255)
    # alpha_composite, bukan paste: paste mencampur alpha cutout ke dalam alpha
    # background sehingga piksel tepi keluar dengan alpha < 255 (min ~191) --
    # PNG hasil unduhan jadi punya tepi semi-transparan yang berbayang saat
    # dibuka di viewer berlatar gelap. alpha_composite menghasilkan alpha = a_fg
    # + a_bg*(1-a_fg); background solid/gambar opak -> hasilnya opak penuh.
    return _as_bytes(Image.alpha_composite(bg, cutout), "PNG")


def _parse_hex(value):
    """'#RGB' atau '#RRGGBB' -> (r, g, b). Raise ValueError bila tidak valid."""
    if not isinstance(value, str):
        raise ValueError("color harus string hex")
    v = value.strip().lstrip("#")
    if len(v) == 3:
        v = "".join(ch * 2 for ch in v)
    if len(v) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in v):
        raise ValueError(f"color tidak valid: {value!r}")
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def _as_bytes(image, fmt):
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    buffer.seek(0)
    return buffer.getvalue()