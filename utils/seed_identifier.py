"""
seed_identifier.py - Identificação do tipo de seed (frase mnemônica) - PROTÓTIPO

Uso offline. Não consulta a internet e não deriva endereços: só diz
"que tipo de seed é esta" e quais checksums batem.

Dependências (já no requirements da Fenix): bip_utils (>=2.10),
shamir-mnemonic (SLIP39) e polyseed (Monero Polyseed). Funciona com a
bip_utils 2.10 do venv312; usa os validadores novos se existirem.

    from utils.seed_identifier import identify_seed
    r = identify_seed("abandon abandon ... about")
    r["candidates"]  -> lista ordenada por confiança
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
import zlib
from difflib import get_close_matches

import hashlib
import hmac as _hmac

import bip_utils as bu

try:                                   # SLIP39 (Trezor Shamir)
    from shamir_mnemonic.share import Share as _SlipShare
    from shamir_mnemonic.wordlist import WORDLIST as _SLIP39_WORDS
    from shamir_mnemonic import combine_mnemonics as _slip_combine
except Exception:                      # pragma: no cover
    _SlipShare, _SLIP39_WORDS, _slip_combine = None, [], None

try:                                   # Monero Polyseed
    from polyseed import Polyseed as _Polyseed
except Exception:                      # pragma: no cover
    _Polyseed = None

# Bytewords (SSKR / Blockchain Commons), 256 palavras, ordem = valor do byte.
BYTEWORDS_LIST = ["able", "acid", "also", "apex", "aqua", "arch", "atom", "aunt", "away", "axis", "back", "bald", "barn", "belt", "beta", "bias", "blue", "body", "brag", "brew", "bulb", "buzz", "calm", "cash", "cats", "chef", "city", "claw", "code", "cola", "cook", "cost", "crux", "curl", "cusp", "cyan", "dark", "data", "days", "deli", "dice", "diet", "door", "down", "draw", "drop", "drum", "dull", "duty", "each", "easy", "echo", "edge", "epic", "even", "exam", "exit", "eyes", "fact", "fair", "fern", "figs", "film", "fish", "fizz", "flap", "flew", "flux", "foxy", "free", "frog", "fuel", "fund", "gala", "game", "gear", "gems", "gift", "girl", "glow", "good", "gray", "grim", "guru", "gush", "gyro", "half", "hang", "hard", "hawk", "heat", "help", "high", "hill", "holy", "hope", "horn", "huts", "iced", "idea", "idle", "inch", "inky", "into", "iris", "iron", "item", "jade", "jazz", "join", "jolt", "jowl", "judo", "jugs", "jump", "junk", "jury", "keep", "keno", "kept", "keys", "kick", "kiln", "king", "kite", "kiwi", "knob", "lamb", "lava", "lazy", "leaf", "legs", "liar", "limp", "lion", "list", "logo", "loud", "love", "luau", "luck", "lung", "main", "many", "math", "maze", "memo", "menu", "meow", "mild", "mint", "miss", "monk", "nail", "navy", "need", "news", "next", "noon", "note", "numb", "obey", "oboe", "omit", "onyx", "open", "oval", "owls", "paid", "part", "peck", "play", "plus", "poem", "pool", "pose", "puff", "puma", "purr", "quad", "quiz", "race", "ramp", "real", "redo", "rich", "road", "rock", "roof", "ruby", "ruin", "runs", "rust", "safe", "saga", "scar", "sets", "silk", "skew", "slot", "soap", "solo", "song", "stub", "surf", "swan", "taco", "task", "taxi", "tent", "tied", "time", "tiny", "toil", "tomb", "toys", "trip", "tuna", "twin", "ugly", "undo", "unit", "urge", "user", "vast", "very", "veto", "vial", "vibe", "view", "visa", "void", "vows", "wall", "wand", "warm", "wasp", "wave", "waxy", "webs", "what", "when", "whiz", "wolf", "work", "yank", "yawn", "yell", "yoga", "yurt", "zaps", "zero", "zest", "zinc", "zone", "zoom"]

# ---------------------------------------------------------------- normalização

_NUM_PREFIX = re.compile(r"^\s*\d+\s*[.)\-:]\s*")


def normalize(text: str) -> list[str]:
    """Aceita palavras separadas por espaço, vírgula, quebra de linha ou
    listas numeradas ("1. abandon"). Minúsculas + NFKD (igual BIP39)."""
    text = unicodedata.normalize("NFKD", text or "").lower()
    lines = [_NUM_PREFIX.sub("", ln) for ln in text.splitlines()]
    text = " ".join(lines)
    text = re.sub(r"[,;\t]+", " ", text)
    text = re.sub(r"\b\d+\s*[.)]\s*", " ", text)          # "1) word 2) word"
    return [w for w in text.split() if w]


def _strip_accents(w: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", w)
                   if not unicodedata.combining(c))


# ---------------------------------------------------------------- wordlists

def _load_wordlists() -> dict[str, set[str]]:
    from bip_utils.bip.bip39.bip39_mnemonic_utils import Bip39WordsListGetter
    from bip_utils.electrum.mnemonic_v1.electrum_v1_mnemonic_utils import ElectrumV1WordsListGetter
    try:   # bip_utils >= 2.11
        from bip_utils.monero.mnemonic_legacy.monero_mnemonic_utils import MoneroWordsListGetter
    except ImportError:   # bip_utils 2.10 (venv312 da Fenix)
        from bip_utils.monero.mnemonic.monero_mnemonic_utils import MoneroWordsListGetter

    out: dict[str, set[str]] = {}

    def words_of(getter, lang):
        wl = getter().GetByLanguage(lang)
        return {_strip_accents(wl.GetWordAtIdx(i)) for i in range(wl.Length())}

    for lang in bu.Bip39Languages:
        out[f"BIP39/{lang.name.lower()}"] = words_of(Bip39WordsListGetter, lang)
    out["Electrum antigo (v1)"] = words_of(ElectrumV1WordsListGetter, bu.ElectrumV1Languages.ENGLISH)
    for lang in bu.MoneroLanguages:
        out[f"Monero/{lang.name.lower()}"] = words_of(MoneroWordsListGetter, lang)
    if _SLIP39_WORDS:
        out["SLIP39"] = set(_SLIP39_WORDS)
    out["SSKR (Bytewords)"] = set(BYTEWORDS_LIST)
    return out


try:
    WORDLISTS = _load_wordlists()
except Exception as _e:            # não derruba a Fenix se a bip_utils mudar
    print(f"[seed_identifier] falha ao carregar wordlists: {_e}")
    WORDLISTS = {}

BYTEWORDS = BYTEWORDS_LIST

# ---------------------------------------------------------------- testes

def _ok(validator, phrase) -> bool:
    try:
        return bool(validator.IsValid(phrase))
    except Exception:
        return False


def _bu(name):
    """Classe da bip_utils se existir nesta versão, senão None."""
    return getattr(bu, name, None)


def check_slip39(phrase: str) -> bool:
    v = _bu("Slip39MnemonicValidator")
    if v is not None:
        return _ok(v(), phrase)
    if _SlipShare is None:
        return False
    try:
        _SlipShare.from_mnemonic(phrase)
        return True
    except Exception:
        return False


def slip39_split(words: list[str]):
    """Divide a entrada em shares SLIP39 (20 ou 33 palavras cada, coladas em sequência).
    Devolve a lista de shares válidas, ou None se não for SLIP39."""
    n = len(words)
    for size in (20, 33):
        if n >= size and n % size == 0:
            chunks = [" ".join(words[i:i + size]) for i in range(0, n, size)]
            if all(check_slip39(c) for c in chunks):
                return chunks
    return None


def slip39_master_secret(words: list[str], passphrase: str = ""):
    """Recupera o master secret (= seed BIP32 da Trezor) a partir das shares.
    Levanta ValueError explicando o que falta."""
    shares = slip39_split(words)
    if not shares:
        raise ValueError("Não são shares SLIP39 válidas.")
    if _slip_combine is None:
        raise ValueError("Pacote shamir-mnemonic não instalado.")
    try:
        return _slip_combine(shares, (passphrase or "").encode("utf-8"))
    except Exception as e:
        raise ValueError(f"Shares insuficientes ou incompatíveis: {e}")


def slip39_info(words: list[str]) -> dict:
    shares = slip39_split(words) or []
    info = {"shares": len(shares), "ok": False, "threshold": None, "grupos": None}
    if not shares or _SlipShare is None:
        return info
    sh = _SlipShare.from_mnemonic(shares[0])
    info["threshold"] = sh.member_threshold
    info["grupos"] = (sh.group_threshold, sh.group_count)
    try:
        slip39_master_secret(words)
        info["ok"] = True
    except ValueError:
        pass
    return info


def check_polyseed(phrase: str) -> bool:
    v = _bu("MoneroPolyseedMnemonicValidator")
    if v is not None:
        return _ok(v(), phrase)
    if _Polyseed is None:
        return False
    try:
        _Polyseed.decode(phrase)
        return True
    except Exception:
        return False


def check_ton(words: list[str]) -> bool:
    """TON 'basic seed': HMAC-SHA512(frase, '') -> PBKDF2-SHA512
    com sal 'TON seed version', 390 iterações; válido se o 1º byte = 0."""
    if len(words) != 24:
        return False
    en = WORDLISTS.get("BIP39/english", set())
    if not all(w in en for w in words):
        return False
    phrase = " ".join(words).encode()
    ent = _hmac.new(phrase, b"", hashlib.sha512).digest()
    return hashlib.pbkdf2_hmac("sha512", ent, b"TON seed version", 100000 // 256, 64)[0] == 0


def _bits_to_bytes(indexes: list[int], bits_per=11) -> bytes:
    n = 0
    for i in indexes:
        n = (n << bits_per) | i
    total = len(indexes) * bits_per
    nbytes = total // 8
    return (n >> (total - nbytes * 8)).to_bytes(nbytes, "big")


def _crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def check_aezeed(words: list[str]) -> bool:
    """LND/aezeed: 24 palavras BIP39-inglês, 33 bytes, byte0=versão 0,
    últimos 4 bytes = CRC32C (Castagnoli) dos 29 anteriores.
    Não precisa da senha para validar o checksum."""
    if len(words) != 24:
        return False
    en = sorted(WORDLISTS.get("BIP39/english", []))   # lista inglesa é alfabética
    idx = {w: i for i, w in enumerate(en)}
    if not all(w in idx for w in words):
        return False
    raw = _bits_to_bytes([idx[w] for w in words])   # 264 bits = 33 bytes
    if raw[0] != 0:
        return False
    return int.from_bytes(raw[29:33], "big") == _crc32c(raw[:29])


def check_bytewords(words: list[str]) -> bool:
    """SSKR/UR em Bytewords: cada palavra = 1 byte, últimos 4 = CRC32."""
    if not BYTEWORDS or len(words) < 5:
        return False
    idx = {w: i for i, w in enumerate(BYTEWORDS)}
    if not all(w in idx for w in words):
        return False
    raw = bytes(idx[w] for w in words)
    return zlib.crc32(raw[:-4]) == int.from_bytes(raw[-4:], "big")


# ---------------------------------------------------------------- não-mnemônicos

_B58 = r"[1-9A-HJ-NP-Za-km-z]"
NON_MNEMONIC = [
    (re.compile(rf"^[xyzt]prv{_B58}{{107}}$|^[YZUV]prv{_B58}{{107}}$"), "Chave privada estendida (xprv/yprv/zprv)"),
    (re.compile(rf"^[xyzt]pub{_B58}{{107}}$|^[YZUV]pub{_B58}{{107}}$"), "Chave pública estendida (xpub/ypub/zpub) - só observa"),
    (re.compile(rf"^[5][HJK]{_B58}{{49}}$|^[KL]{_B58}{{51}}$"), "Chave privada Bitcoin em WIF"),
    (re.compile(r"^(0x)?[0-9a-fA-F]{64}$"), "Hex de 32 bytes: chave privada (ETH/TRON/BTC) ou seed hex Electrum antigo"),
    (re.compile(r"^[0-9a-fA-F]{32}$"), "Hex de 16 bytes: provável seed hex do Electrum antigo (v1)"),
    (re.compile(r"^ur:crypto-sskr/", re.I), "Share SSKR em formato UR (Blockchain Commons)"),
    (re.compile(r"^s[A-Za-z0-9]{43,59}$"), "Possível chave Stellar (S...)"),
]

# ---------------------------------------------------------------- dicas por contagem

BIP39_HINTS = {
    12: "Mais comum: MetaMask, Trust, Exodus, TronLink, Ledger/Trezor (opção 12).",
    15: "15 palavras: típico de Cardano (Yoroi/Daedalus Shelley) e algumas carteiras antigas.",
    18: "18 palavras: opção de Ledger/Trezor/Coldcard.",
    21: "21 palavras: pouco comum.",
    24: "24 palavras: padrão Ledger, Coldcard, Trezor Model T, Cardano Daedalus, Keplr.",
}

ELECTRUM_V2_TYPES = [
    (bu.ElectrumV2MnemonicTypes.STANDARD, "Electrum novo - standard (P2PKH, prefixo 01)", "electrum_standard"),
    (bu.ElectrumV2MnemonicTypes.SEGWIT, "Electrum novo - segwit (P2WPKH, prefixo 100)", "electrum_segwit"),
    (bu.ElectrumV2MnemonicTypes.STANDARD_2FA, "Electrum novo - 2FA TrustedCoin (prefixo 101)", None),
    (bu.ElectrumV2MnemonicTypes.SEGWIT_2FA, "Electrum novo - 2FA segwit (prefixo 102)", None),
]

# "perfil" = como a Fenix trata cada tipo:
#   bip39 / electrum_standard / electrum_segwit / electrum_v1 -> busca de ativos (derivação)
#   monero -> página Monero;  None -> só recuperação na carteira de origem


def detect_derivation_scheme(seed_phrase: str):
    """Esquema de derivação que a busca deve usar, ou None.
    Ordem: BIP39 (qualquer idioma) -> Electrum novo -> Electrum antigo."""
    words = normalize(seed_phrase)
    phrase = " ".join(words)
    n = len(words)
    if n in (12, 15, 18, 21, 24):
        for lang in bu.Bip39Languages:
            if _ok(bu.Bip39MnemonicValidator(lang), phrase):
                return "bip39"
    for etype, _label, perfil in ELECTRUM_V2_TYPES:
        if perfil and _ok(bu.ElectrumV2MnemonicValidator(etype), phrase):
            return perfil
    if n in (12, 24) and _ok(bu.ElectrumV1MnemonicValidator(), phrase):
        return "electrum_v1"
    if n >= 20 and slip39_info(words)["ok"]:
        return "slip39"
    return None


def _cand(tipo, confianca, checksum, detalhe, proximo="", perfil=None):
    return {"tipo": tipo, "confianca": confianca, "checksum_ok": checksum,
            "detalhe": detalhe, "proximo_passo": proximo, "perfil": perfil}


# ---------------------------------------------------------------- função principal

def identify_seed(text: str) -> dict:
    raw = (text or "").strip()
    res = {"entrada_palavras": 0, "candidatos": [], "listas": {},
           "palavras_desconhecidas": [], "avisos": []}

    # 1) não é frase de palavras?
    for rx, label in NON_MNEMONIC:
        if rx.match(raw):
            res["candidatos"].append(_cand(label, "alta", None,
                                           "Formato reconhecido pelo padrão do texto."))
            return res

    words = normalize(raw)
    n = len(words)
    res["entrada_palavras"] = n
    if n == 0:
        res["avisos"].append("Entrada vazia.")
        return res
    phrase = " ".join(words)
    # impressão digital para relatório (a frase em si não deve ser gravada)
    res["sha256"] = hashlib.sha256(phrase.encode("utf-8")).hexdigest()
    plain = [_strip_accents(w) for w in words]

    # 2) cobertura em cada wordlist
    cover = {name: sum(w in wl for w in plain) for name, wl in WORDLISTS.items()}
    res["listas"] = {k: f"{v}/{n}" for k, v in sorted(cover.items(), key=lambda x: -x[1]) if v}
    full = [k for k, v in cover.items() if v == n]

    # 3) testes com checksum (ordem: mais específico primeiro)
    C = res["candidatos"]

    if n >= 20 and slip39_split(plain):
        info = slip39_info(plain)
        g_thr, g_cnt = info["grupos"] or (1, 1)
        if info["ok"]:
            C.append(_cand(f"SLIP39 (Shamir - Trezor), {info['shares']} share(s)", "alta", True,
                           f"Checksum RS1024 válido e shares suficientes (mínimo {info['threshold']}"
                           + (f", {g_thr} de {g_cnt} grupos" if g_cnt > 1 else "") + ").",
                           "A Fenix já configura a busca com a seed recuperada das shares "
                           "(mesmos caminhos da BIP39). Se a Trezor tinha passphrase, informe-a.",
                           perfil="slip39"))
        else:
            C.append(_cand(f"SLIP39 (Shamir - Trezor), {info['shares']} share(s)", "alta", True,
                           f"Share(s) válida(s), mas são necessárias {info['threshold']} shares"
                           + (f" em {g_thr} de {g_cnt} grupos" if g_cnt > 1 else "")
                           + " para recuperar a seed.",
                           "Cole as outras shares no mesmo campo, uma por linha."))

    if check_bytewords(plain):
        C.append(_cand("SSKR / Bytewords (Blockchain Commons)", "alta", True,
                       "Bytewords com CRC32 válido.",
                       "Juntar shares SSKR para reconstruir a seed."))

    if n == 16 and check_polyseed(phrase):
        C.append(_cand("Monero Polyseed (Feather/Cake)", "alta", True,
                       "16 palavras com checksum Polyseed válido; carrega data de criação.",
                       "Abrir na página Monero da Fenix (aceita 16 palavras).", perfil="monero"))

    if n in (12, 13, 24, 25) and _ok(bu.MoneroMnemonicValidator(), phrase):
        tipo = "Monero 25 palavras (padrão)" if n == 25 else \
               "Monero 13 palavras (MyMonero legado)" if n == 13 else f"Monero {n} palavras (sem palavra-checksum)"
        conf = "alta" if n in (13, 25) else "média"
        C.append(_cand(tipo, conf, n in (13, 25),
                       "Todas as palavras na lista Monero" + (" e palavra de checksum (CRC32) válida." if n in (13, 25) else "."),
                       "Abrir na página Monero da Fenix. Não usa caminho BIP44.",
                       perfil="monero" if n in (13, 25) else None))

    if n == 25 and _ok(bu.AlgorandMnemonicValidator(), phrase):
        C.append(_cand("Algorand (25 palavras)", "alta", True,
                       "Lista BIP39 inglês + 25ª palavra = checksum (SHA-512/256).",
                       "Chave única: não há caminho de derivação."))

    if n in (12, 24) and _ok(bu.ElectrumV1MnemonicValidator(), phrase):
        C.append(_cand("Electrum antigo (v1, antes de 2.0)", "alta", True,
                       "Todas as palavras na lista de 1626 do Electrum antigo; decodifica para seed hex.",
                       "A Fenix já configura a busca: Bitcoin, endereços 1... (esquema Electrum antigo).",
                       perfil="electrum_v1"))

    for etype, label, perfil in ELECTRUM_V2_TYPES:
        if _ok(bu.ElectrumV2MnemonicValidator(etype), phrase):
            if perfil:
                passo = ("A Fenix já configura a busca: Bitcoin, caminho Electrum "
                         + ("m/0/i (endereços 1...)." if perfil == "electrum_standard"
                            else "m/0'/0/i (endereços bc1q...)."))
            else:
                passo = "Carteira multiassinatura 2FA: recuperar no próprio Electrum."
            C.append(_cand(label, "alta", True,
                           "HMAC-SHA512('Seed version', frase) começa com o prefixo de versão. "
                           "Não é BIP39, mesmo usando as mesmas palavras.", passo, perfil=perfil))
            break

    bip39_langs = []
    for lang in bu.Bip39Languages:
        if n in (12, 15, 18, 21, 24) and _ok(bu.Bip39MnemonicValidator(lang), phrase):
            bip39_langs.append(lang.name.lower())
    if bip39_langs:
        C.append(_cand(f"BIP39 ({', '.join(bip39_langs)})", "alta", True,
                       f"{n} palavras, checksum BIP39 válido. {BIP39_HINTS.get(n, '')}",
                       "A Fenix já configura a busca nos caminhos padrão (BTC BIP44/49/84/86, "
                       "ETH/BSC/Polygon m/44'/60', TRON m/44'/195', Solana m/44'/501').",
                       perfil="bip39"))
        if n == 24 and check_aezeed(plain):
            C.append(_cand("Aezeed (LND / Lightning)", "média", True,
                           "Versão 0 e CRC32C válidos. É cifrada (senha padrão 'aezeed').",
                           "Restaurar em nó LND/Umbrel/RaspiBlitz, não em carteira BIP39."))
        if n == 24 and check_ton(plain):
            C.append(_cand("TON (24 palavras)", "baixa", True,
                           "Também passa no teste TON (1 em 256 por acaso).",
                           "Testar em carteira TON (Tonkeeper)."))
    elif n == 24 and check_aezeed(plain):
        C.append(_cand("Aezeed (LND / Lightning)", "alta", True,
                       "24 palavras BIP39, checksum BIP39 inválido, mas versão 0 e CRC32C válidos.",
                       "Restaurar em nó LND/Umbrel/RaspiBlitz. Senha padrão 'aezeed' se não houver outra."))
    elif n == 24 and check_ton(plain):
        C.append(_cand("TON (24 palavras)", "alta", True,
                       "Lista BIP39 inglês sem checksum BIP39, mas passa no teste TON.",
                       "Restaurar em Tonkeeper/Tonhub. Não usa caminho BIP44."))

    if n == 27 and full and any(k.startswith("BIP39") for k in full):
        C.append(_cand("Cardano Daedalus - certificado papel (27 palavras)", "média", None,
                       "27 palavras BIP39 é o formato do 'paper wallet' do Daedalus (Byron).", ""))

    # 4) palavras fora de qualquer lista -> sugestão de correção, priorizando
    #    a lista que mais cobre a frase (evita sugerir palavra de outro idioma)
    allw = set().union(*WORDLISTS.values()) if WORDLISTS else set()
    best = max(cover, key=cover.get) if cover else None
    best_words = sorted(WORDLISTS.get(best, [])) if best else []
    for i, w in enumerate(plain, 1):
        if w not in allw:
            sug = get_close_matches(w, best_words, n=3, cutoff=0.7) or \
                  get_close_matches(w, list(allw), n=3, cutoff=0.75)
            res["palavras_desconhecidas"].append({"pos": i, "palavra": w, "sugestoes": sug})

    # 5) nada com checksum? dizer o que as listas indicam
    if not C:
        if full:
            C.append(_cand("Palavras de: " + ", ".join(full), "baixa", False,
                           "Todas as palavras pertencem a esta(s) lista(s), mas nenhum checksum bateu.",
                           "Verificar ordem das palavras, palavra trocada ou faltando."))
        else:
            C.append(_cand("Não identificado", "nenhuma", False,
                           "Nem todas as palavras pertencem a uma lista conhecida.",
                           "Conferir digitação (ver sugestões)."))
        if n not in (12, 13, 15, 16, 18, 20, 21, 24, 25, 33):
            res["avisos"].append(f"{n} palavras não é um tamanho padrão de seed.")

    # Electrum novo e BIP39 ao mesmo tempo é raro (Electrum >= 4 evita); avisar
    tipos = " ".join(c["tipo"] for c in C)
    if "Electrum novo" in tipos and "BIP39" in tipos:
        res["avisos"].append("Válida como Electrum novo E como BIP39: testar as duas derivações.")
    if len(C) > 1:
        res["avisos"].append("Mais de um formato possível: o checksum reduz, mas não elimina, coincidências.")
    return res


if __name__ == "__main__":
    import sys
    print(json.dumps(identify_seed(" ".join(sys.argv[1:]) or sys.stdin.read()),
                     ensure_ascii=False, indent=2))
