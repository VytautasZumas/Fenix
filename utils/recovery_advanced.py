"""
Recuperação avançada de seeds BIP39 para investigações forenses.

Cobre as táticas de ocultação mais comuns encontradas em diligências:
- Palavra(s) faltante(s) ou ilegível(is) num backup (1 ou 2 posições).
- Palavras trocadas por erro de digitação/OCR (correção fuzzy contra a wordlist).
- Ordem embaralhada das palavras (permutação limitada).
- Passphrase BIP39 (25ª palavra / "carteira oculta" com negação plausível) por dicionário.

Todas as funções operam 100% offline. As que aceitam `target_address` usam o endereço
(mesmo parcial) para podar candidatas — essencial quando o espaço de busca é grande.

Reutiliza a validação de checksum do `bip_utils` e o casamento de endereço de `utils.recovery`.
"""

import hashlib
import itertools
import time

from difflib import get_close_matches

from bip_utils import (
    Bip39MnemonicValidator, Bip39SeedGenerator,
    Bip44, Bip44Coins, Bip44Changes,
    Bip49, Bip49Coins,
    Bip84, Bip84Coins,
)

# Tetos de segurança para não travar a máquina.
MAX_MISSING_WORDS = 2          # 2048^2 ≈ 4,2M validações — viável; 3+ é proibitivo sem filtro.
MAX_PERMUTATION_WORDS = 8      # 8! = 40320 permutações.

# Quantas candidatas no máximo são devolvidas à tela (as demais só são contadas).
DEFAULT_MAX_RESULTS = 1000
VALID_LENGTHS = (12, 15, 18, 21, 24)



class _Pacer:
    """Decide quando consultar o cancelamento e emitir progresso. Por TEMPO, não por
    contagem: com filtro de endereço cada iteração pode derivar centenas de endereços
    (ex.: 1 faltante + a última gerada = 128 derivações), e a contagem fixa (a cada
    2000/20000) deixava o botão Cancelar e a barra de progresso mudos por minutos."""

    def __init__(self, cancel_every=0.3, progress_every=0.7):
        self._t = time.monotonic
        self._next_c = self._next_p = self._t()
        self._ce, self._pe = cancel_every, progress_every

    def cancel_due(self):
        now = self._t()
        if now >= self._next_c:
            self._next_c = now + self._ce
            return True
        return False

    def progress_due(self):
        now = self._t()
        if now >= self._next_p:
            self._next_p = now + self._pe
            return True
        return False

# ---------------------------------------------------------------------------
# Checksum BIP39 rápido (índices + SHA-256), sem montar/validar strings.
# ---------------------------------------------------------------------------

