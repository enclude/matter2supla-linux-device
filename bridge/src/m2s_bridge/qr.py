# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Odczyt kodu parowania Matter (MT:…) z kodu QR: ze zdjęcia i z pojedynczej klatki podglądu aparatu."""

from __future__ import annotations

import io

import zxingcpp
from PIL import Image, ImageOps, UnidentifiedImageError

from .ble_phone import PairingCodeError, parse_pairing_code

MAX_SIDE = 2400  # większe zdjęcia są zmniejszane - kod QR pozostaje czytelny, a dekodowanie szybkie
Image.MAX_IMAGE_PIXELS = 60_000_000
# Zdjęcie (POST /api/qr): limity sprawdzane przed rozpakowaniem obrazu, jak przy klatce podglądu.
PHOTO_MAX_BYTES = 30 * 1024 * 1024
PHOTO_MAX_PIXELS = 50_000_000    # aparat 50 Mpx; większe (tryb 108/200 Mpx) - za dużo pamięci na RPi
PHOTO_DECODE_SIDE = 4800         # JPEG rozpakowywany od razu w odcieniach szarości, najwyżej ok. 2x MAX_SIDE


TILE_GRID = 4  # drugie podejście: zdjęcie dzielone na zachodzące na siebie wycinki
TILE_SCALES = (1.0, 0.5, 2.0)


def _scan(image: Image.Image) -> list[str]:
    results = zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode, try_rotate=True, try_downscale=True)
    return [r.text.strip() for r in results]


def _read(image: Image.Image) -> list[str]:
    """Teksty kodów QR ze zdjęcia; kolejne, coraz kosztowniejsze podejścia aż do pierwszego kodu Matter.

    Mała naklejka na zdjęciu z telefonu (kilkanaście megapikseli, kod zajmuje ułamek kadru, bywa
    na zaokrąglonej, błyszczącej powierzchni) często nie daje się odczytać z całego kadru, a daje
    się z wycinka w odpowiedniej skali i po wyrównaniu kontrastu.
    """
    small = image
    if max(image.size) > MAX_SIDE:
        small = image.copy()
        small.thumbnail((MAX_SIDE, MAX_SIDE))
    found = _scan(small)
    if any(text.startswith("MT:") for text in found):
        return found
    gray = image.convert("L")
    width, height = gray.size
    tile_w, tile_h = width * 2 // (TILE_GRID + 1), height * 2 // (TILE_GRID + 1)
    for scale in TILE_SCALES:
        for row in range(TILE_GRID):
            for column in range(TILE_GRID):
                left, top = column * tile_w // 2, row * tile_h // 2
                tile = gray.crop((left, top, min(width, left + tile_w), min(height, top + tile_h)))
                if scale != 1.0:
                    size = (int(tile.width * scale), int(tile.height * scale))
                    if min(size) < 64 or max(size) > 2 * MAX_SIDE:
                        continue
                    tile = tile.resize(size, Image.LANCZOS)
                for variant in (tile, ImageOps.autocontrast(tile, cutoff=2)):
                    texts = _scan(variant)
                    if any(text.startswith("MT:") for text in texts):
                        return texts
                    found += [text for text in texts if text not in found]
    return found


class QrError(ValueError):
    """Na zdjęciu nie ma czytelnego kodu Matter - treść trafia do użytkownika."""


def decode_matter_qr(data: bytes) -> str:
    if len(data) > PHOTO_MAX_BYTES:
        raise QrError("za duże zdjęcie (najwyżej 30 MB)")
    try:
        image = Image.open(io.BytesIO(data))   # tylko nagłówek - rozmiar znany przed rozpakowaniem
        if image.width * image.height > PHOTO_MAX_PIXELS:
            raise QrError("zdjęcie ma za dużo pikseli - zrób je w zwykłej rozdzielczości aparatu (do 50 Mpx)")
        image.draft("L", (PHOTO_DECODE_SIDE, PHOTO_DECODE_SIDE))   # JPEG: od razu szarość i mniejsza skala
        image = ImageOps.exif_transpose(image).convert("L")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as err:
        if isinstance(err, QrError):
            raise
        raise QrError("nie udało się odczytać pliku jako zdjęcia") from err
    texts = _read(image)
    for text in texts:
        if text.startswith("MT:"):
            return text
    if texts:
        raise QrError("na zdjęciu jest kod QR, ale to nie jest kod parowania Matter (powinien zaczynać się od MT:)")
    raise QrError("nie znaleziono kodu QR - zrób ostrzejsze zdjęcie z bliska, bez odblasków")


