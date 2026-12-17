"""
Testes determinísticos e OFFLINE da camada de ativos (blockchain_api) e das novas
redes EVM de derivação. Nada de rede: exercitam apenas a lógica pura (posse de NFTs,
mapeamentos e derivação BIP44), portanto rodam igual no macOS e no Windows.

Uso:  PYTHONPATH=<raiz> .venv/bin/python tests/test_blockchain_assets.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils import blockchain_api as bc
from utils.wallet_derivation import derive_addresses

SEED = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"
ETH_ADDR = "0x9858EfFD232B4033E47d90003D41EC34EcaEda94"
ADDR = "0xabc0000000000000000000000000000000000001"


def test_erc721_net_ownership():
    # Recebe #1, envia #1 (não possui mais), recebe #2 (possui), recebe #9 de outra coleção.
    events = [
        {"contractAddress": "0xC1", "tokenID": "1", "tokenName": "Punks", "to": ADDR, "from": "0x0"},
        {"contractAddress": "0xC1", "tokenID": "1", "tokenName": "Punks", "to": "0xdead", "from": ADDR},
        {"contractAddress": "0xC1", "tokenID": "2", "tokenName": "Punks", "to": ADDR, "from": "0x0"},
        {"contractAddress": "0xC2", "tokenID": "9", "tokenName": "Apes", "to": ADDR, "from": "0x0"},
    ]
    h = bc.compute_erc721_holdings(events, ADDR)
    assert h["0xc1"]["count"] == 1, h        # só o #2 permanece
    assert h["0xc1"]["standard"] == "ERC-721"
    assert h["0xc2"]["count"] == 1, h
    assert h["0xc2"]["name"] == "Apes"
    print("  ✓ ERC-721: posse líquida por (contrato, tokenId)")


def test_erc721_none_when_all_sent():
    events = [
        {"contractAddress": "0xC1", "tokenID": "7", "tokenName": "X", "to": ADDR, "from": "0x0"},
        {"contractAddress": "0xC1", "tokenID": "7", "tokenName": "X", "to": "0xdead", "from": ADDR},
    ]
    assert bc.compute_erc721_holdings(events, ADDR) == {}
    print("  ✓ ERC-721: nada em posse após enviar tudo")


def test_erc1155_net_quantity():
    events = [
        {"contractAddress": "0xD1", "tokenID": "5", "tokenName": "Items", "to": ADDR, "from": "0x0", "tokenValue": "10"},
        {"contractAddress": "0xD1", "tokenID": "5", "tokenName": "Items", "to": "0xdead", "from": ADDR, "tokenValue": "4"},
        {"contractAddress": "0xD1", "tokenID": "7", "tokenName": "Items", "to": ADDR, "from": "0x0", "tokenValue": "0"},
    ]
    h = bc.compute_erc1155_holdings(events, ADDR)
    # tokenId 5 tem saldo 6 (>0) -> conta; tokenId 7 tem 0 -> não conta.
    assert h["0xd1"]["count"] == 1, h
    assert h["0xd1"]["standard"] == "ERC-1155"
    print("  ✓ ERC-1155: quantidade líquida positiva por tokenId")


def test_new_evm_chains_derive_eth_address():
    # Toda rede EVM (coin_type 60) deve produzir exatamente o endereço Ethereum da seed.
    for net in ["AVAX", "GNOSIS", "LINEA", "SCROLL", "BLAST"]:
        w = derive_addresses(SEED, "", [net], "0", "0-0", [], [0])
        assert w, f"{net}: nada derivado"
        assert w[0]["address"] == ETH_ADDR, f"{net}: {w[0]['address']} != {ETH_ADDR}"
    print("  ✓ Novas redes EVM derivam o endereço ETH (AVAX/GNOSIS/LINEA/SCROLL/BLAST)")


def test_evm_networks_have_chain_ids_and_explorers():
    common = bc.API_CONFIG["EVM_COMMON"]
    for net in bc.EVM_NETWORKS:
        assert net in common["chain_ids"], f"{net} sem chain_id"
        assert net in common["explorer_link_base"], f"{net} sem explorer"
        assert net in bc.PRICE_API_CONFIG["ids_map"], f"{net} sem id de preço nativo"
    print(f"  ✓ {len(bc.EVM_NETWORKS)} redes EVM com chain_id, explorer e id de preço")


def test_price_cache_roundtrip():
    # O cache TTL guarda e devolve sem ir à rede.
    bc._cache_put("id:__teste__", bc.Decimal("1.23"))
    assert bc._cache_get("id:__teste__") == bc.Decimal("1.23")
    print("  ✓ cache de preços (put/get) funciona")


def test_router_unknown_network():
    r = bc.get_blockchain_data("x", "MOEDA_INEXISTENTE")
    assert r.get("error") or r.get("error_fatal")
    assert r["balances_tokens"] == [] and r["nfts"] == []
    print("  ✓ roteador trata rede desconhecida sem quebrar")



# ---------------------------------------------------------------------------
# Falha de API != endereço vazio  /  stablecoin não escapa pela ordem do histórico
# ---------------------------------------------------------------------------
def _fake_evm_calls(respostas, registro):
    """Substitui _evm_call por respostas canned; registra os contratos consultados."""
    def fake(base, action, address, chain_id, api_key, extra=None):
        registro.append((action, (extra or {}).get("contractaddress")))
        r = respostas.get(action, {"status": "1", "result": []})
        return r(extra) if callable(r) else r
    return fake


def _sem_rede(monkey_alvo):
    """Neutraliza as consultas de preço (CoinGecko) para o teste ficar offline."""
    monkey_alvo.get_real_time_prices = lambda ids: {}
    monkey_alvo.get_token_prices_by_contract = lambda plat, contratos: {}


def test_api_error_nao_vira_endereco_vazio():
    # Chave ausente/inválida: a consulta NÃO aconteceu. Reportar "vazio" seria
    # afirmar no laudo que a carteira está limpa sem ter olhado.
    orig_call, orig_p1, orig_p2 = bc._evm_call, bc.get_real_time_prices, bc.get_token_prices_by_contract
    try:
        _sem_rede(bc)
        bc._evm_call = _fake_evm_calls(
            {"balance": {"error_api": "Missing/Invalid API Key", "error_kind": "auth"}}, [])
        r = bc.get_evm_data(ETH_ADDR, "ETH", api_key=None)
    finally:
        bc._evm_call, bc.get_real_time_prices, bc.get_token_prices_by_contract = orig_call, orig_p1, orig_p2

    assert r.get("error_fatal"), "falha de API precisa marcar error_fatal"
    assert "Missing/Invalid API Key" in r["error_fatal"]
    assert r["has_real_balance"] is False
    print("  ✓ erro de API vira error_fatal, não 'endereço vazio'")


def test_usdt_consultado_mesmo_soterrado_por_spam():
    # Carteira inundada de token-spam recente: o histórico enche o teto de descoberta
    # e o USDT nem aparece nele. Ainda assim o contrato conhecido tem de ser consultado.
    spam = [{"contractAddress": "0x%040x" % i, "tokenSymbol": "SPAM%d" % i,
             "tokenDecimal": "18", "to": ETH_ADDR, "from": "0x0"}
            for i in range(1, 121)]
    USDT = "0xdac17f958d2ee523a2206206994597c13d831ec7"

    registro = []
    orig_call, orig_p1, orig_p2 = bc._evm_call, bc.get_real_time_prices, bc.get_token_prices_by_contract
    try:
        _sem_rede(bc)
        bc._evm_call = _fake_evm_calls({
            "balance": {"status": "1", "result": "0"},
            "tokentx": {"status": "1", "result": spam},
            # 1.000,00 USDT (6 casas) só para o contrato do USDT; zero no resto.
            "tokenbalance": lambda extra: {
                "status": "1",
                "result": "1000000000" if (extra or {}).get("contractaddress") == USDT else "0",
            },
        }, registro)
        r = bc.get_evm_data(ETH_ADDR, "ETH", api_key="chave-teste")
    finally:
        bc._evm_call, bc.get_real_time_prices, bc.get_token_prices_by_contract = orig_call, orig_p1, orig_p2

    consultados = [c for a, c in registro if a == "tokenbalance"]
    assert USDT in consultados, "USDT precisa ser consultado mesmo fora do histórico recente"
    achados = {t["symbol"]: t["amount"] for t in r["balances_tokens"]}
    assert achados.get("USDT") == bc.Decimal("1000"), f"saldo USDT errado: {achados}"
    assert r["has_real_balance"] is True
    print("  ✓ USDT achado mesmo soterrado por 120 tokens-spam recentes")


def test_tabela_de_tokens_conhecidos_bem_formada():
    # Contratos em minúsculas (a comparação é feita em lower) e decimais plausíveis.
    for rede, tokens in bc.EVM_KNOWN_TOKENS.items():
        assert rede in bc.EVM_NETWORKS, f"{rede} não é rede EVM suportada"
        for contrato, (simbolo, casas) in tokens.items():
            assert contrato == contrato.lower(), f"{rede}/{simbolo}: contrato precisa ser minúsculo"
            assert contrato.startswith("0x") and len(contrato) == 42, f"{rede}/{simbolo}: contrato inválido"
            assert 0 < casas <= 18, f"{rede}/{simbolo}: decimais implausíveis ({casas})"
    # A stablecoin mais usada em crime patrimonial não pode faltar onde existe.
    for rede in ("ETH", "BSC", "MATIC", "ARBITRUM", "OPTIMISM", "AVAX"):
        simbolos = {s for s, _ in bc.EVM_KNOWN_TOKENS[rede].values()}
        assert any(x.startswith("USDT") for x in simbolos), f"{rede} sem USDT na tabela"
    total = sum(len(t) for t in bc.EVM_KNOWN_TOKENS.values())
    print(f"  ✓ tabela de tokens conhecidos íntegra ({total} contratos em {len(bc.EVM_KNOWN_TOKENS)} redes)")


def test_classificacao_de_erro_de_api():
    assert bc._classify_api_error("notok", "missing/invalid api key") == "auth"
    assert bc._classify_api_error("notok", "max rate limit reached") == "rate_limit"
    assert bc._api_error({"error_api": "x"}) == "x"
    assert bc._api_error({"status": "1", "result": "0"}) is None
    print("  ✓ classificação de erro de API (auth / rate_limit / resposta válida)")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    print(f"Rodando {len(tests)} testes de ativos/derivação...\n")
    for t in tests:
        t()
    print("\nTODOS OS TESTES PASSARAM.")