class Checksum:
    """Valida o checksum BIP39 direto dos índices das palavras — bem mais rápido
    que o Bip39MnemonicValidator, que reconstrói e decodifica a frase a cada teste."""

    def __init__(self, wordlist):
        self.wordlist = list(wordlist)
        self.index = {w: i for i, w in enumerate(self.wordlist)}

    def valid_indices(self, idx):
        n = len(idx)
        if n not in VALID_LENGTHS:
            return False
        cs = n // 3
        val = 0
        for i in idx:
            val = (val << 11) | i
        entropy = (val >> cs).to_bytes((n * 11 - cs) // 8, "big")
        return (hashlib.sha256(entropy).digest()[0] >> (8 - cs)) == (val & ((1 << cs) - 1))

    def last_word_indices(self, prefix_idx):
        """Dadas as N-1 primeiras palavras (índices), devolve os índices da última que
        fecham o checksum: só 2^(11-cs) valores (128 p/ 12 palavras, 8 p/ 24),
        em vez de testar as 2048."""
        n = len(prefix_idx) + 1
        cs = n // 3
        free = 11 - cs
        val = 0
        for i in prefix_idx:
            val = (val << 11) | i
        ent_bytes = (n * 11 - cs) // 8
        out = []
        for tail in range(1 << free):
            ent = (val << free) | tail
            chk = hashlib.sha256(ent.to_bytes(ent_bytes, "big")).digest()[0] >> (8 - cs)
            out.append((tail << cs) | chk)
        return out


# ---------------------------------------------------------------------------
# Idiomas BIP39 e esquema Electrum
# ---------------------------------------------------------------------------
# A matemática do checksum BIP39 independe do idioma — só muda o mapa palavra↔índice.
# Então basta carregar a wordlist do idioma certo e reusar a classe Checksum.
# O app passa a wordlist em inglês; aqui detectamos o idioma pelas palavras conhecidas
# e trocamos a wordlist quando for o caso (português, espanhol, francês, etc.).

_LANG_CACHE = {}        # nome do idioma -> lista ordenada de 2048 palavras
_LANG_LABELS = {
    "ENGLISH": "inglês", "PORTUGUESE": "português", "SPANISH": "espanhol",
    "FRENCH": "francês", "ITALIAN": "italiano", "CZECH": "tcheco",
    "CHINESE_SIMPLIFIED": "chinês (simpl.)", "CHINESE_TRADITIONAL": "chinês (trad.)",
    "KOREAN": "coreano",
}


def _load_language_wordlists():
    """Carrega (uma vez) as wordlists BIP39 de todos os idiomas do bip_utils."""
    if _LANG_CACHE:
        return _LANG_CACHE
    try:
        import bip_utils as bu
        from bip_utils.bip.bip39.bip39_mnemonic_utils import Bip39WordsListGetter
        getter = Bip39WordsListGetter()
        for lang in bu.Bip39Languages:
            wl = getter.GetByLanguage(lang)
            _LANG_CACHE[lang.name] = [wl.GetWordAtIdx(i) for i in range(2048)]
    except Exception as e:
        print(f"[recuperação] não consegui carregar idiomas BIP39: {e}")
    return _LANG_CACHE


def detect_language(words, default_wordlist):
    """
    Deduz o idioma BIP39 pelas palavras conhecidas (ignora vazias/'?'). Retorna
    (wordlist, rótulo). Em empate ou nada reconhecido, fica com o inglês (default).
    """
    known = [(w or "").strip().lower() for w in words if (w or "").strip() not in ("", "?")]
    langs = _load_language_wordlists()
    if not known or not langs:
        return default_wordlist, "inglês"
    best_name, best_wl, best_cov = None, None, -1
    for name, wl in langs.items():
        s = set(wl)
        cov = sum(1 for w in known if w in s)
        # inglês vence empates (vem primeiro na prática por ser o mais comum)
        if cov > best_cov or (cov == best_cov and name == "ENGLISH"):
            best_name, best_wl, best_cov = name, wl, cov
    # se o inglês cobre tudo, mantém o inglês (evita falso-positivo com listas que se cruzam)
    en = langs.get("ENGLISH")
    if en and sum(1 for w in known if w in set(en)) == len(known):
        return en, "inglês"
    return best_wl, _LANG_LABELS.get(best_name, best_name.lower() if best_name else "inglês")


# Esquemas Electrum (validação por prefixo de versão, não por checksum BIP39).
def _electrum_validators():
    """Devolve lista de (perfil, validador) para os tipos Electrum suportados na recuperação."""
    import bip_utils as bu
    out = []
    try:
        out.append(("electrum_standard", bu.ElectrumV2MnemonicValidator(bu.ElectrumV2MnemonicTypes.STANDARD)))
        out.append(("electrum_segwit", bu.ElectrumV2MnemonicValidator(bu.ElectrumV2MnemonicTypes.SEGWIT)))
    except Exception:
        pass
    try:
        out.append(("electrum_v1", bu.ElectrumV1MnemonicValidator()))
    except Exception:
        pass
    return out


def is_electrum_phrase(phrase):
    """True + perfil se a frase for uma seed Electrum válida (qualquer tipo suportado)."""
    for perfil, v in _electrum_validators():
        try:
            if v.IsValid(phrase):
                return True, perfil
        except Exception:
            continue
    return False, None


# ---------------------------------------------------------------------------
# Filtro por endereço-alvo
# ---------------------------------------------------------------------------
# Antes o filtro só olhava conta 0, cadeia externa, índices 0-19, em 5 caminhos
# fixos — descartava a seed certa quando a carteira era Taproot, Ledger Live,
# troco, conta >0, Solana, etc. Agora varre os caminhos das carteiras comuns.
# {i} é o índice de endereço variável.

_EVM_PATHS = [
    ("m/44'/60'/0'/0/{i}", 20),    # MetaMask, Trust, Exodus, Trezor, Phantom
    ("m/44'/60'/{i}'/0/0", 10),    # Ledger Live
    ("m/44'/60'/0'/{i}", 10),      # Ledger legado / MyEtherWallet
    ("m/44'/60'/1'/0/{i}", 5),     # conta 1 (Phantom e outras)
    ("m/44'/60'/0'/1/{i}", 5),     # cadeia de troco
]
_TRX_PATHS = [
    ("m/44'/195'/0'/0/{i}", 20),   # TronLink, Trust
    ("m/44'/195'/{i}'/0/0", 10),   # TronLink (contas)
    ("m/44'/195'/0'/0'/{i}'", 5),  # Exodus
]
_SOL_PATHS = [
    ("m/44'/501'/{i}'/0'", 10),    # Phantom, Solflare, Trust
    ("m/44'/501'/{i}'", 10),       # Solflare antigo, Trust
    ("m/44'/501'/{i}'/0'/0'", 5),  # Ledger Live
]
_BTC_PURPOSE = {"P2PKH": 44, "P2SH": 49, "BECH32": 84, "TAPROOT": 86}

# Rótulos aceitos no seletor. Os antigos continuam válidos por compatibilidade.
_LEGACY_BTC = {"BTC_LEGACY": ["P2PKH"], "BTC_SEGWIT": ["P2SH"],
               "BTC_NATIVE": ["BECH32"], "BTC_TAPROOT": ["TAPROOT"]}
NETWORK_LABELS = {
    "AUTO": "automático", "EVM": "EVM (ETH/BSC/Polygon)", "TRX": "TRON", "SOL": "Solana",
    "BTC_LEGACY": "Bitcoin Legacy", "BTC_SEGWIT": "Bitcoin SegWit",
    "BTC_NATIVE": "Bitcoin Native", "BTC_TAPROOT": "Bitcoin Taproot",
}


def _btc_paths(purpose):
    return [(f"m/{purpose}'/0'/0'/0/{{i}}", 20),   # recebimento
            (f"m/{purpose}'/0'/0'/1/{{i}}", 10),   # troco
            (f"m/{purpose}'/0'/1'/0/{{i}}", 5)]    # conta 1


def _parse_target(text):
    """
    Interpreta o endereço-alvo. Aceita o endereço inteiro, só o começo ("0x7a3f"),
    ou começo e fim ("0x7a…3f9c" / "0x7a...3f9c"). Retorna (prefixo, sufixo, trecho).
    Quando há começo e fim, trecho é None; senão o texto vale como "contém".
    """
    t = (text or "").strip().replace(" ", "")
    for sep in ("…", "...", ".."):
        if sep in t:
            head, _, tail = t.partition(sep)
            return head.lower(), tail.strip(".…").lower(), None
    return None, None, t.lower()


def _detect_network(text):
    """Deduz a rede (e tipos BTC) pelo começo do endereço. (rede, [tipos]) ou (None, None)."""
    t = (text or "").strip()
    low = t.lower()
    if low.startswith("0x"):
        return "EVM", None
    if low.startswith("bc1p"):
        return "BTC", ["TAPROOT"]
    if low.startswith("bc1q") or low.startswith("bc1"):
        return "BTC", ["BECH32", "TAPROOT"] if low == "bc1" else ["BECH32"]
    if t.startswith("T"):
        return "TRX", None
    if t.startswith("1"):
        return "BTC", ["P2PKH"]
    if t.startswith("3"):
        return "BTC", ["P2SH"]
    return "SOL", None  # base58 sem prefixo conhecido: provavelmente Solana


class AddressMatcher:
    """Deriva os endereços das carteiras comuns e confere contra o endereço-alvo."""

    def __init__(self, target, network="AUTO", bulk=False):
        # bulk=True: varre só o 1º endereço de cada caminho (i=0). O endereço-alvo que a
        # perícia tem (print/extrato) é quase sempre o primeiro de recebimento, então em
        # buscas grandes isso corta as derivações por candidata de ~50 para ~5 sem perder
        # o acerto na prática. bulk=False faz a varredura completa (índices 0-19).
        self.bulk = bulk
        self.prefix, self.suffix, self.fragment = _parse_target(target)
        if not (self.prefix or self.suffix or self.fragment):
            raise ValueError("Endereço-alvo vazio.")
        net = (network or "AUTO").upper()
        btc_types = None
        if net in _LEGACY_BTC:
            btc_types, net = _LEGACY_BTC[net], "BTC"
        if net == "AUTO":
            start = self.prefix if self.prefix is not None else self.fragment
            net, btc_types = _detect_network(start)
            if self.prefix is not None and not self.prefix:
                net = None
            if net is None:
                raise ValueError("Não deu para deduzir a rede pelo endereço. Informe o começo "
                                 "do endereço ou escolha a rede no seletor.")
        if net == "BTC" and not btc_types:
            btc_types = ["P2PKH", "P2SH", "BECH32", "TAPROOT"]
        if net not in ("EVM", "TRX", "SOL", "BTC"):
            raise ValueError(f"Rede desconhecida para o filtro: {network}")
        self.network, self.btc_types = net, btc_types
        self.label = (NETWORK_LABELS.get(network, net) if net != "BTC"
                      else "Bitcoin (" + ", ".join(btc_types) + ")")
        self._build()

    def _build(self):
        from bip_utils import (Bip32Secp256k1, Bip32Slip10Ed25519, EthAddrEncoder,
                               TrxAddrEncoder, SolAddrEncoder, P2PKHAddrEncoder,
                               P2SHAddrEncoder, P2WPKHAddrEncoder, P2TRAddrEncoder)
        self._secp, self._ed = Bip32Secp256k1, Bip32Slip10Ed25519
        if self.network == "EVM":
            self.plan = [(_EVM_PATHS, lambda pk: EthAddrEncoder.EncodeKey(pk))]
        elif self.network == "TRX":
            self.plan = [(_TRX_PATHS, lambda pk: TrxAddrEncoder.EncodeKey(pk))]
        elif self.network == "SOL":
            self.plan = [(_SOL_PATHS, lambda pk: SolAddrEncoder.EncodeKey(pk))]
        else:
            enc = {"P2PKH": lambda pk: P2PKHAddrEncoder.EncodeKey(pk, net_ver=b"\x00"),
                   "P2SH": lambda pk: P2SHAddrEncoder.EncodeKey(pk, net_ver=b"\x05"),
                   "BECH32": lambda pk: P2WPKHAddrEncoder.EncodeKey(pk, hrp="bc"),
                   "TAPROOT": lambda pk: P2TRAddrEncoder.EncodeKey(pk, hrp="bc")}
            self.plan = [(_btc_paths(_BTC_PURPOSE[t]), enc[t]) for t in self.btc_types]

    def _hit(self, address):
        a = address.lower()
        if self.fragment is not None:
            return self.fragment in a
        return a.startswith(self.prefix or "") and a.endswith(self.suffix or "")

    def match(self, phrase, passphrase=""):
        """Retorna {address, path} do primeiro endereço que casa, ou None."""
        seed = Bip39SeedGenerator(phrase).Generate(passphrase)
        root = (self._ed if self.network == "SOL" else self._secp).FromSeed(seed)
        cache = {}

        def node(path):
            parent, _, last = path.rpartition("/")
            base = root if parent == "m" else cache.get(parent)
            if base is None:
                base = root.DerivePath(parent)
                cache[parent] = base
            return base.DerivePath(last)

        for paths, encode in self.plan:
            for template, count in paths:
                for i in range(1 if self.bulk else count):
                    try:
                        n = node(template.format(i=i))
                        addr = encode(n.PublicKey().KeyObject())
                    except Exception:
                        continue
                    if self._hit(addr):
                        return {"address": addr, "path": template.format(i=i)}
        return None


def _make_matcher(target_address, target_network, bulk=False):
    if target_address and str(target_address).strip():
        return AddressMatcher(target_address, target_network or "AUTO", bulk=bulk)
    return None


def address_matches(phrase, network_type, fragment, passphrase=""):
    """Compatibilidade: True se a frase gera algum endereço que casa com o alvo."""
    try:
        m = AddressMatcher(fragment, network_type or "AUTO")
    except Exception:
        return True   # sem alvo utilizável: não filtra
    try:
        return m.match(phrase, passphrase) is not None
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 1) Correção fuzzy de palavras (erro de digitação / OCR)
# ---------------------------------------------------------------------------

