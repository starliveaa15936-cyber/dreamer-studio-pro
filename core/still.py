"""Open a still the same way everywhere: upright as the camera held it, transparent parts black."""

from PIL import Image, ImageOps


def has_alpha(image):
    return image.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in image.info


def flat(image):
    """RGB. Dropping the alpha channel instead would show whatever colour is stored behind transparent pixels."""
    image = ImageOps.exif_transpose(image)
    if not has_alpha(image):
        return image.convert("RGB")
    image = image.convert("RGBA")
    return Image.alpha_composite(Image.new("RGBA", image.size, (0, 0, 0, 255)), image).convert("RGB")


def open_still(path, side=None):
    """``side`` lets a JPEG be decoded at a smaller size, but never smaller than this."""
    with Image.open(path) as image:
        if side:
            image.draft("RGB", (side, side))
        return flat(image)
