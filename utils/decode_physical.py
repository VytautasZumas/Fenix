"""
Decodificação de backups físicos de seed apreendidos em diligências.

Cobre os formatos que a perícia costuma encontrar:
- Placa numérica 1248 (números 1-2048 por palavra) — já suportada na interface.
- Placas por prefixo de 4 letras (Cryptosteel, Billfodl, Keystone): no BIP39 as 4
  primeiras letras identificam a palavra de forma única.
- QR code (foto/print de seed exportada).
- OCR de seed manuscrita/impressa fotografada, com correção fuzzy contra a wordlist.

As dependências pesadas (OpenCV/pytesseract/pyzbar) são importadas sob demanda para
que o módulo carregue mesmo numa máquina sem elas — a função avisa o que instalar.
"""

from difflib import get_close_matches

from .bip39_wordlist import WORD_LIST

_WL_SET = set(WORD_LIST)
# No BIP39 as 4 primeiras letras são únicas — base para placas de prefixo.
_PREFIX4 = {w[:4]: w for w in WORD_LIST}


# ---------------------------------------------------------------------------
# Placas por prefixo (Cryptosteel / Billfodl / Keystone)
# ---------------------------------------------------------------------------

def words_from_prefixes(prefixes, fuzzy=True):
    """
    Converte prefixos (tipicamente 4 letras) nas palavras BIP39 completas.

    Retorna lista de dicts {input, word, exact, suggestions}. Quando o prefixo não
    casa exatamente (letra ilegível/errada), sugere as palavras mais próximas.
    """
    out = []
    for p in prefixes:
        p = (p or "").strip().lower()
        entry = {"input": p, "word": None, "exact": False, "suggestions": []}
        if p in _WL_SET:
            entry["word"] = p
            entry["exact"] = True
        elif p[:4] in _PREFIX4:
            entry["word"] = _PREFIX4[p[:4]]
            entry["exact"] = True
        elif fuzzy and p:
            # tenta por prefixo aproximado e por palavra inteira
            cand = get_close_matches(p, list(_PREFIX4.keys()), n=3, cutoff=0.5)
            sugg = [_PREFIX4[c] for c in cand]
            sugg += [w for w in get_close_matches(p, WORD_LIST, n=3, cutoff=0.5) if w not in sugg]
            entry["suggestions"] = sugg[:5]
        out.append(entry)
    return out


# ---------------------------------------------------------------------------
# Placa numérica 1248 (números 1-2048 por palavra)
# ---------------------------------------------------------------------------

def words_from_numbers(numbers, base_start=1):
    """
    Converte números de placa (1-2048 na base 1, ou 0-2047 na base 0) em palavras.
    Levanta ValueError em número fora de faixa.
    """
    words = []
    for i, n in enumerate(numbers):
        n = int(n)
        if base_start == 1:
            if not (1 <= n <= 2048):
                raise ValueError(f"Palavra #{i+1}: {n} fora da faixa 1-2048 (base 1).")
            idx = n - 1
        else:
            if not (0 <= n <= 2047):
                raise ValueError(f"Palavra #{i+1}: {n} fora da faixa 0-2047 (base 0).")
            idx = n
        words.append(WORD_LIST[idx])
    return words


# ---------------------------------------------------------------------------
# QR code
# ---------------------------------------------------------------------------

def decode_qr(image_path):
    """
    Lê QR codes de uma imagem. Retorna lista de strings decodificadas.

    Usa o detector nativo do OpenCV (sem dependência de lib externa — mais fácil de
    empacotar para as delegacias). Se o pyzbar+zbar estiver disponível, também tenta
    por ele (cobre mais formatos de código de barras e QR de baixa qualidade).
    """
    try:
        import cv2
    except ImportError as e:
        raise RuntimeError("Leitura de QR indisponível: instale 'opencv-python-headless'.") from e

    img = cv2.imread(image_path)
    if img is None:
        raise ValueError(f"Não foi possível abrir a imagem: {image_path}")

    found = []

    # 1) Detector embutido do OpenCV (não precisa de zbar).
    try:
        detector = cv2.QRCodeDetector()
        ok, decoded, _pts, _ = detector.detectAndDecodeMulti(img)
        if ok:
            found.extend([d for d in decoded if d])
        elif not found:
            single, _pts2, _ = detector.detectAndDecode(img)
            if single:
                found.append(single)
    except Exception:
        pass

    # 2) Reforço opcional via pyzbar (se a lib nativa estiver instalada).
    try:
        from pyzbar.pyzbar import decode as zbar_decode
        for r in zbar_decode(img):
            s = r.data.decode("utf-8", "replace")
            if s not in found:
                found.append(s)
    except Exception:
        pass

    return found


# ---------------------------------------------------------------------------
# OCR de seed fotografada/manuscrita
# ---------------------------------------------------------------------------

def _preprocess_for_ocr(image_path):
    import cv2
    img = cv2.imread(image_path)
    if img is None:
        raise ValueError(f"Não foi possível abrir a imagem: {image_path}")
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    # Binarização adaptativa ajuda com fotos irregulares/manuscritas.
    gray = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    return gray


def ocr_text(image_path, lang="eng"):
    """Extrai texto bruto de uma imagem via Tesseract."""
    try:
        import pytesseract
    except ImportError as e:
        raise RuntimeError(
            "OCR indisponível: instale 'pytesseract' e o binário 'tesseract' "
            "(macOS: brew install tesseract)."
        ) from e
    img = _preprocess_for_ocr(image_path)
    return pytesseract.image_to_string(img, lang=lang)


def tokens_to_bip39(tokens, max_suggestions=3):
    """
    Casa uma lista de tokens (palavras lidas) contra a wordlist BIP39.

    Para cada token: exato, ou por prefixo de 4 letras, ou sugestões fuzzy.
    Retorna {tokens:[{input, word, exact, suggestions}], resolved:[palavras exatas]}.
    """
    detail = []
    resolved = []
    for t in tokens:
        t = (t or "").strip().lower()
        if not t:
            continue
        entry = {"input": t, "word": None, "exact": False, "suggestions": []}
        if t in _WL_SET:
            entry.update(word=t, exact=True)
            resolved.append(t)
        elif t[:4] in _PREFIX4 and len(t) >= 4:
            entry.update(word=_PREFIX4[t[:4]], exact=True)
            resolved.append(_PREFIX4[t[:4]])
        else:
            entry["suggestions"] = get_close_matches(t, WORD_LIST, n=max_suggestions, cutoff=0.6)
        detail.append(entry)
    return {"tokens": detail, "resolved": resolved}


def ocr_seed(image_path, lang="eng"):
    """
    Pipeline completo: OCR da imagem -> tokens -> casamento BIP39.
    Retorna o resultado de tokens_to_bip39 mais o texto bruto para conferência.
    """
    text = ocr_text(image_path, lang=lang)
    tokens = text.replace("\n", " ").split()
    result = tokens_to_bip39(tokens)
    result["raw_text"] = text
    return result