# Confusões típicas de OCR/manuscrito: cada chave pode ter sido lida como qualquer
# valor da lista, e vice-versa. Usadas para gerar vizinhas plausíveis.
_OCR_CONFUSIONS = [
    ("rn", "m"), ("m", "rn"), ("cl", "d"), ("vv", "w"), ("nn", "m"),
    ("l", "i"), ("i", "l"), ("l", "1"), ("1", "l"), ("i", "1"),
    ("o", "0"), ("0", "o"), ("o", "a"), ("a", "o"), ("c", "e"), ("e", "c"),
    ("u", "v"), ("v", "u"), ("n", "m"), ("m", "n"), ("b", "h"), ("h", "b"),
    ("g", "q"), ("q", "g"), ("f", "t"), ("t", "f"),
]
_ALPHABET = "abcdefghijklmnopqrstuvwxyz"


def _edit1(word):
    """Gera todas as variações a distância de edição 1 (troca, inserção, remoção, troca-vizinha)."""
    out = set()
    for i in range(len(word) + 1):
        for ch in _ALPHABET:
            out.add(word[:i] + ch + word[i:])          # inserção
    for i in range(len(word)):
        out.add(word[:i] + word[i + 1:])               # remoção
        for ch in _ALPHABET:
            out.add(word[:i] + ch + word[i + 1:])      # substituição
        if i + 1 < len(word):
            out.add(word[:i] + word[i + 1] + word[i] + word[i + 2:])  # transposição
    return out


def _ocr_variants(word):
    """Aplica cada confusão de OCR uma vez (em cada ocorrência) à palavra."""
    out = set()
    for a, b in _OCR_CONFUSIONS:
        start = 0
        while True:
            j = word.find(a, start)
            if j < 0:
                break
            out.add(word[:j] + b + word[j + len(a):])
            start = j + 1
    return out


def word_neighbors(word, wl_set, wordlist, limit=8):
    """
    Palavras da wordlist plausivelmente confundidas com `word`: variações de OCR e de
    edição 1 que existem na lista, mais os vizinhos difusos do difflib. Mantém a ordem
    por proximidade e remove duplicatas. Não inclui a própria palavra.
    """
    word = (word or "").strip().lower()
    ranked = []
    seen = set()

    def add(cands):
        for c in cands:
            if c in wl_set and c != word and c not in seen:
                seen.add(c)
                ranked.append(c)

    add(_ocr_variants(word))          # confusões de OCR primeiro (mais prováveis)
    add(v for v in _edit1(word) if len(v) >= 3)
    add(get_close_matches(word, wordlist, n=limit, cutoff=0.5))
    return ranked[:limit]


