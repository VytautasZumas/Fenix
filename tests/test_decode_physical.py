"""
Testes da decodificação física (placas de prefixo, placa numérica 1248, QR, OCR).
Gera imagens sintéticas em tempo de execução — não depende de arquivos externos.

Uso:  PYTHONPATH=<raiz> .venv/bin/python tests/test_decode_physical.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.decode_physical import (
    words_from_prefixes, words_from_numbers, decode_qr, ocr_seed,
)

SEED = "abandon ability able about above absent absorb abstract absurd abuse access accident"
TMP = tempfile.mkdtemp(prefix="fenix_decode_")


def ok(name):
    print(f"  ✓ {name}")


def test_prefixes():
    res = words_from_prefixes(["aban", "abou", "acce"])
    assert res[0]["word"] == "abandon" and res[0]["exact"]
    assert res[1]["word"] == "about"
    assert res[2]["word"] == "access"
    ok("placa de prefixo (4 letras) -> palavra BIP39 completa")


def test_prefix_fuzzy():
    # 'abst' seria 'abstract'? não: 'abst'->abstract. Erro proposital 'abzt'
    res = words_from_prefixes(["abzt"])
    assert res[0]["word"] is None
    assert any("abst" in s or s == "abstract" for s in res[0]["suggestions"]), res[0]
    ok("prefixo com letra errada -> sugestões fuzzy")


def test_numbers_1248():
    # 'abandon' é índice 0 (número 1 na base 1); 'ability' índice 1 (número 2)
    words = words_from_numbers([1, 2], base_start=1)
    assert words == ["abandon", "ability"], words
    words0 = words_from_numbers([0, 1], base_start=0)
    assert words0 == ["abandon", "ability"], words0
    ok("placa numérica 1248 (base 1 e base 0)")


def test_numbers_out_of_range():
    try:
        words_from_numbers([3000], base_start=1)
        raise AssertionError("deveria barrar número fora da faixa")
    except ValueError:
        ok("placa numérica: número fora de faixa é rejeitado")


def _make_qr(text, path):
    import qrcode
    qrcode.make(text).save(path)


def test_qr():
    path = os.path.join(TMP, "seed_qr.png")
    _make_qr(SEED, path)
    decoded = decode_qr(path)
    assert SEED in decoded, f"QR não decodificado corretamente: {decoded}"
    ok("QR code -> seed phrase recuperada")


def _render_text(text, path):
    from PIL import Image, ImageDraw, ImageFont
    lines = [text[i:i+40] for i in range(0, len(text), 40)] or [text]
    # tenta uma fonte real do macOS para OCR limpo
    font = None
    for fp in ["/System/Library/Fonts/Supplemental/Arial.ttf",
               "/System/Library/Fonts/Helvetica.ttc",
               "/Library/Fonts/Arial.ttf"]:
        if os.path.exists(fp):
            font = ImageFont.truetype(fp, 40)
            break
    if font is None:
        font = ImageFont.load_default()
    img = Image.new("RGB", (900, 80 + 60 * len(text.split())), "white")
    d = ImageDraw.Draw(img)
    y = 20
    for w in text.split():
        d.text((30, y), w, fill="black", font=font)
        y += 55
    img.save(path)


def test_ocr():
    path = os.path.join(TMP, "seed_text.png")
    _render_text(SEED, path)
    result = ocr_seed(path)
    resolved = set(result["resolved"])
    expected = set(SEED.split())
    hit = len(resolved & expected)
    # OCR de texto renderizado limpo deve resolver a grande maioria.
    assert hit >= len(expected) - 2, f"OCR resolveu só {hit}/{len(expected)}: {result['raw_text']!r}"
    ok(f"OCR de seed impressa -> {hit}/{len(expected)} palavras casadas com BIP39")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    print(f"Rodando {len(tests)} testes de decodificação física...\n")
    for t in tests:
        t()
    print("\nTODOS OS TESTES PASSARAM.")
