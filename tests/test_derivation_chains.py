"""
Vetores determinísticos de derivação por chain (seed BIP39 de teste pública).
Valores conferidos contra vetores canônicos (iancoleman / BIP39 tool).

Uso:  PYTHONPATH=<raiz> .venv/bin/python tests/test_derivation_chains.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.wallet_derivation import derive_addresses

SEED = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"

# Endereço esperado em conta 0, índice 0, cadeia externa.
EXPECTED = {
    "ETH":  "0x9858EfFD232B4033E47d90003D41EC34EcaEda94",
    "LTC":  "LUWPbpM43E2p7ZSh8cyTBEkvpHmr3cB8Ez",
    "DOGE": "DBus3bamQjgJULBJtYXpEzDWQRwF5iwxgC",
    "DASH": "XoJA8qE3N2Y3jMLEtZ3vcN42qseZ8LvFf5",
    "BCH":  "bitcoincash:qqyx49mu0kkn9ftfj6hje6g2wfer34yfnq5tahq3q6",
    "ZEC":  "t1XVXWCvpMgBvUaed4XDqWtgQgJSu1Ghz7F",
}
# Bitcoin por tipo de endereço.
EXPECTED_BTC = {
    "P2PKH":  "1LqBGSKuX5yYUonjxT5qGfpUsXKYYWeabA",
    "BECH32": "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
}


def _first(network, btc_types=None):
    w = derive_addresses(SEED, "", [network], "0", "0-0", btc_types or [], [0])
    return w


def test_new_altcoins():
    for net in ["LTC", "DOGE", "DASH", "BCH", "ZEC"]:
        w = _first(net)
        assert w, f"{net}: nada derivado"
        got = w[0]["address"]
        assert got == EXPECTED[net], f"{net}: esperado {EXPECTED[net]}, veio {got}"
        assert w[0]["private_key"], f"{net}: WIF vazio"
        print(f"  ✓ {net}: {got}")


def test_eth_and_btc_regression():
    assert _first("ETH")[0]["address"] == EXPECTED["ETH"]
    print(f"  ✓ ETH (regressão): {EXPECTED['ETH']}")
    w = _first("BTC", ["P2PKH", "BECH32"])
    by_type = {x["address_type"]: x["address"] for x in w}
    for t, addr in EXPECTED_BTC.items():
        assert by_type[t] == addr, f"BTC {t}: esperado {addr}, veio {by_type.get(t)}"
        print(f"  ✓ BTC {t}: {addr}")


def test_determinism():
    a = _first("LTC")[0]["address"]
    b = _first("LTC")[0]["address"]
    assert a == b
    print("  ✓ determinismo: duas derivações LTC idênticas")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    print(f"Rodando {len(tests)} testes de derivação por chain...\n")
    for t in tests:
        t()
    print("\nTODOS OS TESTES PASSARAM.")