def suggest_word_corrections(words, wordlist, max_suggestions=5, cutoff=0.6):
    """
    Para cada palavra, sugere correções. Se a palavra NÃO está na wordlist, sugere as
    mais próximas. Se ESTÁ na wordlist mas pode ser leitura errada de outra válida
    (ex.: 'act' por 'art'), também lista as vizinhas plausíveis — útil quando o checksum
    não fecha mesmo com todas as palavras válidas.

    Retorna lista de dicts: {index, original, in_wordlist, suggestions:[...]}.
    """
    wl_set = set(wordlist)
    out = []
    for i, w in enumerate(words):
        w = (w or "").strip().lower()
        in_wl = w in wl_set
        entry = {"index": i, "original": w, "in_wordlist": in_wl, "suggestions": []}
        if w:
            entry["suggestions"] = word_neighbors(w, wl_set, wordlist, limit=max_suggestions)
        out.append(entry)
    return out


def recover_typos(words, wordlist, target_address=None, target_network=None,
                  max_suggestions=5, max_candidates=DEFAULT_MAX_RESULTS):
    """
    Corrige palavras fora da wordlist testando as vizinhas mais próximas e mantendo
    apenas as combinações que fecham o checksum BIP39 (e o filtro de endereço, se dado).

    Retorna {candidates, total_found, truncated}:
      candidates: até max_candidates de {phrase, changed:[{index, from, to}, ...], matched_address?}
      total_found: quantas candidatas no total passaram (pode ser > len(candidates))
    """
    ck = Checksum(wordlist)
    wl_set = set(wordlist)
    words = [(w or "").strip().lower() for w in words]
    matcher = _make_matcher(target_address, target_network, bulk=True)

    # Para cada posição, os índices candidatos: a própria palavra (se válida) ou as vizinhas.
    per_pos = []
    changed_positions = []
    sem_sugestao = []
    for i, w in enumerate(words):
        if w in ck.index:
            per_pos.append([ck.index[w]])      # válida: fixa por ora (pode ser reaberta abaixo)
        else:
            sugg = word_neighbors(w, wl_set, wordlist, limit=max_suggestions) if w else []
            if not sugg:
                sem_sugestao.append(f"#{i+1} '{w or '(vazia)'}'")
            per_pos.append([ck.index[s] for s in sugg])
            changed_positions.append(i)

    if sem_sugestao:
        raise ValueError("Sem palavra parecida na wordlist para: " + ", ".join(sem_sugestao) +
                         ". Nessas posições, use o modo 'Palavra faltante' (deixe em branco).")

    def _emit(idx, candidates, seen):
        """Valida checksum+filtro e adiciona a candidata. Retorna 1 se contou, senão 0."""
        if not ck.valid_indices(idx):
            return 0
        key = tuple(idx)
        if key in seen:
            return 0
        seen.add(key)
        phrase = " ".join(wordlist[k] for k in idx)
        matched = None
        if matcher is not None:
            hit = matcher.match(phrase)
            if hit is None:
                return 0
            matched = hit["address"]
        changed = [{"index": k, "from": words[k], "to": wordlist[idx[k]]}
                   for k in range(len(idx)) if words[k] != wordlist[idx[k]]]
        if not changed:
            return 0
        if len(candidates) < max_candidates:
            item = {"phrase": phrase, "changed": changed}
            if matched:
                item["matched_address"] = matched
            candidates.append(item)
        return 1

    candidates, total_found, seen = [], 0, set()

    # Caso 1: há palavras FORA da wordlist. Só essas posições variam (produto pequeno:
    # vizinhas^nº-de-palavras-erradas).
    if changed_positions:
        for combo in itertools.product(*per_pos):
            total_found += _emit(list(combo), candidates, seen)
        return {"candidates": candidates, "total_found": total_found,
                "truncated": total_found > len(candidates)}

    # Caso 2: todas as palavras estão na wordlist mas o checksum não fecha. Assume que
    # 1 (ou 2) foram lidas como OUTRA palavra válida (ex.: 'act' por 'art') e testa trocar
    # cada posição (e cada par) pelas suas vizinhas plausíveis — busca limitada, sem explosão.
    base = [ck.index[w] for w in words]
    if ck.valid_indices(base):
        raise ValueError("A seed já é válida (o checksum fecha). Nada a corrigir.")
    neigh = {i: [ck.index[v] for v in word_neighbors(words[i], wl_set, wordlist, limit=max_suggestions)]
             for i in range(len(words))}
    if not any(neigh.values()):
        raise ValueError("Checksum não fecha e nenhuma palavra tem vizinha plausível. "
                         "Tente 'Ordem trocada' ou deixe em branco a palavra duvidosa.")

    for i, alts in neigh.items():          # 1 palavra trocada
        for a in alts:
            idx = list(base); idx[i] = a
            total_found += _emit(idx, candidates, seen)
    for i, j in itertools.combinations(range(len(words)), 2):   # 2 palavras trocadas
        for a in neigh[i]:
            for b in neigh[j]:
                idx = list(base); idx[i] = a; idx[j] = b
                total_found += _emit(idx, candidates, seen)
    return {"candidates": candidates, "total_found": total_found,
            "truncated": total_found > len(candidates)}


# ---------------------------------------------------------------------------
# Motor paralelo (multi-núcleo) para o caso pesado: 2 palavras faltantes fora
# da última posição (2048² combinações). Nos demais casos a busca de 1 núcleo já
# é rápida, então o paralelismo só entra aqui.
#
# Portabilidade (Windows/macOS/Linux + PyInstaller): usamos o contexto 'spawn'
# em todos os SOs — igual ao Windows — para evitar os riscos do 'fork' a partir
# de uma thread do Flask. O worker e seus argumentos são picláveis (só ints e
# strings). O ponto de entrada (app.py) chama multiprocessing.freeze_support()
# antes dos imports pesados, então no .exe os processos-filho encerram ali e não
# reabrem a janela do app. Qualquer falha ao criar o pool cai no modo 1 núcleo.
# ---------------------------------------------------------------------------

# Estado por processo-trabalhador, montado uma vez pelo initializer.
_WK = {}


def _two_missing_init(base_idx, missing, gen_positions, target, network, max_results,
                      wordlist=None, fill_last=False):
    # A wordlist vem do processo principal (pode ser português, espanhol etc.). Sem ela,
    # cai no inglês — antes era sempre o inglês, o que quebrava seeds em outros idiomas.
    if wordlist is None:
        from utils.bip39_wordlist import WORD_LIST as wordlist
    wordlist = list(wordlist)
    ck = Checksum(wordlist)
    matcher = None
    if target:
        try:
            matcher = AddressMatcher(target, network or "AUTO", bulk=True)
        except Exception:
            matcher = None
    _WK.update(wordlist=wordlist, ck=ck, matcher=matcher, base_idx=base_idx,
               missing=missing, g0=gen_positions[0],
               g1=gen_positions[1] if len(gen_positions) > 1 else None,
               fill_last=fill_last, max_results=max_results)