# Skanowanie na żywo (zakładka Parowanie): przeglądarka bez BarcodeDetector wysyła co ok. pół sekundy jedną
# zmniejszoną klatkę podglądu. Tu tylko szybkie podejście (bez wycinków jak przy zdjęciu) - następna klatka
# przyjdzie za chwilę, a użytkownik i tak poprawia kadr, patrząc na podgląd.
FRAME_MAX_BYTES = 1_500_000      # klatka 1000 px w JPEG 0,7 ma zwykle 50-200 KB
FRAME_MAX_PIXELS = 4_000_000     # sprawdzane przed rozpakowaniem obrazu
FRAME_MAX_SIDE = 1280
TEXT_MAX_LEN = 512               # treść kodu QR odczytana przez przeglądarkę (BarcodeDetector)


def matter_code(texts: list[str]) -> tuple[str | None, bool]:
    """Pierwszy poprawny kod parowania Matter z listy treści kodów QR oraz informacja, czy były inne kody.

    Poprawność sprawdza ten sam odczyt co przy parowaniu przez Bluetooth telefonu (`parse_pairing_code`), więc
    uszkodzony albo obcy kod `MT:` nie trafia do pola kodu. Treść kodu nie trafia do dziennika ani do błędu.
    """
    other = False
    for text in texts:
        text = text.strip()
        if text.startswith("MT:") and len(text) <= TEXT_MAX_LEN:
            try:
                parse_pairing_code(text)
            except PairingCodeError:
                other = True
                continue
            return text, False
        other = other or bool(text)
    return None, other


def decode_matter_frame(data: bytes) -> tuple[str | None, bool]:
    """Kod Matter z klatki podglądu aparatu: (kod albo None, czy w kadrze był inny kod QR)."""
    if len(data) > FRAME_MAX_BYTES:
        raise QrError("za duża klatka obrazu")
    unreadable = (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError)
    try:
        image = Image.open(io.BytesIO(data))   # tylko nagłówek - rozmiar znany przed rozpakowaniem
    except unreadable as err:
        raise QrError("nie udało się odczytać klatki jako obrazu") from err
    if image.width * image.height > FRAME_MAX_PIXELS:
        raise QrError("za duża klatka obrazu")
    try:
        image = image.convert("L")
    except unreadable as err:
        raise QrError("nie udało się odczytać klatki jako obrazu") from err
    if max(image.size) > FRAME_MAX_SIDE:
        image.thumbnail((FRAME_MAX_SIDE, FRAME_MAX_SIDE))
    texts = _scan(image)
    if not texts:
        texts = _scan(ImageOps.autocontrast(image, cutoff=2))   # błyszcząca naklejka, słabe światło
    return matter_code(texts)


# Obraz kodu QR zapisanego kodu parowania (szczegóły urządzenia w panelu): generowany lokalnie, bez usług
# zewnętrznych. zxing-cpp >= 2.3 ma create_barcode, starsze tylko write_barcode (oba dają obraz w odcieniach
# szarości, jeden piksel na moduł).
QR_IMAGE_SCALE = 8
QR_QUIET_MODULES = 4   # margines wymagany przez specyfikację QR


def encode_qr_png(text: str, scale: int = QR_IMAGE_SCALE) -> bytes:
    """PNG z kodem QR o treści `text` (czarne moduły na białym tle, z marginesem)."""
    create = getattr(zxingcpp, "create_barcode", None)
    if create is not None:
        bitmap = create(text, zxingcpp.BarcodeFormat.QRCode).to_image(scale=1, add_quiet_zones=False)
    else:   # pragma: no cover - zxing-cpp 2.2
        bitmap = zxingcpp.write_barcode(zxingcpp.BarcodeFormat.QRCode, text, quiet_zone=0)
    view = memoryview(bitmap)
    height, width = view.shape[0], view.shape[1]
    image = Image.frombytes("L", (width, height), view.tobytes())
    image = ImageOps.expand(image, border=QR_QUIET_MODULES, fill=255)
    image = image.resize((image.width * scale, image.height * scale), Image.NEAREST)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()
