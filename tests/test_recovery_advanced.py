"""
Testes determinísticos da recuperação avançada. Rodam offline e são agnósticos de SO
(mesma saída no macOS de desenvolvimento e no Windows das delegacias).

Uso:  PYTHONPATH=<raiz> .venv/bin/python tests/test_recovery_advanced.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bip_utils import Bip39SeedGenerator, Bip44, Bip44Coins, Bip44Changes
from utils.bip39_wordlist import WORD_LIST
from utils.recovery_advanced import (
    suggest_word_corrections, recover_typos,
    recover_missing_words, recover_permutation, recover_passphrase,
)

TEST_SEED = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"
ETH_ADDR = "0x9858EfFD232B4033E47d90003D41EC34EcaEda94"  # conta0/índice0 sem passphrase


def eth_addr(seed_phrase, passphrase=""):
    seed_bytes = Bip39SeedGenerator(seed_phrase).Generate(passphrase)
    bip = Bip44.FromSeed(seed_bytes, Bip44Coins.ETHEREUM)
    return bip.Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT).AddressIndex(0).PublicKey().ToAddress()


def ok(name):
    print(f"  ✓ {name}")


def test_fuzzy_suggestions():
    words = TEST_SEED.split()
    words[0] = "abandom"  # typo
    sugg = suggest_word_corrections(words, WORD_LIST)
    assert sugg[0]["in_wordlist"] is False
    assert "abandon" in sugg[0]["suggestions"], sugg[0]
    assert sugg[1]["in_wordlist"] is True
    ok("fuzzy: sugere 'abandon' para 'abandom'")


def test_recover_typos():
    words = TEST_SEED.split()
    words[11] = "abou"  # typo na última palavra
    res = recover_typos(words, WORD_LIST)
    phrases = [r["phrase"] for r in res["candidates"]]
    assert TEST_SEED in phrases, f"seed original não recuperada; {len(phrases)} candidatas"
    ok(f"typo: recuperou a seed original entre {len(phrases)} candidatas")


def test_missing_one_word():
    words = TEST_SEED.split()
    words[11] = ""  # apaga a última
    res = recover_missing_words(words, WORD_LIST)
    filled_words = {r["filled"][0]["word"] for r in res["candidates"]}
    assert "about" in filled_words, "palavra correta não encontrada"
    ok(f"1 faltante: 'about' entre {len(res['candidates'])} candidatas válidas (checksum)")


def test_missing_one_word_with_address_filter():
    words = TEST_SEED.split()
    words[11] = ""
    res = recover_missing_words(words, WORD_LIST, target_address=ETH_ADDR, target_network="EVM")
    phrases = [r["phrase"] for r in res["candidates"]]
    assert TEST_SEED in phrases, "filtro de endereço eliminou a seed correta"
    # O filtro deve reduzir drasticamente vs. sem filtro.
    assert len(phrases) <= 5, f"filtro deveria podar forte; veio {len(phrases)}"
    ok(f"1 faltante + filtro de endereço: {len(phrases)} candidata(s), inclui a correta")


def test_permutation():
    words = TEST_SEED.split()
    # troca as posições 10 e 11 (abandon <-> about)
    words[10], words[11] = words[11], words[10]
    fixed = list(range(10))  # trava as 10 primeiras; permuta só as 2 últimas
    res = recover_permutation(words, WORD_LIST, fixed_indices=fixed)
    phrases = [r["phrase"] for r in res["candidates"]]
    assert TEST_SEED in phrases, "ordem original não recuperada"
    ok(f"permutação: ordem original recuperada entre {len(phrases)} candidata(s)")


def test_passphrase_attack():
    target = eth_addr(TEST_SEED, passphrase="TREZOR")
    assert target != ETH_ADDR, "passphrase deveria mudar o endereço"
    res = recover_passphrase(
        TEST_SEED, target_address=target, target_network="EVM",
        passphrases=["senha errada", "1234", "TREZOR", "outra"],
    )
    found = [r["passphrase"] for r in res["candidates"]]
    assert "TREZOR" in found, f"passphrase não encontrada; {found}"
    ok("passphrase: 'TREZOR' recuperada por dicionário contra endereço-alvo")


def test_passphrase_mask():
    target = eth_addr(TEST_SEED, passphrase="pin42")
    res = recover_passphrase(
        TEST_SEED, target_address=target, target_network="EVM",
        masks=["pin?d?d"],
    )
    found = [r["passphrase"] for r in res["candidates"]]
    assert "pin42" in found, f"máscara não gerou 'pin42'; {found}"
    ok("passphrase: máscara 'pin?d?d' recuperou 'pin42'")


def test_parallel_two_missing_portuguese():
    # Regressão: os processos do modo paralelo usavam sempre a wordlist em inglês.
    from utils.recovery_advanced import detect_language
    seed = "luneta papiro molusco arejar cativar gabarito amador delator trevo visto bruxo profeta"
    words = seed.split()
    words[2] = words[5] = ""
    wl, lang = detect_language(words, WORD_LIST)
    assert lang == "português", lang
    res = recover_missing_words(words, wl, max_candidates=300000, workers=2)
    phrases = {r["phrase"] for r in res["candidates"]}
    assert seed in phrases, "seed em português não recuperada no modo paralelo"
    ok(f"paralelo (2 processos): seed em português recuperada entre {res['total_found']} candidatas")


def test_parallel_middle_plus_last_with_filter():
    # Caso 1 faltante no meio + a última, com endereço-alvo: roda no motor paralelo.
    seed24 = ("legal winner thank year wave sausage worth useful legal winner thank year "
              "wave sausage worth useful legal winner thank year wave sausage worth title")
    words = seed24.split()
    words[5] = words[23] = ""
    res = recover_missing_words(words, WORD_LIST, target_address=eth_addr(seed24),
                                target_network="EVM", workers=2)
    phrases = [r["phrase"] for r in res["candidates"]]
    assert phrases == [seed24], f"esperava só a seed correta; veio {phrases[:3]}"
    assert res["checked"] == 2048, res["checked"]
    ok("paralelo: 1 faltante no meio + a última, com endereço-alvo (24 palavras)")


def test_missing_guard():
    words = TEST_SEED.split()
    words[9] = words[10] = words[11] = ""  # 3 faltantes
    try:
        recover_missing_words(words, WORD_LIST)
        raise AssertionError("deveria ter barrado 3 palavras faltantes")
    except ValueError:
        ok("guarda: 3+ palavras faltantes é rejeitado")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    print(f"Rodando {len(tests)} testes de recuperação avançada...\n")
    for t in tests:
        t()
    print("\nTODOS OS TESTES PASSARAM.")