def _two_missing_worker(task):
    """Processa a faixa [lo, hi) do índice da 1ª palavra faltante × todas as 2048 da 2ª.
    Com fill_last (1 faltante no meio + a ÚLTIMA): a faixa é da palavra do meio e a última
    é gerada pelo checksum (128 p/ 12 palavras) — cada uma derivada contra o alvo."""
    lo, hi = task
    wl = _WK["wordlist"]; ck = _WK["ck"]; matcher = _WK["matcher"]
    base = list(_WK["base_idx"]); g0 = _WK["g0"]; g1 = _WK["g1"]
    missing = _WK["missing"]; cap = _WK["max_results"]
    n = len(wl)
    candidates, total_found, checked = [], 0, 0
    valid = ck.valid_indices
    if _WK.get("fill_last"):
        last = len(base) - 1
        for a in range(lo, hi):
            base[g0] = a
            checked += 1
            for lw in ck.last_word_indices(base[:last]):
                base[last] = lw
                phrase = " ".join(wl[i] for i in base)
                matched = None
                if matcher is not None:
                    hit = matcher.match(phrase)
                    if hit is None:
                        continue
                    matched = hit["address"]
                total_found += 1
                if len(candidates) < cap:
                    item = {"phrase": phrase,
                            "filled": [{"index": p, "word": wl[base[p]]} for p in missing]}
                    if matched:
                        item["matched_address"] = matched
                    candidates.append(item)
        return {"candidates": candidates, "total_found": total_found, "checked": checked}
    for a in range(lo, hi):
        base[g0] = a
        for b in range(n):
            base[g1] = b
            checked += 1
            if not valid(base):
                continue
            matched = None
            phrase = " ".join(wl[i] for i in base)
            if matcher is not None:
                hit = matcher.match(phrase)
                if hit is None:
                    continue
                matched = hit["address"]
            total_found += 1
            if len(candidates) < cap:
                item = {"phrase": phrase,
                        "filled": [{"index": p, "word": wl[base[p]]} for p in missing]}
                if matched:
                    item["matched_address"] = matched
                candidates.append(item)
    return {"candidates": candidates, "total_found": total_found, "checked": checked}


def _resolve_workers(workers):
    import os
    if workers is None:
        env = os.environ.get("FENIX_RECOVER_WORKERS", "").strip()
        if env.isdigit():
            workers = int(env)
    if workers is None:
        workers = os.cpu_count() or 1
    return max(1, min(int(workers), 16))


