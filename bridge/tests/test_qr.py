# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

import io

import pytest
import zxingcpp
from PIL import Image

from m2s_bridge.qr import QrError, decode_matter_qr

CODE = "MT:Y.K9042C00KA0648G00"


def qr_photo(text, canvas=(1600, 1200), fmt="JPEG"):
    """Kod QR wklejony w większe „zdjęcie”, jak naklejka sfotografowana telefonem."""
    code = zxingcpp.write_barcode_to_image(zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode), scale=8)
    qr = Image.frombuffer("L", (code.shape[1], code.shape[0]), bytes(memoryview(code)))
    photo = Image.new("RGB", canvas, (205, 200, 190))
    photo.paste(qr.convert("RGB").rotate(12, expand=True, fillcolor=(205, 200, 190)), (500, 300))
    out = io.BytesIO()
    photo.save(out, fmt)
    return out.getvalue()


def test_reads_matter_code_from_photo():
    assert decode_matter_qr(qr_photo(CODE)) == CODE
    assert decode_matter_qr(qr_photo(CODE, canvas=(5000, 3800), fmt="PNG")) == CODE  # duże zdjęcie jest zmniejszane


def test_other_qr_code_is_rejected():
    with pytest.raises(QrError, match="nie jest kod parowania Matter"):
        decode_matter_qr(qr_photo("https://www.ikea.com/"))


def test_photo_without_code_and_garbage():
    blank = io.BytesIO()
    Image.new("RGB", (800, 600), (120, 130, 140)).save(blank, "JPEG")
    with pytest.raises(QrError, match="nie znaleziono"):
        decode_matter_qr(blank.getvalue())
    with pytest.raises(QrError, match="zdjęcia"):
        decode_matter_qr(b"to nie jest obraz")


# --- klatki podglądu aparatu (skanowanie na żywo) -------------------------------------------------

from m2s_bridge.qr import FRAME_MAX_BYTES, decode_matter_frame, matter_code  # noqa: E402


def test_frame_with_matter_code():
    assert decode_matter_frame(qr_photo(CODE, canvas=(1000, 750))) == (CODE, False)
    # klatka większa niż 1280 px jest zmniejszana
    assert decode_matter_frame(qr_photo(CODE, canvas=(1900, 1400), fmt="PNG")) == (CODE, False)


def test_frame_with_other_code_or_none():
    assert decode_matter_frame(qr_photo("https://www.ikea.com/", canvas=(1000, 750))) == (None, True)
    blank = io.BytesIO()
    Image.new("RGB", (1000, 750), (120, 130, 140)).save(blank, "JPEG")
    assert decode_matter_frame(blank.getvalue()) == (None, False)


def test_frame_limits_and_garbage():
    with pytest.raises(QrError, match="klatki"):
        decode_matter_frame(b"to nie jest obraz")
    with pytest.raises(QrError, match="za duża"):
        decode_matter_frame(b"\xff" * (FRAME_MAX_BYTES + 1))
    huge = io.BytesIO()
    Image.new("L", (3000, 2000), 255).save(huge, "PNG")   # mały plik, ale 6 Mpx po rozpakowaniu
    assert len(huge.getvalue()) < FRAME_MAX_BYTES
    with pytest.raises(QrError, match="za duża"):
        decode_matter_frame(huge.getvalue())


def test_matter_code_validates_with_pairing_parser():
    assert matter_code([CODE]) == (CODE, False)
    assert matter_code(["https://www.ikea.com/", CODE]) == (CODE, False)
    assert matter_code(["MT:ABC"]) == (None, True)            # uszkodzony kod Matter = inny kod
    assert matter_code(["MT:Y.K9042C00KA0648G0"]) == (None, True)
    assert matter_code(["WIFI:S:dom;;"]) == (None, True)
    assert matter_code([]) == (None, False)
    assert matter_code(["MT:" + "0" * 600]) == (None, True)


def test_photo_pixel_and_size_limits_checked_before_decoding():
    """R4 L12: zdjęcie ma limit pikseli sprawdzany przed rozpakowaniem (jak klatka) i limit rozmiaru."""
    from m2s_bridge.qr import PHOTO_MAX_BYTES

    huge = io.BytesIO()
    Image.new("1", (8000, 7000), 1).save(huge, "PNG")   # 56 Mpx w małym pliku
    assert len(huge.getvalue()) < 1_000_000
    with pytest.raises(QrError, match="za dużo pikseli"):
        decode_matter_qr(huge.getvalue())
    with pytest.raises(QrError, match="za duże"):
        decode_matter_qr(b"\xff" * (PHOTO_MAX_BYTES + 1))
    # duże zdjęcie z aparatu (JPEG) dalej czytelne - rozpakowane od razu w szarości i mniejszej skali
    assert decode_matter_qr(qr_photo(CODE, canvas=(6000, 4500))) == CODE