def _parallel_two_missing(base_idx, missing, gen_positions, target, network,
                          max_candidates, workers, progress_callback, cancel_check,
                          wordlist=None, fill_last=False):
    """Divide o índice da 1ª palavra faltante entre os processos. Devolve o dict final
    ou levanta exceção (o chamador cai no modo 1 núcleo)."""
    import concurrent.futures as cf
    import multiprocessing as mp

    n = 2048
    total = n ** len(gen_positions)
    # ~6 blocos por worker: cancelamento responde em até ~1 bloco; carga equilibrada.
    # Com fill_last cada valor custa ~128 derivações: blocos menores (~16 por worker)
    # para o progresso andar e o cancelamento responder em poucos segundos.
    nblocks = workers * (16 if fill_last else 6)
    step = max(1, (n + nblocks - 1) // nblocks)
    tasks = [(lo, min(lo + step, n)) for lo in range(0, n, step)]

    ctx = mp.get_context("spawn")
    candidates, total_found, checked, cancelled = [], 0, 0, False
    ex = cf.ProcessPoolExecutor(max_workers=workers, mp_context=ctx,
                                initializer=_two_missing_init,
                                initargs=(base_idx, missing, gen_positions, target,
                                          network, max_candidates,
                                          list(wordlist) if wordlist is not None else None,
                                          fill_last))
    try:
        futures = {ex.submit(_two_missing_worker, t): t for t in tasks}
        for fut in cf.as_completed(futures):
            r = fut.result()
            checked += r["checked"]
            total_found += r["total_found"]
            for c in r["candidates"]:
                if len(candidates) < max_candidates:
                    candidates.append(c)
            if progress_callback:
                progress_callback({"checked": checked, "total": total, "found": total_found})
            if cancel_check and cancel_check():
                cancelled = True
                break
    finally:
        # cancel_futures só existe em 3.9+; no pior caso aguarda os em execução.
        try:
            ex.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            ex.shutdown(wait=False)

    return {"candidates": candidates, "total_found": total_found,
            "truncated": total_found > len(candidates), "checked": checked,
            "cancelled": cancelled}


# Acima deste total de combinações vale a pena pagar o custo de abrir o pool.
PARALLEL_THRESHOLD = 200000


# ---------------------------------------------------------------------------
# 2) Recuperação de N palavras faltantes (1 ou 2)
# ---------------------------------------------------------------------------

def recover_missing_words(words, wordlist, target_address=None, target_network=None,
                          max_candidates=DEFAULT_MAX_RESULTS, progress_callback=None,
                          cancel_check=None, workers=None):
    """
    Recupera 1 ou 2 palavras faltantes (posições marcadas com "" ou "?").

    Otimização: quando a ÚLTIMA palavra da seed é uma das que faltam, as que fecham o
    checksum são geradas direto (128 valores p/ 12 palavras, 8 p/ 24) em vez de testar
    as 2048. O resto é podado pelo checksum rápido e, se houver, pelo endereço-alvo.

    `progress_callback(info)` recebe andamento; `cancel_check()` True interrompe.
    Retorna {candidates, total_found, truncated, checked, cancelled}.
    """
    ck = Checksum(wordlist)
    words = [(w or "").strip().lower() for w in words]
    n = len(words)
    if n not in VALID_LENGTHS:
        raise ValueError(f"A seed precisa ter 12, 15, 18, 21 ou 24 posições (veio com {n}).")
    missing = [i for i, w in enumerate(words) if w in ("", "?")]
    if not missing:
        raise ValueError("Nenhuma posição faltante. Deixe 1 ou 2 campos vazios ou com '?'.")
    if len(missing) > MAX_MISSING_WORDS:
        raise ValueError(f"São {len(missing)} palavras faltantes; o limite é {MAX_MISSING_WORDS}.")
    for i, w in enumerate(words):
        if i not in missing and w not in ck.index:
            raise ValueError(f"Palavra fora da wordlist na posição {i+1}: '{w}'. Corrija antes.")

    matcher = _make_matcher(target_address, target_network, bulk=True)
    last_idx = n - 1
    gen_positions = [p for p in missing if p != last_idx]   # posições testadas por força bruta
    fill_last = last_idx in missing                          # a última é gerada direto?
    total = len(wordlist) ** len(gen_positions)
    candidates, total_found, checked, cancelled = [], 0, 0, False
    pacer = _Pacer()

    def finish():
        return {"candidates": candidates, "total_found": total_found,
                "truncated": total_found > len(candidates), "checked": checked,
                "cancelled": cancelled}

    def consider(idx_tuple):
        """idx_tuple: índices completos da seed. Passou no checksum; aplica filtro e guarda."""
        nonlocal total_found
        phrase = " ".join(wordlist[i] for i in idx_tuple)
        matched = None
        if matcher is not None:
            hit = matcher.match(phrase)
            if hit is None:
                return
            matched = hit["address"]
        total_found += 1
        if len(candidates) < max_candidates:
            filled = [{"index": p, "word": wordlist[idx_tuple[p]]} for p in missing]
            item = {"phrase": phrase, "filled": filled}
            if matched:
                item["matched_address"] = matched
            candidates.append(item)

    base = [ck.index.get(w, 0) for w in words]

    # Casos pesados -> multi-núcleo:
    #  (a) 2 posições por força bruta, nenhuma é a última (2048² checksums);
    #  (b) 1 no meio + a última, COM endereço-alvo: só 2048×128 candidatas, mas cada uma
    #      deriva endereços (~300 s em 1 núcleo). Sem alvo o caso (b) leva < 1 s: 1 núcleo.
    n_workers = _resolve_workers(workers)
    heavy_two = len(gen_positions) == 2 and total >= PARALLEL_THRESHOLD
    heavy_last = len(gen_positions) == 1 and fill_last and matcher is not None
    if n_workers > 1 and (heavy_two or heavy_last):
        try:
            return _parallel_two_missing(
                base, missing, gen_positions, target_address, target_network,
                max_candidates, n_workers, progress_callback, cancel_check,
                wordlist=wordlist, fill_last=heavy_last)
        except Exception as e:
            # Qualquer problema com o pool (ex.: ambiente congelado atípico): 1 núcleo.
            print(f"[recuperação] multi-núcleo indisponível ({e}); usando 1 núcleo.")

    for combo in itertools.product(range(len(wordlist)), repeat=len(gen_positions)):
        checked += 1
        if cancel_check and pacer.cancel_due() and cancel_check():
            cancelled = True
            break
        if progress_callback and pacer.progress_due():
            progress_callback({"checked": checked, "total": total, "found": total_found})
        idx = list(base)
        for pos, v in zip(gen_positions, combo):
            idx[pos] = v
        if fill_last:
            for last in ck.last_word_indices([idx[i] for i in range(n) if i != last_idx]):
                idx[last_idx] = last
                consider(list(idx))
        else:
            if ck.valid_indices(idx):
                consider(idx)
    return finish()


def recover_missing_unknown(words, wordlist, target_address=None, target_network=None,
                            max_candidates=DEFAULT_MAX_RESULTS, progress_callback=None,
                            cancel_check=None):
    """
    Uma palavra faltante em posição DESCONHECIDA: o usuário tem 11 (ou 23) palavras e não
    sabe onde a que falta encaixa. Insere cada palavra em cada posição e testa o checksum.

    Retorna {candidates, total_found, truncated, checked, cancelled}.
    """
    ck = Checksum(wordlist)
    known = [(w or "").strip().lower() for w in words if w and w.strip()]
    for i, w in enumerate(known):
        if w not in ck.index:
            raise ValueError(f"Palavra fora da wordlist: '{w}'. Corrija antes.")
    target_len = len(known) + 1
    if target_len not in VALID_LENGTHS:
        raise ValueError(f"Para posição desconhecida, informe 11, 14, 17, 20 ou 23 palavras "
                         f"(veio com {len(known)}).")
    known_idx = [ck.index[w] for w in known]
    matcher = _make_matcher(target_address, target_network, bulk=True)
    candidates, total_found, checked, cancelled = [], 0, 0, False
    pacer = _Pacer()

    for pos in range(target_len):
        if cancelled:
            break
        for v in range(len(wordlist)):
            checked += 1
            if cancel_check and pacer.cancel_due() and cancel_check():
                cancelled = True
                break
            if progress_callback and pacer.progress_due():
                progress_callback({"checked": checked, "total": target_len * len(wordlist),
                                   "found": total_found})
            idx = known_idx[:pos] + [v] + known_idx[pos:]
            if not ck.valid_indices(idx):
                continue
            phrase = " ".join(wordlist[i] for i in idx)
            matched = None
            if matcher is not None:
                hit = matcher.match(phrase)
                if hit is None:
                    continue
                matched = hit["address"]
            total_found += 1
            if len(candidates) < max_candidates:
                item = {"phrase": phrase, "inserted_word": wordlist[v], "index": pos}
                if matched:
                    item["matched_address"] = matched
                candidates.append(item)
    return {"candidates": candidates, "total_found": total_found,
            "truncated": total_found > len(candidates), "checked": checked, "cancelled": cancelled}


# ---------------------------------------------------------------------------
# Motor único: candidatas por posição
# ---------------------------------------------------------------------------
# Um só fluxo cobre palavra faltante + erro/OCR + placa parcial + combinações. Cada
# posição recebe um "spec":
#   {"type":"known",  "word":"abandon"}        -> palavra certa
#   {"type":"options","words":["art","act"]}   -> duvidosa (lista de possíveis)
#   {"type":"any"}                              -> ilegível/faltante (testa todas)
#   {"type":"prefix", "value":"ab"}            -> só as letras iniciais são legíveis
# Com um endereço-alvo, permite casos maiores (até 3 posições livres).

MIXED_MAX_COMBOS = 5_000_000   # teto de segurança sem a última palavra (gerada direto)


def recover_mixed(words, wordlist, position_specs=None, target_address=None,
                  target_network=None, max_candidates=DEFAULT_MAX_RESULTS,
                  progress_callback=None, cancel_check=None):
    """
    Recuperação combinada por posição. `position_specs` é a lista de specs (uma por
    posição); se vier vazia, cai no comportamento de 'palavra faltante' usando `words`
    (campos vazios/'?' = any; demais = known).

    Retorna {candidates, total_found, truncated, checked, cancelled}.
    """
    ck = Checksum(wordlist)
    wl_set = set(wordlist)

    # Monta os specs a partir de `words` quando não vierem prontos.
    if not position_specs:
        position_specs = []
        for w in words:
            w = (w or "").strip().lower()
            position_specs.append({"type": "any"} if w in ("", "?") else {"type": "known", "word": w})

    n = len(position_specs)
    if n not in VALID_LENGTHS:
        raise ValueError(f"A seed precisa ter 12, 15, 18, 21 ou 24 posições (veio com {n}).")

    # Resolve cada posição em uma lista de índices candidatos.
    per_pos = []          # lista de listas de índices
    variable = []         # posições que não são 'known' (para reportar no resultado)
    for i, spec in enumerate(position_specs):
        t = (spec or {}).get("type", "any")
        if t == "known":
            w = (spec.get("word") or "").strip().lower()
            if w not in ck.index:
                viz = word_neighbors(w, wl_set, wordlist, limit=5)
                dica = f" Parecidas: {', '.join(viz)}." if viz else ""
                raise ValueError(f"Posição {i+1}: '{w}' não está na wordlist.{dica} "
                                 f"Marque como duvidosa ou ilegível.")
            per_pos.append([ck.index[w]])
        elif t == "options":
            opts = [(x or "").strip().lower() for x in (spec.get("words") or [])]
            idxs = [ck.index[x] for x in opts if x in ck.index]
            if not idxs:
                raise ValueError(f"Posição {i+1}: nenhuma das opções está na wordlist.")
            per_pos.append(idxs)
            variable.append(i)
        elif t == "prefix":
            pref = (spec.get("value") or "").strip().lower()
            if not pref:
                raise ValueError(f"Posição {i+1}: prefixo vazio. Use 'ilegível' se não souber letras.")
            idxs = [j for j, wd in enumerate(wordlist) if wd.startswith(pref)]
            if not idxs:
                raise ValueError(f"Posição {i+1}: nenhuma palavra BIP39 começa com '{pref}'.")
            per_pos.append(idxs)
            variable.append(i)
        else:  # any
            per_pos.append(list(range(len(wordlist))))
            variable.append(i)

    # A última palavra é gerada direto pelo checksum quando é 'any' (2048) — não multiplica.
    last_idx = n - 1
    free_last = len(per_pos[last_idx]) == len(wordlist)
    body = per_pos[:-1] if free_last else per_pos

    total = 1
    for lst in body:
        total *= len(lst)
    if total > MIXED_MAX_COMBOS:
        raise ValueError(
            f"O espaço de busca ({total:,} combinações) é grande demais. ".replace(",", ".") +
            "Reduza marcando mais posições como conhecidas/duvidosas, informe letras iniciais "
            "ou use um endereço-alvo.")

    matcher = _make_matcher(target_address, target_network, bulk=True)
    candidates, total_found, checked, cancelled = [], 0, 0, False
    pacer = _Pacer()
    base = [lst[0] for lst in per_pos]

    def consider(idx):
        nonlocal total_found
        phrase = " ".join(wordlist[k] for k in idx)
        matched = None
        if matcher is not None:
            hit = matcher.match(phrase)
            if hit is None:
                return
            matched = hit["address"]
        total_found += 1
        if len(candidates) < max_candidates:
            item = {"phrase": phrase,
                    "filled": [{"index": p, "word": wordlist[idx[p]]} for p in variable]}
            if matched:
                item["matched_address"] = matched
            candidates.append(item)

    for combo in itertools.product(*body):
        checked += 1
        if cancel_check and pacer.cancel_due() and cancel_check():
            cancelled = True
            break
        if progress_callback and pacer.progress_due():
            progress_callback({"checked": checked, "total": total, "found": total_found})
        idx = list(base)
        for pos, v in zip(range(len(body)), combo):
            idx[pos] = v
        if free_last:
            prefix = [idx[k] for k in range(n) if k != last_idx]
            for last in ck.last_word_indices(prefix):
                idx[last_idx] = last
                consider(idx)
        else:
            if ck.valid_indices(idx):
                consider(idx)

    return {"candidates": candidates, "total_found": total_found,
            "truncated": total_found > len(candidates), "checked": checked, "cancelled": cancelled}


# ---------------------------------------------------------------------------
# Recuperação de seeds Electrum (v2 standard/segwit)
# ---------------------------------------------------------------------------
# Electrum não tem checksum por palavra: a validade é um prefixo de versão em
# HMAC-SHA512 da frase. Então não dá para podar com o checksum nem usar o truque da
# última palavra; cada candidata é validada pelo validador do Electrum. As palavras
# vêm da wordlist BIP39 em inglês (o Electrum v2 usa essa lista). O filtro de endereço
# não se aplica (a derivação do Electrum é outra), então ele é ignorado aqui.

ELECTRUM_MAX_COMBOS = 5_000_000


def recover_electrum(words, wordlist, max_candidates=DEFAULT_MAX_RESULTS,
                     progress_callback=None, cancel_check=None):
    """
    Recupera uma seed Electrum v2 com 1-2 palavras faltantes (vazias/'?') e/ou erros de
    digitação (palavras fora da lista viram vizinhas plausíveis). Valida pelo prefixo de
    versão do Electrum (standard/segwit). Retorna {candidates, total_found, truncated,
    checked, cancelled, scheme:'electrum'}.
    """
    validators = _electrum_validators()
    if not validators:
        raise ValueError("Suporte a Electrum indisponível nesta instalação.")
    wl_set = set(wordlist)
    idx_of = {w: i for i, w in enumerate(wordlist)}
    words = [(w or "").strip().lower() for w in words]
    n = len(words)
    if n not in (12, 13, 24, 25):   # Electrum usa 12 (ou 13/25 com 2FA)
        raise ValueError(f"Seed Electrum costuma ter 12 palavras (veio com {n}).")

    per_pos, variable = [], []
    for i, w in enumerate(words):
        if w in ("", "?"):
            per_pos.append(list(range(len(wordlist)))); variable.append(i)
        elif w in idx_of:
            per_pos.append([idx_of[w]])
        else:
            viz = word_neighbors(w, wl_set, wordlist, limit=6)
            if not viz:
                raise ValueError(f"Posição {i+1}: '{w}' não está na lista e não tem vizinha.")
            per_pos.append([idx_of[v] for v in viz]); variable.append(i)

    total = 1
    for lst in per_pos:
        total *= len(lst)
    if total > ELECTRUM_MAX_COMBOS:
        raise ValueError(f"Espaço de busca grande demais ({total:,} combinações). ".replace(",", ".") +
                         "Informe mais palavras ou letras.")

    def electrum_type(phrase):
        for perfil, v in validators:
            try:
                if v.IsValid(phrase):
                    return perfil
            except Exception:
                continue
        return None

    candidates, total_found, checked, cancelled = [], 0, 0, False
    pacer = _Pacer()
    for combo in itertools.product(*per_pos):
        checked += 1
        if cancel_check and pacer.cancel_due() and cancel_check():
            cancelled = True
            break
        if progress_callback and pacer.progress_due():
            progress_callback({"checked": checked, "total": total, "found": total_found})
        phrase = " ".join(wordlist[k] for k in combo)
        perfil = electrum_type(phrase)
        if not perfil:
            continue
        total_found += 1
        if len(candidates) < max_candidates:
            candidates.append({
                "phrase": phrase, "electrum_type": perfil,
                "filled": [{"index": p, "word": wordlist[combo[p]]} for p in variable],
            })
    return {"candidates": candidates, "total_found": total_found,
            "truncated": total_found > len(candidates), "checked": checked,
            "cancelled": cancelled, "scheme": "electrum"}


# ---------------------------------------------------------------------------
# 3) Recuperação por permutação (ordem embaralhada)
# ---------------------------------------------------------------------------

def recover_permutation(words, wordlist, fixed_indices=None,
                        target_address=None, target_network=None,
                        max_candidates=DEFAULT_MAX_RESULTS):
    """
    A seed tem as palavras certas mas em ordem incerta. Permuta apenas as posições NÃO
    travadas (`fixed_indices` são as que já se sabe corretas), validando checksum e filtro.

    O nº de posições livres é limitado a MAX_PERMUTATION_WORDS (fatorial explode).
    Retorna lista de {phrase, order:[índices originais na nova ordem]}.
    """
    ck = Checksum(wordlist)
    words = [(w or "").strip().lower() for w in words]
    fixed_indices = set(fixed_indices or [])
    for i, w in enumerate(words):
        if w not in ck.index:
            raise ValueError(f"Palavra fora da wordlist na posição {i+1}: '{w}'. Corrija antes.")
    matcher = _make_matcher(target_address, target_network)

    free_positions = [i for i in range(len(words)) if i not in fixed_indices]
    if len(free_positions) > MAX_PERMUTATION_WORDS:
        raise ValueError(
            f"{len(free_positions)} posições livres excedem o limite de {MAX_PERMUTATION_WORDS}. "
            f"Trave mais palavras (fixed_indices) para reduzir o espaço."
        )

    free_words = [words[i] for i in free_positions]
    candidates, total_found = [], 0
    seen = set()
    for perm in itertools.permutations(free_words):
        candidate = list(words)
        for pos, word in zip(free_positions, perm):
            candidate[pos] = word
        key = tuple(candidate)
        if key in seen:
            continue
        seen.add(key)
        if not ck.valid_indices([ck.index[w] for w in candidate]):
            continue
        phrase = " ".join(candidate)
        matched = None
        if matcher is not None:
            hit = matcher.match(phrase)
            if hit is None:
                continue
            matched = hit["address"]
        total_found += 1
        if len(candidates) < max_candidates:
            item = {"phrase": phrase, "order": candidate}
            if matched:
                item["matched_address"] = matched
            candidates.append(item)
    return {"candidates": candidates, "total_found": total_found,
            "truncated": total_found > len(candidates)}


# ---------------------------------------------------------------------------
# 4) Ataque de passphrase BIP39 (carteira oculta / negação plausível)
# ---------------------------------------------------------------------------

def _expand_masks(passphrases, masks):
    """Expande máscaras simples do tipo 'senha?d?d' onde ?d=0-9. Suporta ?d e ?l (a-z)."""
    charset = {"?d": "0123456789", "?l": "abcdefghijklmnopqrstuvwxyz"}
    for m in masks or []:
        # Localiza tokens de máscara
        tokens = []
        i = 0
        literal = ""
        segments = []
        while i < len(m):
            if m[i] == "?" and i + 1 < len(m) and ("?" + m[i+1]) in charset:
                if literal:
                    segments.append(("lit", literal)); literal = ""
                segments.append(("set", charset["?" + m[i+1]]))
                i += 2
            else:
                literal += m[i]; i += 1
        if literal:
            segments.append(("lit", literal))
        choices = [[s] if t == "lit" else list(s) for t, s in segments]
        for combo in itertools.product(*choices):
            yield "".join(combo)
    for p in passphrases or []:
        yield p


def recover_passphrase(seed_phrase, target_address, target_network,
                       passphrases=None, masks=None, max_candidates=DEFAULT_MAX_RESULTS,
                       progress_callback=None, cancel_check=None):
    """
    Dada uma seed BIP39 VÁLIDA que sozinha só deriva endereços vazios/isca, procura a
    passphrase (25ª palavra) que reconstrói a carteira real, batendo contra `target_address`
    (endereço, mesmo parcial, obtido de inteligência: extrato, print, blockchain).

    `passphrases`: lista de dicionário (senhas do investigado, datas, apelidos...).
    `masks`: máscaras simples (ex.: "nome?d?d?d?d").
    Retorna {candidates, total_found, truncated, checked, cancelled}.
    """
    if not Bip39MnemonicValidator().IsValid(seed_phrase):
        raise ValueError("Seed base inválida. Corrija o checksum antes do ataque de passphrase.")
    try:
        matcher = AddressMatcher(target_address, target_network or "AUTO", bulk=True)
    except ValueError as e:
        raise ValueError("O ataque de passphrase exige um endereço-alvo para casar. " + str(e))

    candidates, total_found, checked, cancelled = [], 0, 0, False
    pacer = _Pacer()
    for pp in _expand_masks(passphrases, masks):
        checked += 1
        if cancel_check and pacer.cancel_due() and cancel_check():
            cancelled = True
            break
        if progress_callback and pacer.progress_due():
            progress_callback({"checked": checked, "found": total_found})
        hit = None
        try:
            hit = matcher.match(seed_phrase, passphrase=pp)
        except Exception:
            hit = None
        if hit is not None:
            total_found += 1
            if len(candidates) < max_candidates:
                candidates.append({"passphrase": pp, "matched_address": hit["address"],
                                   "matched_path": hit["path"]})
    return {"candidates": candidates, "total_found": total_found,
            "truncated": total_found > len(candidates), "checked": checked, "cancelled": cancelled}
