"""
Camada de consulta a blockchains para a Fênix (perícia de ativos virtuais).

Objetivo forense: dado um endereço derivado de uma seed, revelar TUDO de valor que ele
controla — não só a moeda nativa e um par de stablecoins, mas qualquer token fungível
(ERC-20/TRC-20/SPL) e NFTs (ERC-721/ERC-1155). Criminosos frequentemente escondem valor
em tokens obscuros ou NFTs justamente por acreditarem que ninguém vai olhar.

Estratégia por família de rede:
- BTC/LTC ....... Esplora (Blockstream / litecoinspace) — saldo UTXO.
- DOGE/DASH/ZEC/BCH  Blockchair — saldo UTXO.
- EVM (11 redes)  Etherscan v2 unificada (uma chave, `chainid`): saldo nativo, descoberta
                  GENÉRICA de ERC-20 via histórico de transferências + saldo atual por
                  contrato, e inventário de NFTs (ERC-721 por posse líquida, ERC-1155 por
                  quantidade líquida).
                  Redes fora do plano grátis da Etherscan (BSC, Base, OP, AVAX, Gnosis...)
                  ou com a Etherscan fora do ar caem para exploradores grátis compatíveis
                  (Blockscout/Routescan) e, por último, para nós RPC públicos (saldo nativo
                  + tokens principais), sempre com aviso do que não foi verificado.
- TRX ........... TronGrid (nativo + tx) + TronScan (lista genérica de TRC-20).
- SOL ........... RPC público (nativo + SPL tokens e NFTs via getTokenAccountsByOwner).

Preços em USD pela CoinGecko, com cache em memória (TTL) para não estourar rate-limit
quando há muitos endereços/tokens. Tokens sem preço listado ainda aparecem (com saldo),
pois o valor de mercado é secundário à evidência de posse.

Estrutura de retorno (uniforme para o app/streaming):
    {
      network, address, balance_native (Decimal), balance_usd (Decimal),
      balances_tokens: [ {symbol, amount(Decimal), contract, usd(Decimal|None), decimals} ],
      nfts:            [ {collection, contract, count, standard} ],
      has_transactions, has_real_balance, explorer_link, [balance_satoshi p/ BTC]
    }
"""

import requests
import json
import time
from decimal import Decimal, getcontext

# Precisão alta para aritmética monetária.
getcontext().prec = 40


# =============================================================================
# PREÇOS (CoinGecko) — ids de moeda nativa e plataformas para preço por contrato
# =============================================================================
PRICE_API_CONFIG = {
    "base_url": "https://api.coingecko.com/api/v3/simple/price",
    "token_price_url": "https://api.coingecko.com/api/v3/simple/token_price",
    "ids_map": {
        "BTC": "bitcoin",
        "ETH": "ethereum",
        "BSC": "binancecoin",
        "MATIC": "matic-network",
        "TRX": "tron",
        "USDT": "tether",
        "USDC": "usd-coin",
        "SOL": "solana",
        # Altcoins UTXO
        "LTC": "litecoin",
        "DOGE": "dogecoin",
        "DASH": "dash",
        "ZEC": "zcash",
        "BCH": "bitcoin-cash",
        # Novas redes EVM (gás nativo)
        "AVAX": "avalanche-2",
        "GNOSIS": "xdai",
        # L2 que usam ETH como gás
        "BASE": "ethereum",
        "OPTIMISM": "ethereum",
        "ARBITRUM": "ethereum",
        "LINEA": "ethereum",
        "SCROLL": "ethereum",
        "BLAST": "ethereum",
    },
}

# Rede EVM -> id de plataforma da CoinGecko (para preço de token por endereço de contrato).
COINGECKO_PLATFORMS = {
    "ETH": "ethereum",
    "BSC": "binance-smart-chain",
    "MATIC": "polygon-pos",
    "BASE": "base",
    "OPTIMISM": "optimistic-ethereum",
    "ARBITRUM": "arbitrum-one",
    "AVAX": "avalanche",
    "GNOSIS": "xdai",
    "LINEA": "linea",
    "SCROLL": "scroll",
    "BLAST": "blast",
    # Solana usa a mesma API por endereço de mint.
    "SOL": "solana",
}

# --- Cache de preços em memória (TTL) --------------------------------------
# Evita repetir chamadas à CoinGecko para o mesmo ativo enquanto varremos dezenas
# de endereços. Chave: string; valor: (timestamp, Decimal|None).
_PRICE_CACHE = {}
_PRICE_TTL_SECONDS = 120


def _cache_get(key):
    hit = _PRICE_CACHE.get(key)
    if hit and (time.time() - hit[0]) < _PRICE_TTL_SECONDS:
        return hit[1]
    return None


def _cache_put(key, value):
    _PRICE_CACHE[key] = (time.time(), value)


# Mapa rede -> nome de chain na API Blockchair (altcoins UTXO).
BLOCKCHAIR_CHAINS = {
    "BTC": "bitcoin",
    "LTC": "litecoin",
    "DOGE": "dogecoin",
    "DASH": "dash",
    "ZEC": "zcash",
    "BCH": "bitcoin-cash",
}
BLOCKCHAIR_DECIMALS = {"BTC": 8, "LTC": 8, "DOGE": 8, "DASH": 8, "ZEC": 8, "BCH": 8}


# =============================================================================
# CONFIG DAS APIs
# =============================================================================
API_CONFIG = {
    "BTC": {
        "base_url": "https://blockstream.info/api",
        "explorer_link_base": "https://mempool.space/address/",
    },
    "EVM_COMMON": {
        "base_url_v2_unified": "https://api.etherscan.io/v2/api",
        "explorer_link_base": {
            "ETH": "https://etherscan.io/address/",
            "BSC": "https://bscscan.com/address/",
            "MATIC": "https://polygonscan.com/address/",
            "BASE": "https://basescan.org/address/",
            "OPTIMISM": "https://optimistic.etherscan.io/address/",
            "ARBITRUM": "https://arbiscan.io/address/",
            "AVAX": "https://snowtrace.io/address/",
            "GNOSIS": "https://gnosisscan.io/address/",
            "LINEA": "https://lineascan.build/address/",
            "SCROLL": "https://scrollscan.com/address/",
            "BLAST": "https://blastscan.io/address/",
        },
        "chain_ids": {
            "ETH": 1, "BSC": 56, "MATIC": 137, "BASE": 8453, "OPTIMISM": 10,
            "ARBITRUM": 42161, "AVAX": 43114, "GNOSIS": 100, "LINEA": 59144,
            "SCROLL": 534352, "BLAST": 81457,
        },
    },
    "TRX": {
        "base_url": "https://api.trongrid.io",
        "tronscan_url": "https://apilist.tronscanapi.com",
        "explorer_link_base": "https://tronscan.org/#/address/",
    },
}

# Redes EVM cobertas (derivam do mesmo endereço estilo Ethereum, coin_type 60).
EVM_NETWORKS = list(API_CONFIG["EVM_COMMON"]["chain_ids"].keys())

# Tetos p/ manter o uso de API sob controle mesmo em carteiras muito movimentadas.
_MAX_TOKENS_PER_ADDRESS = 40      # nº de contratos ERC-20 distintos a checar saldo
_NFT_PAGE_SIZE = 10000            # limite de eventos por página no Etherscan v2

# TRC-20 conhecidos (fallback quando o TronScan falha): contrato -> (símbolo, decimais).
TRC20_KNOWN = {
    "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t": ("USDT", 6),
    "TEkxiTehnzSmSe2XqrBj4w32RUN966rdz8": ("USDC", 6),
    "TPYmHEhy5n8TCEfYGqW2rPxsghSfzghPDn": ("USDD", 18),
    "TMwFHYXLJaRUPeW6421aqXL4ZEzPRFGkGT": ("USDD", 18),
    "TCFLL5dx5ZJdKnWuesXxi1VPwjLVmWZZy9": ("JST", 18),
    "TSSMHYeV2uE9qYH95DqyoCuNCzEL1NvU3S": ("SUN", 18),
    "TLa2f6VPqDgRE67v1736s7bJ8Ray5wYjU7": ("WIN", 6),
}

# Mints SPL conhecidos na Solana: mint -> (símbolo, decimais).
SPL_KNOWN = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": ("USDC", 6),
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": ("USDT", 6),
    "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So": ("mSOL", 9),
    "7dHbWXmci3dT8UFYWYZweBLXgycu7Y3iL6trKn1Y7ARj": ("stSOL", 9),
    "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263": ("BONK", 5),
}
SPL_TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
SPL_TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

# ERC-20 de alto valor por rede EVM: contrato(lower) -> (símbolo, decimais).
# Motivo forense: a descoberta por histórico (`tokentx`) tem janela e teto finitos —
# uma carteira inundada de tokens-spam recentes pode empurrar o USDT para fora da lista,
# e transferências antigas caem fora da janela. Estes contratos são SEMPRE consultados
# diretamente em endereços com atividade, então stablecoin não escapa por ordenação.
EVM_KNOWN_TOKENS = {
    "ETH": {
        "0xdac17f958d2ee523a2206206994597c13d831ec7": ("USDT", 6),
        "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": ("USDC", 6),
        "0x6b175474e89094c44da98b954eedeac495271d0f": ("DAI", 18),
        "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599": ("WBTC", 8),
        "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2": ("WETH", 18),
    },
    "BSC": {
        "0x55d398326f99059ff775485246999027b3197955": ("USDT", 18),
        "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d": ("USDC", 18),
        "0xe9e7cea3dedca5984780bafc599bd69add087d56": ("BUSD", 18),
        "0x1af3f329e8be154074d8769d1ffa4ee058b1dbc3": ("DAI", 18),
        "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c": ("WBNB", 18),
    },
    "MATIC": {
        "0xc2132d05d31c914a87c6611c10748aeb04b58e8f": ("USDT", 6),
        "0x3c499c542cef5e3811e1192ce70d8cc03d5c3359": ("USDC", 6),
        "0x2791bca1f2de4661ed88a30c99a7a9449aa84174": ("USDC.e", 6),
        "0x8f3cf7ad23cd3cadbd9735aff958023239c6a063": ("DAI", 18),
        "0x7ceb23fd6bc0add59e62ac25578270cff1b9f619": ("WETH", 18),
    },
    "ARBITRUM": {
        "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9": ("USDT", 6),
        "0xaf88d065e77c8cc2239327c5edb3a432268e5831": ("USDC", 6),
        "0xff970a61a04b1ca14834a43f5de4533ebddb5cc8": ("USDC.e", 6),
        "0xda10009cbd5d07dd0cecc66161fc93d7c9000da1": ("DAI", 18),
        "0x82af49447d8a07e3bd95bd0d56f35241523fbab1": ("WETH", 18),
    },
    "OPTIMISM": {
        "0x94b008aa00579c1307b0ef2c499ad98a8ce58e58": ("USDT", 6),
        "0x0b2c639c533813f4aa9d7837caf62653d097ff85": ("USDC", 6),
        "0x7f5c764cbc14f9669b88837ca1490cca17c31607": ("USDC.e", 6),
        "0xda10009cbd5d07dd0cecc66161fc93d7c9000da1": ("DAI", 18),
        "0x4200000000000000000000000000000000000006": ("WETH", 18),
    },
    "BASE": {
        "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913": ("USDC", 6),
        "0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca": ("USDbC", 6),
        "0x50c5725949a6f0c72e6c4a641f24049a917db0cb": ("DAI", 18),
        "0x4200000000000000000000000000000000000006": ("WETH", 18),
    },
    "AVAX": {
        "0x9702230a8ea53601f5cd2dc00fdbc13d4df4a8c7": ("USDT", 6),
        "0xc7198437980c041c805a1edcba50c1ce5db95118": ("USDT.e", 6),
        "0xb97ef9ef8734c71904d8002f8b6bc66dd9c48a6e": ("USDC", 6),
        "0xa7d7079b0fead91f3e65f86e8915cb59c1a4c664": ("USDC.e", 6),
        "0xd586e7f844cea2f87f50152665bcbc2c279d8d70": ("DAI.e", 18),
        "0xb31f66aa3c1e785363f0875a1b74e27b85fd66c7": ("WAVAX", 18),
    },
    "GNOSIS": {
        "0x4ecaba5870353805a9f068101a40e0f32ed605c6": ("USDT", 6),
        "0xddafbb505ad214d7b80b1f830fccc89b60fb7a83": ("USDC", 6),
        "0xe91d153e0b41518a2ce8dd3d7944fa863463a97d": ("WXDAI", 18),
    },
    "LINEA": {
        "0xa219439258ca9da29e9cc4ce5596924745e12b93": ("USDT", 6),
        "0x176211869ca2b568f2a7d4ee941e073a821ee1ff": ("USDC", 6),
        "0xe5d7c2a44ffddf6b295a15c148167daaaf5cf34f": ("WETH", 18),
    },
    "SCROLL": {
        "0xf55bec9cafdbe8730f096aa55dad6d22d44099df": ("USDT", 6),
        "0x06efdbff2a14a7c8e15944d1f4a48f9f95f663a4": ("USDC", 6),
        "0x5300000000000000000000000000000000000004": ("WETH", 18),
    },
    "BLAST": {
        "0x4300000000000000000000000000000000000003": ("USDB", 18),
        "0x4300000000000000000000000000000000000004": ("WETH", 18),
    },
}


# =============================================================================
# PREÇOS
# =============================================================================
def get_real_time_prices(asset_ids):
    """
    Preços USD para ids da CoinGecko (ex.: ['bitcoin','ethereum']). Usa cache TTL:
    só pede à rede os ids ainda não cacheados.
    """
    if not asset_ids:
        return {}
    unique_ids = list({i for i in asset_ids if i})

    prices = {}
    missing = []
    for cid in unique_ids:
        cached = _cache_get(f"id:{cid}")
        if cached is not None:
            prices[cid] = cached
        else:
            missing.append(cid)

    if missing:
        try:
            resp = requests.get(
                PRICE_API_CONFIG["base_url"],
                params={"ids": ",".join(missing), "vs_currencies": "usd"},
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            for cid in missing:
                if cid in data and "usd" in data[cid]:
                    val = Decimal(str(data[cid]["usd"]))
                    prices[cid] = val
                    _cache_put(f"id:{cid}", val)
                else:
                    _cache_put(f"id:{cid}", None)  # evita repetir id inexistente
        except requests.exceptions.RequestException as e:
            print(f"ERRO: CoinGecko (nativo): {e}")
    return prices


def get_token_prices_by_contract(platform, contracts):
    """
    Preço USD de tokens por endereço de contrato (CoinGecko). `platform` é o id da
    plataforma (ex.: 'ethereum', 'polygon-pos'). Retorna {contrato_lower: Decimal}.
    Cacheado por (plataforma, contrato).
    """
    if not platform or not contracts:
        return {}
    contracts = [c.lower() for c in contracts if c]

    out = {}
    missing = []
    for c in contracts:
        cached = _cache_get(f"tok:{platform}:{c}")
        if cached is not None:
            out[c] = cached
        else:
            missing.append(c)

    if missing:
        try:
            resp = requests.get(
                f"{PRICE_API_CONFIG['token_price_url']}/{platform}",
                params={"contract_addresses": ",".join(missing), "vs_currencies": "usd"},
                timeout=10,
            )
            # A CoinGecko responde 400 quando NENHUM dos contratos é listado (comum em
            # carteiras cheias de tokens-spam). Tratamos como "sem preço", não como erro.
            data = resp.json() if resp.status_code == 200 else {}
            for c in missing:
                entry = data.get(c) or data.get(c.lower())
                if entry and "usd" in entry:
                    val = Decimal(str(entry["usd"]))
                    out[c] = val
                    _cache_put(f"tok:{platform}:{c}", val)
                else:
                    _cache_put(f"tok:{platform}:{c}", None)  # evita repetir a consulta
        except (requests.exceptions.RequestException, ValueError) as e:
            print(f"AVISO: CoinGecko (token) indisponível: {e}")
            for c in missing:
                _cache_put(f"tok:{platform}:{c}", None)  # não retenta neste ciclo
    # Remove Nones (sem preço) do retorno.
    return {c: v for c, v in out.items() if v is not None}


# =============================================================================
# HTTP AUXILIAR
# =============================================================================
# Falhas de API que jamais podem ser lidas como "endereço sem saldo".
# Ordem importa: "NOTOK" é a mensagem genérica da Etherscan para QUALQUER erro (inclusive
# rate limit), então a causa específica vem do campo `result` e é testada primeiro.
_API_ERROR_PATTERNS = (
    # Rede fora do plano da chave (ex.: Etherscan grátis não cobre BSC/Base/OP/AVAX desde
    # 2025) ou cota diária esgotada: não adianta repetir — trocar de fonte.
    ("plan", ("free api access is not supported", "upgrade your api plan",
              "unsupported chainid", "chain not supported", "free api limit reached")),
    ("rate_limit", ("max rate limit", "rate limit", "too many requests")),
    ("auth", ("invalid api key", "missing api key", "missing/invalid api key",
              "api key not valid", "no api key")),
)


def _classify_api_error(*texts):
    """Classifica a falha em 'auth' | 'rate_limit' | 'other' para a mensagem ao perito."""
    blob = " ".join(t for t in texts if t).lower()
    for kind, needles in _API_ERROR_PATTERNS:
        if any(n in blob for n in needles):
            return kind
    return "other"


def _api_error(resp):
    """Mensagem de erro se a resposta for falha real de consulta; None se for resposta válida."""
    if isinstance(resp, dict):
        if resp.get("error_api"):
            return str(resp["error_api"])
        if resp.get("error_fatal"):
            return str(resp["error_fatal"])
    return None


# Falhas passageiras (lentidão, queda de conexão, 429/5xx) ganham novas tentativas com
# espera crescente antes de virar "consulta falhou" — um timeout isolado do servidor
# não pode derrubar a verificação de uma rede inteira.
_HTTP_RETRY_WAITS = (2, 4)          # segundos antes da 2ª e da 3ª tentativa
_HTTP_RETRY_STATUS = {429, 500, 502, 503, 504}


def _get_with_retry(url, params=None, headers=None, timeout=20):
    last_exc = None
    for attempt in range(len(_HTTP_RETRY_WAITS) + 1):
        if attempt:
            time.sleep(_HTTP_RETRY_WAITS[attempt - 1])
        try:
            response = requests.get(url, params=params, headers=headers, timeout=timeout)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last_exc = e
            continue
        if response.status_code in _HTTP_RETRY_STATUS and attempt < len(_HTTP_RETRY_WAITS):
            continue
        return response
    raise last_exc


def _fetch_data(url, params=None, api_key=None, headers=None):
    if params is None:
        params = {}
    if api_key and isinstance(api_key, str) and api_key.strip():
        if "trongrid.io" in url:
            headers = headers if headers is not None else {}
            headers["TRON-PRO-API-KEY"] = api_key.strip()
        else:  # Etherscan-like
            params["apikey"] = api_key.strip()
    try:
        response = _get_with_retry(url, params=params, headers=headers, timeout=20)
        response.raise_for_status()
        if response.status_code == 204:
            return {"message": "No Content from API."}
        data = response.json()
        if isinstance(data, dict) and data.get("status") == "0":
            message = str(data.get("message", "")).lower()
            detail = str(data.get("result", "")).lower()
            if any(s in message for s in ("no transactions found", "no records found", "zero balance",
                                          "no token transfers found", "no transfers found")):
                return {"status": "1", "result": data.get("result", "0")}
            # Falha REAL da API (chave ausente/inválida, rate limit, endereço inválido).
            # Devolver "sem resultados" aqui produziria um falso negativo silencioso —
            # o perito veria "carteira limpa" onde na verdade a consulta nem aconteceu.
            return {
                "error_api": str(data.get("result") or data.get("message") or "Falha na API"),
                "error_kind": _classify_api_error(message, detail),
            }
        if "trongrid.io" in url and isinstance(data, dict) and data.get("success") is False:
            return {"message": data.get("message", "Erro na API Tron.")}
        return data
    except requests.exceptions.RequestException as e:
        return {"error_fatal": f"Erro na requisição da API: {e}"}
    except json.JSONDecodeError:
        return {"error_fatal": "Resposta inválida da API (não é JSON)."}


# =============================================================================
# UTXO (Esplora / Blockchair)
# =============================================================================
ESPLORA_CONFIG = {
    "BTC": {
        "base_url": API_CONFIG["BTC"]["base_url"],
        "explorer_link": API_CONFIG["BTC"]["explorer_link_base"],
    },
    "BTC_MEMPOOL": {
        "base_url": "https://mempool.space/api",
        "explorer_link": "https://mempool.space/address/",
    },
    "LTC": {
        "base_url": "https://litecoinspace.org/api",
        "explorer_link": "https://litecoinspace.org/address/",
    },
}


def get_esplora_data(address, network):
    """Saldo/histórico UTXO via Esplora (Blockstream/litecoinspace)."""
    cfg = ESPLORA_CONFIG[network]
    summary_data = _fetch_data(f"{cfg['base_url']}/address/{address}")
    if isinstance(summary_data, dict) and summary_data.get("error_fatal"):
        return {"error_fatal": summary_data["error_fatal"]}

    chain_stats = summary_data.get("chain_stats", {})
    mempool_stats = summary_data.get("mempool_stats", {})
    funded = Decimal(chain_stats.get("funded_txo_sum", 0)) + Decimal(mempool_stats.get("funded_txo_sum", 0))
    spent = Decimal(chain_stats.get("spent_txo_sum", 0)) + Decimal(mempool_stats.get("spent_txo_sum", 0))
    tx_count = chain_stats.get("tx_count", 0) + mempool_stats.get("tx_count", 0)

    balance_satoshi_net = funded - spent
    balance_native = balance_satoshi_net / Decimal("100000000")

    balance_usd = Decimal(0)
    if balance_native > 0:
        coin_id = PRICE_API_CONFIG["ids_map"].get(network)
        prices = get_real_time_prices([coin_id]) if coin_id else {}
        if coin_id and coin_id in prices:
            balance_usd = balance_native * prices[coin_id]

    return {
        "network": network,
        "address": address,
        "balance_native": balance_native,
        "balances_tokens": [],
        "nfts": [],
        "balance_usd": balance_usd,
        "has_transactions": tx_count > 0,
        "has_real_balance": balance_satoshi_net > 0,
        "explorer_link": f"{cfg['explorer_link']}{address}",
        "balance_satoshi": balance_satoshi_net,
    }


def get_btc_data(address, api_key=None):
    """
    Saldo BTC com fallback encadeado: Blockstream.info -> mempool.space -> Blockchair.

    Cada fonte é tentada em ordem; se retornar error_fatal (fora do ar, rate limit,
    bloqueio de rede), passa para a próxima. Assim o perito nao fica sem dado BTC
    só porque um explorador esta indisponível ou bloqueado pelo firewall da delegacia.
    """
    # 1) Blockstream.info (atual)
    result = get_esplora_data(address, "BTC")
    if not isinstance(result, dict) or not result.get("error_fatal"):
        return result

    # 2) mempool.space (espelho da mesma familia Esplora, resposta compatível)
    result = get_esplora_data(address, "BTC_MEMPOOL")
    if not isinstance(result, dict) or not result.get("error_fatal"):
        return result

    # 3) Blockchair (estrutura diferente, adaptador proprio)
    result = get_blockchair_data(address, "BTC")
    if not isinstance(result, dict) or not result.get("error_fatal"):
        return result

    # Todas falharam: retorna o ultimo erro para o app avisar o perito
    return result


def get_blockchair_data(address, network):
    """Saldo/histórico de altcoins UTXO (LTC/DOGE/DASH/ZEC/BCH) via Blockchair."""
    chain = BLOCKCHAIR_CHAINS.get(network)
    if not chain:
        return {"error": "Rede Blockchair não suportada."}

    query_addr = address.split(":", 1)[1] if network == "BCH" and ":" in address else address
    url = f"https://api.blockchair.com/{chain}/dashboards/address/{query_addr}"
    data = _fetch_data(url)
    if isinstance(data, dict) and data.get("error_fatal"):
        return {"error_fatal": data["error_fatal"]}

    decim = BLOCKCHAIR_DECIMALS.get(network, 8)
    addr_block = (data.get("data", {}) or {}).get(query_addr, {}) if isinstance(data, dict) else {}
    info = addr_block.get("address", {}) if isinstance(addr_block, dict) else {}

    balance_base = Decimal(info.get("balance", 0) or 0)
    balance_native = balance_base / Decimal(10 ** decim)
    tx_count = info.get("transaction_count", 0) or 0

    balance_usd = Decimal(0)
    if balance_native > 0:
        coin_id = PRICE_API_CONFIG["ids_map"].get(network)
        prices = get_real_time_prices([coin_id]) if coin_id else {}
        if coin_id and coin_id in prices:
            balance_usd = balance_native * prices[coin_id]

    return {
        "network": network,
        "address": address,
        "balance_native": balance_native,
        "balances_tokens": [],
        "nfts": [],
        "balance_usd": balance_usd,
        "has_transactions": tx_count > 0,
        "has_real_balance": balance_native > 0,
        "explorer_link": f"https://blockchair.com/{chain}/address/{query_addr}",
    }


# =============================================================================
# EVM — descoberta genérica de ERC-20 + inventário de NFTs
# =============================================================================
def compute_erc721_holdings(events, address):
    """
    Posse líquida de ERC-721 a partir do histórico de transferências (ordem ASC por bloco).
    Para cada (contrato, tokenId), o dono atual é o destinatário da ÚLTIMA transferência.
    Retorna {contrato: {"name", "count", "standard"}} apenas dos ainda em posse do endereço.

    Função pura (recebe a lista de eventos) para ser testável offline.
    """
    addr = address.lower()
    owner = {}     # (contract, tokenId) -> dono atual
    names = {}     # contract -> nome da coleção
    for ev in events:
        c = (ev.get("contractAddress") or "").lower()
        if not c:
            continue
        tid = str(ev.get("tokenID", ev.get("tokenId", "")))
        names.setdefault(c, ev.get("tokenName") or c)
        owner[(c, tid)] = (ev.get("to") or "").lower()

    holdings = {}
    for (c, _tid), o in owner.items():
        if o == addr:
            h = holdings.setdefault(c, {"name": names.get(c, c), "count": 0, "standard": "ERC-721"})
            h["count"] += 1
    return holdings


def compute_erc1155_holdings(events, address):
    """
    Posse líquida de ERC-1155: soma quantidades recebidas menos enviadas por (contrato,
    tokenId); mantém os com saldo positivo. `count` = nº de tokenIds distintos em posse.
    Função pura para teste offline.
    """
    addr = address.lower()
    net = {}       # (contract, tokenId) -> quantidade líquida
    names = {}
    for ev in events:
        c = (ev.get("contractAddress") or "").lower()
        if not c:
            continue
        tid = str(ev.get("tokenID", ev.get("tokenId", "")))
        names.setdefault(c, ev.get("tokenName") or c)
        try:
            val = int(ev.get("tokenValue", ev.get("value", "0")) or "0")
        except (ValueError, TypeError):
            val = 0
        delta = 0
        if (ev.get("to") or "").lower() == addr:
            delta += val
        if (ev.get("from") or "").lower() == addr:
            delta -= val
        net[(c, tid)] = net.get((c, tid), 0) + delta

    holdings = {}
    for (c, _tid), qty in net.items():
        if qty > 0:
            h = holdings.setdefault(c, {"name": names.get(c, c), "count": 0, "standard": "ERC-1155"})
            h["count"] += 1
    return holdings


# Etherscan free tier: 3 req/s (era 5). Um endereço ativo faz dezenas de chamadas (saldo,
# histórico, um tokenbalance por contrato, NFTs) — sem espaçamento o rate limit estoura
# e, com a propagação de erro nova, isso abortaria endereços legítimos.
_ETHERSCAN_MIN_INTERVAL = 0.34
_last_evm_call_ts = 0.0


def _evm_call(base, action, address, chain_id, api_key, extra=None):
    global _last_evm_call_ts
    params = {"module": "account", "action": action, "address": address,
              "chainid": chain_id, "tag": "latest"}
    if extra:
        params.update(extra)

    resp = None
    for attempt in range(2):
        gap = time.time() - _last_evm_call_ts
        if gap < _ETHERSCAN_MIN_INTERVAL:
            time.sleep(_ETHERSCAN_MIN_INTERVAL - gap)
        _last_evm_call_ts = time.time()
        resp = _fetch_data(base, params=dict(params), api_key=api_key)
        # Rate limit vem como HTTP 200 + status "0": espera e repete uma vez.
        if attempt == 0 and isinstance(resp, dict) and resp.get("error_kind") == "rate_limit":
            time.sleep(1.5)
            continue
        break
    return resp


def _evm_result_list(resp):
    """Extrai a lista `result` de uma resposta Etherscan, ou [] se não houver."""
    if isinstance(resp, dict) and resp.get("status") == "1" and isinstance(resp.get("result"), list):
        return resp["result"]
    if isinstance(resp, dict) and isinstance(resp.get("result"), list):
        return resp["result"]
    return []


def _empty_evm_result(address, network, cfg):
    return {
        "network": network,
        "address": address,
        "balance_native": Decimal(0),
        "balances_tokens": [],
        "nfts": [],
        "balance_usd": Decimal(0),
        "has_transactions": False,
        "has_real_balance": False,
        "explorer_link": f"{cfg['explorer_link_base'][network]}{address}",
    }


def _evm_failure(address, network, cfg, message, kind=None):
    """
    Consulta EVM que NÃO pôde ser concluída (chave ausente/inválida, rate limit, rede fora).
    Marcada com `error_fatal` para que o app avise o perito — jamais silenciada como
    "endereço vazio", que num laudo equivale a afirmar que a carteira está limpa.
    """
    out = _empty_evm_result(address, network, cfg)
    out["error_fatal"] = f"{network}: {message}"
    out["error_kind"] = kind or "other"
    return out


def _resp_error_kind(resp):
    """Tipo da falha de uma resposta: o classificado pela API, ou 'network' (timeout/HTTP)."""
    if isinstance(resp, dict):
        if resp.get("error_kind"):
            return resp["error_kind"]
        if resp.get("error_fatal"):
            msg = str(resp["error_fatal"])
            return "blocked" if ("403" in msg or "não é JSON" in msg) else "network"
    return "other"


def _get_evm_data_explorer(address, network, base, chain_id, api_key=None):
    """
    Coleta forense completa de um endereço EVM num explorador compatível com a API da
    Etherscan (a própria Etherscan v2, Blockscout ou Routescan):
      1. Saldo nativo.
      2. ERC-20: contratos de alto valor conhecidos da rede (EVM_KNOWN_TOKENS, sempre
         consultados) + descoberta pelo histórico de transferências (símbolo/decimais vêm
         no próprio evento) + saldo atual por contrato (apenas não-zero).
      3. Inventário de NFTs (ERC-721 por posse líquida, ERC-1155 por quantidade líquida).
      4. Preço USD do nativo e dos tokens (por contrato) via CoinGecko cacheada.
    Otimização: se o endereço é totalmente vazio (sem saldo, sem transferências, sem tx),
    encerra cedo — a esmagadora maioria dos endereços derivados nunca foi usada.

    Falha de consulta NUNCA vira "endereço vazio": se saldo nativo, histórico de tokens ou
    txlist falharem (chave ausente/inválida, rate limit), o retorno traz `error_fatal` para
    o app avisar o perito. Falhas de um token/NFT isolado vão em `partial_errors`.
    """
    cfg = API_CONFIG["EVM_COMMON"]

    balance_native = Decimal(0)
    balances_tokens = []
    nfts = []
    has_transactions = False
    partial_errors = []   # falhas pontuais (um token/NFT) que não invalidam o resto

    # 1) Saldo nativo
    nb = _evm_call(base, "balance", address, chain_id, api_key)
    err = _api_error(nb)
    if err:
        return _evm_failure(address, network, cfg, err, _resp_error_kind(nb))
    if isinstance(nb, dict) and str(nb.get("status")) == "1":
        try:
            balance_native = Decimal(nb.get("result", "0")) / Decimal("1e18")
        except Exception:
            balance_native = Decimal(0)

    # 2) Histórico ERC-20 -> descobre contratos (símbolo/decimais no evento) e sinaliza atividade
    token_meta = {}  # contrato -> (símbolo, decimais)
    tt = _evm_call(base, "tokentx", address, chain_id, api_key,
                   extra={"sort": "desc", "page": 1, "offset": 2000})
    err = _api_error(tt)
    if err:
        return _evm_failure(address, network, cfg, err, _resp_error_kind(tt))
    for ev in _evm_result_list(tt):
        c = (ev.get("contractAddress") or "").lower()
        if not c:
            continue
        has_transactions = True
        if c not in token_meta:
            try:
                dec = int(ev.get("tokenDecimal") or 18)
            except (ValueError, TypeError):
                dec = 18
            token_meta[c] = (ev.get("tokenSymbol") or "?", dec)
        if len(token_meta) >= _MAX_TOKENS_PER_ADDRESS:
            break

    # 3) Confirma atividade nativa só se ainda não há sinal (pega carteiras com histórico ETH gasto)
    if not has_transactions and balance_native == 0:
        txl = _evm_call(base, "txlist", address, chain_id, api_key,
                        extra={"sort": "desc", "page": 1, "offset": 1})
        err = _api_error(txl)
        if err:
            return _evm_failure(address, network, cfg, err, _resp_error_kind(txl))
        if _evm_result_list(txl):
            has_transactions = True

    # Endereço nunca usado: encerra cedo (economiza chamadas de token/NFT).
    if balance_native == 0 and not token_meta and not has_transactions:
        return _empty_evm_result(address, network, cfg)

    # 4) Saldo atual dos tokens. Os contratos de alto valor conhecidos da rede entram
    #    SEMPRE (e primeiro): a descoberta por histórico tem janela de 2000 eventos e teto
    #    de 40 contratos, então uma carteira cheia de token-spam recente esconderia o USDT.
    to_check = dict(EVM_KNOWN_TOKENS.get(network, {}))
    for contract, meta in token_meta.items():
        to_check.setdefault(contract, meta)

    for contract, (symbol, decimals) in to_check.items():
        tb = _evm_call(base, "tokenbalance", address, chain_id, api_key,
                       extra={"contractaddress": contract})
        err = _api_error(tb)
        if err and _resp_error_kind(tb) in ("plan", "blocked"):
            # A fonte parou de atender a rede no meio da coleta (ex.: cota diária da
            # Etherscan esgotada): resultado incompleto — passa para a próxima fonte.
            return _evm_failure(address, network, cfg, err, _resp_error_kind(tb))
        if err:
            # Falha pontual: registra em vez de descartar o token como se fosse zero.
            partial_errors.append(f"{symbol} ({contract[:10]}...): {err}")
            continue
        if isinstance(tb, dict) and str(tb.get("status")) == "1":
            try:
                raw = Decimal(tb.get("result", "0"))
            except Exception:
                raw = Decimal(0)
            if raw > 0:
                amount = raw / (Decimal(10) ** decimals)
                balances_tokens.append({
                    "symbol": symbol, "amount": amount, "contract": contract,
                    "decimals": decimals, "usd": None,
                })

    # 5) Inventário de NFTs (só para endereços com atividade)
    raw_721 = _evm_call(base, "tokennfttx", address, chain_id, api_key,
                        extra={"sort": "asc", "page": 1, "offset": _NFT_PAGE_SIZE})
    raw_1155 = _evm_call(base, "token1155tx", address, chain_id, api_key,
                         extra={"sort": "asc", "page": 1, "offset": _NFT_PAGE_SIZE})
    for label, raw in (("ERC-721", raw_721), ("ERC-1155", raw_1155)):
        e = _api_error(raw)
        if e and _resp_error_kind(raw) in ("plan", "blocked"):
            return _evm_failure(address, network, cfg, e, _resp_error_kind(raw))
        if e:
            partial_errors.append(f"NFTs {label}: {e}")
    nft_events_721 = _evm_result_list(raw_721)
    nft_events_1155 = _evm_result_list(raw_1155)
    holdings = {}
    holdings.update(compute_erc721_holdings(nft_events_721, address))
    for c, h in compute_erc1155_holdings(nft_events_1155, address).items():
        holdings[c] = h
    for contract, h in holdings.items():
        nfts.append({"collection": h["name"], "contract": contract,
                     "count": h["count"], "standard": h["standard"]})

    # 6) Preços (nativo + tokens por contrato)
    total_usd = _evm_price(network, balance_native, balances_tokens)

    has_real_balance = balance_native > 0 or len(balances_tokens) > 0 or len(nfts) > 0
    return {
        "partial_errors": partial_errors,
        "network": network,
        "address": address,
        "balance_native": balance_native,
        "balances_tokens": balances_tokens,
        "nfts": nfts,
        "balance_usd": total_usd,
        "has_transactions": has_transactions,
        "explorer_link": f"{cfg['explorer_link_base'][network]}{address}",
        "has_real_balance": has_real_balance,
    }


def _evm_price(network, balance_native, balances_tokens):
    """Valor USD do nativo + tokens (preenche `usd` de cada token). CoinGecko cacheada."""
    native_id = PRICE_API_CONFIG["ids_map"].get(network, "ethereum")
    total_usd = Decimal(0)
    if balance_native > 0:
        p = get_real_time_prices([native_id]).get(native_id)
        if p:
            total_usd += balance_native * p
    if balances_tokens:
        platform = COINGECKO_PLATFORMS.get(network)
        contract_prices = get_token_prices_by_contract(
            platform, [t["contract"] for t in balances_tokens]) if platform else {}
        for t in balances_tokens:
            pr = contract_prices.get(t["contract"].lower())
            if pr is not None:
                t["usd"] = t["amount"] * pr
                total_usd += t["usd"]
    return total_usd


# -----------------------------------------------------------------------------
# Fontes EVM alternativas (grátis, sem chave)
# -----------------------------------------------------------------------------
# Desde 2025 o plano grátis da Etherscan v2 recusa várias redes ("Free API access is
# not supported for this chain"). Para não deixar a perícia sem resposta nessas redes:
#   1) exploradores grátis com a MESMA API da Etherscan (histórico, tokens e NFTs);
#   2) por último, nós RPC públicos: saldo nativo + tokens principais (EVM_KNOWN_TOKENS)
#      + contador de transações. Não descobrem tokens fora da lista nem NFTs — o perito
#      é avisado disso explicitamente.
# A chave da Etherscan NUNCA é enviada a essas fontes de terceiros.
EVM_ALT_EXPLORERS = {
    "OPTIMISM": [("Blockscout", "https://optimism.blockscout.com/api")],
    "SCROLL": [("Blockscout", "https://scroll.blockscout.com/api")],
    "AVAX": [("Routescan", "https://api.routescan.io/v2/network/mainnet/evm/43114/etherscan/api")],
    # Protegidos por Cloudflare: às vezes recusam requisições automatizadas -> caem no RPC.
    "BASE": [("Blockscout", "https://base.blockscout.com/api")],
    "GNOSIS": [("Blockscout", "https://gnosis.blockscout.com/api")],
}

EVM_PUBLIC_RPC = {
    "ETH": ["https://ethereum-rpc.publicnode.com", "https://eth.drpc.org"],
    "BSC": ["https://bsc-rpc.publicnode.com", "https://bsc-dataseed.bnbchain.org", "https://bsc.drpc.org"],
    "MATIC": ["https://polygon-bor-rpc.publicnode.com", "https://polygon.drpc.org"],
    "BASE": ["https://base-rpc.publicnode.com", "https://mainnet.base.org", "https://base.drpc.org"],
    "OPTIMISM": ["https://optimism-rpc.publicnode.com", "https://mainnet.optimism.io", "https://optimism.drpc.org"],
    "ARBITRUM": ["https://arbitrum-one-rpc.publicnode.com", "https://arbitrum.drpc.org"],
    "AVAX": ["https://avalanche-c-chain-rpc.publicnode.com", "https://api.avax.network/ext/bc/C/rpc"],
    "GNOSIS": ["https://gnosis-rpc.publicnode.com", "https://rpc.gnosischain.com", "https://gnosis.drpc.org"],
    "LINEA": ["https://linea-rpc.publicnode.com", "https://rpc.linea.build", "https://linea.drpc.org"],
    "SCROLL": ["https://scroll-rpc.publicnode.com", "https://rpc.scroll.io", "https://scroll.drpc.org"],
    # BLAST: nenhum nó público grátis respondeu em 12/2026 (todos exigem plano pago).
}

EVM_NATIVE_SYMBOL = {"ETH": "ETH", "BSC": "BNB", "MATIC": "POL", "AVAX": "AVAX", "GNOSIS": "xDAI"}

# Fontes que recusaram a rede de forma permanente nesta sessão (plano, bloqueio) — não
# se repete a tentativa a cada endereço. Chave: (rede, fonte, chave_api_usada).
_EVM_SOURCE_DOWN = {}

_EVM_FAIL_REASON = {
    "plan": "a Etherscan não cobre esta rede no plano grátis (ou a cota diária acabou)",
    "rate_limit": "o explorador recusou por excesso de consultas",
    "network": "o explorador não respondeu (lentidão ou queda)",
    "blocked": "o explorador bloqueou a consulta automatizada",
    "other": "o explorador recusou a consulta",
}


def _rpc_batch(urls, calls):
    """Envia um lote JSON-RPC ao 1º nó que responder. Retorna {id: resultado|None} ou levanta."""
    payload = [{"jsonrpc": "2.0", "id": i, "method": m, "params": p} for i, (m, p) in enumerate(calls)]
    last_err = None
    for url in urls:
        for attempt in range(2):
            try:
                r = requests.post(url, json=payload, timeout=15)
                if r.status_code in _HTTP_RETRY_STATUS and attempt == 0:
                    time.sleep(2)
                    continue
                r.raise_for_status()
                data = r.json()
                if not isinstance(data, list):
                    raise ValueError(str(data)[:120])
                out = {}
                for item in data:
                    out[item.get("id")] = item.get("result") if "error" not in item else None
                if out.get(0) is None:      # saldo nativo é obrigatório
                    raise ValueError("nó não devolveu o saldo")
                return out
            except (requests.exceptions.RequestException, ValueError) as e:
                last_err = e
                if attempt == 0 and isinstance(e, (requests.exceptions.Timeout,
                                                    requests.exceptions.ConnectionError)):
                    time.sleep(2)
                    continue
                break
    raise RuntimeError(f"nós públicos indisponíveis ({last_err})")


def _get_evm_data_rpc(address, network):
    """Modo mínimo por nó RPC público: saldo nativo, tokens principais e nº de transações."""
    cfg = API_CONFIG["EVM_COMMON"]
    known = list(EVM_KNOWN_TOKENS.get(network, {}).items())
    addr_word = address.lower().replace("0x", "").rjust(64, "0")
    calls = [("eth_getBalance", [address, "latest"]),
             ("eth_getTransactionCount", [address, "latest"])]
    for contract, _meta in known:
        calls.append(("eth_call", [{"to": contract, "data": "0x70a08231" + addr_word}, "latest"]))

    res = _rpc_batch(EVM_PUBLIC_RPC[network], calls)

    def _hex(v):
        try:
            return int(v, 16) if isinstance(v, str) and v not in ("0x", "") else 0
        except ValueError:
            return 0

    balance_native = Decimal(_hex(res.get(0))) / Decimal("1e18")
    nonce = _hex(res.get(1))
    balances_tokens, partial_errors = [], []
    for i, (contract, (symbol, decimals)) in enumerate(known, start=2):
        raw = res.get(i)
        if raw is None:
            partial_errors.append(f"{network}: saldo {symbol} não verificado (nó público falhou).")
            continue
        amount_raw = _hex(raw)
        if amount_raw > 0:
            balances_tokens.append({
                "symbol": symbol, "amount": Decimal(amount_raw) / (Decimal(10) ** decimals),
                "contract": contract, "decimals": decimals, "usd": None,
            })

    total_usd = _evm_price(network, balance_native, balances_tokens)
    has_real_balance = balance_native > 0 or len(balances_tokens) > 0
    return {
        "partial_errors": partial_errors,
        "network": network,
        "address": address,
        "balance_native": balance_native,
        "balances_tokens": balances_tokens,
        "nfts": [],
        "balance_usd": total_usd,
        "has_transactions": nonce > 0 or has_real_balance,
        "explorer_link": f"{cfg['explorer_link_base'][network]}{address}",
        "has_real_balance": has_real_balance,
    }


def get_evm_data(address, network, api_key=None):
    """
    Coleta EVM com fontes em cascata: Etherscan v2 (com a chave do usuário) ->
    exploradores grátis compatíveis -> nó RPC público (modo mínimo, com aviso).

    Chave ausente/inválida continua sendo erro: o usuário precisa corrigi-la.
    Nenhuma falha vira "endereço vazio": se todas as fontes falharem, volta `error_fatal`.
    """
    cfg = API_CONFIG["EVM_COMMON"]
    chain_id = cfg["chain_ids"][network]
    key_tag = (api_key or "").strip()
    prefix = f"{network}: "

    sources = [("Etherscan", cfg["base_url_v2_unified"], api_key)]
    sources += [(name, url, None) for name, url in EVM_ALT_EXPLORERS.get(network, [])]

    first_failure = None    # {"kind", "msg"} da 1ª fonte que falhou
    for name, url, key in sources:
        down_key = (network, name, key_tag if key else "")
        if down_key in _EVM_SOURCE_DOWN:
            first_failure = first_failure or _EVM_SOURCE_DOWN[down_key]
            continue
        result = _get_evm_data_explorer(address, network, url, chain_id, key)
        kind = result.pop("error_kind", None)
        if not result.get("error_fatal"):
            if first_failure:
                result["partial_errors"] = (result.get("partial_errors") or []) + [
                    f"{network}: {_EVM_FAIL_REASON.get(first_failure['kind'], _EVM_FAIL_REASON['other'])}; "
                    f"consulta feita pelo {name} (grátis)."]
            return result
        if kind == "auth" and name == "Etherscan":
            return result       # chave ausente/inválida: o usuário precisa corrigir
        msg = result["error_fatal"]
        failure = {"kind": kind or "other", "msg": msg[len(prefix):] if msg.startswith(prefix) else msg}
        if failure["kind"] in ("plan", "blocked"):
            _EVM_SOURCE_DOWN[down_key] = failure
        first_failure = first_failure or failure

    # Último recurso: nó público (sem histórico de tokens desconhecidos nem NFTs).
    if network in EVM_PUBLIC_RPC:
        try:
            result = _get_evm_data_rpc(address, network)
        except RuntimeError as e:
            return _evm_failure(address, network, cfg, f"{first_failure['msg']} | {e}")
        symbols = ", ".join(sorted({s for s, _ in EVM_KNOWN_TOKENS.get(network, {}).values()})) or "nenhum"
        native = EVM_NATIVE_SYMBOL.get(network, "ETH")
        motivo = _EVM_FAIL_REASON.get(first_failure["kind"], _EVM_FAIL_REASON["other"])
        result["partial_errors"].append(
            f"{network}: {motivo}. Consulta feita por nó público: verificados o saldo de "
            f"{native}, os tokens principais ({symbols}) e se houve transações. "
            f"Outros tokens e NFTs NÃO foram verificados nesta rede.")
        return result

    motivo = _EVM_FAIL_REASON.get(first_failure["kind"], _EVM_FAIL_REASON["other"])
    out = _evm_failure(address, network, cfg,
                       f"{motivo}, e não há fonte grátis alternativa para esta rede "
                       f"(resposta: {first_failure['msg']})")
    out.pop("error_kind", None)
    return out


# =============================================================================
# TRON — nativo (TronGrid) + TRC-20 genérico (TronScan, com fallback)
# =============================================================================
# Desliga o TronScan após a 1ª falha de autenticação na sessão (exige chave; 401 sem ela).
# Assim evitamos uma requisição perdida — e um aviso — por endereço Tron da varredura.
# _TRONSCAN_ENABLED vale para consultas SEM chave; uma chave recusada vai para
# _TRONSCAN_BAD_KEYS, e trocar a chave na interface volta a tentar sem reiniciar o app.
_TRONSCAN_ENABLED = True
_TRONSCAN_BAD_KEYS = set()


def _tronscan_get(path, params, api_key=None, timeout=12):
    """
    GET na API da TronScan com a chave no header TRON-PRO-API-KEY.
    Devolve o JSON (dict) ou None em qualquer falha. Erro de autenticação (401/403)
    desliga a TronScan para aquela chave (ou para "sem chave") no resto da sessão;
    falha transitória (timeout, 5xx, 429) não desliga — o próximo endereço tenta de novo.
    """
    global _TRONSCAN_ENABLED
    key = api_key.strip() if isinstance(api_key, str) else ""
    if key and key in _TRONSCAN_BAD_KEYS:
        return None
    if not key and not _TRONSCAN_ENABLED:
        return None
    headers = {"TRON-PRO-API-KEY": key} if key else None
    try:
        resp = requests.get(f"{API_CONFIG['TRX']['tronscan_url']}{path}", params=params,
                            headers=headers, timeout=timeout)
        if resp.status_code in (401, 403):
            if key:
                _TRONSCAN_BAD_KEYS.add(key)
                print(f"AVISO: TronScan recusou a chave informada (HTTP {resp.status_code}); "
                      "usando TronGrid como fonte principal.")
            else:
                _TRONSCAN_ENABLED = False
                print(f"AVISO: TronScan exige chave de API (HTTP {resp.status_code}); "
                      "usando TronGrid + TRC-20 conhecidos nesta sessão.")
            return None
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else None
    except Exception as e:
        print(f"AVISO: falha temporária na TronScan ({type(e).__name__}); tentando TronGrid.")
        return None


def _parse_tronscan_tokens(items):
    """Converte itens de token da TronScan em {symbol, amount, contract, decimals, usd} (só TRC-20 > 0)."""
    out = []
    for t in (items or []):
        if (t.get("tokenType") or "").lower() != "trc20":
            continue
        try:
            dec = int(t.get("tokenDecimal") or 6)
            raw = Decimal(str(t.get("balance", "0") or "0"))
        except Exception:
            continue
        amount = raw / (Decimal(10) ** dec)
        if amount <= 0:
            continue
        usd = None
        try:
            price = t.get("tokenPriceInUsd")
            if price:
                usd = amount * Decimal(str(price))
        except Exception:
            usd = None
        out.append({
            "symbol": t.get("tokenAbbr") or t.get("tokenName") or "?",
            "amount": amount,
            "contract": t.get("tokenId") or "",
            "decimals": dec,
            "usd": usd,
        })
    return out


def _get_tron_tokens(address, api_key=None):
    """
    Lista genérica de TRC-20 do endereço via TronScan (símbolo/decimais/quantidade/preço).
    Em falha devolve None para o chamador cair no fallback (TronGrid + mapa conhecido).
    hidden=1 mostra também saldos pequenos: numa perícia, "poeira" também é vestígio.
    """
    data = _tronscan_get("/api/account/tokens",
                         {"address": address, "start": 0, "limit": 200, "hidden": 1, "show": 0},
                         api_key)
    if data is None or not isinstance(data.get("data"), list):
        return None
    return _parse_tronscan_tokens(data["data"])


def _tron_known_tokens(raw_trc20):
    """Fallback: campo trc20 do TronGrid ({contrato: saldo bruto}) só para contratos conhecidos."""
    out = []
    for token_obj in raw_trc20 or []:
        for contract_addr, balance_str in token_obj.items():
            info = TRC20_KNOWN.get(contract_addr)
            if not info:
                continue  # sem decimais confiáveis: pula no fallback
            symbol, dec = info
            amount = Decimal(balance_str) / (Decimal(10) ** dec)
            if amount > 0:
                out.append({"symbol": symbol, "amount": amount,
                            "contract": contract_addr, "decimals": dec, "usd": None})
    return out


def _trongrid_ok(d):
    return (isinstance(d, dict) and "data" in d
            and not any(k in d for k in ("error_fatal", "error_api")))


def get_trx_data(address, api_key=None, tronscan_key=None):
    """
    TRON com redundância automática entre TronGrid (nó oficial) e TronScan (explorador):
      - saldo TRX e histórico: TronGrid primeiro; se falhar, TronScan (/api/accountv2);
      - lista de TRC-20: TronScan primeiro (completa, com símbolo e preço); se falhar,
        campo trc20 do TronGrid (só contratos conhecidos) ou os tokens do accountv2.
    Se as duas fontes falharem, devolve error_fatal: consulta que não aconteceu não é
    "carteira vazia".
    """
    config = API_CONFIG["TRX"]
    balance_trx = Decimal(0)
    balances_tokens = []
    partial_errors = []
    has_transactions = False

    # 1) Conta (saldo nativo + trc20 bruto) via TronGrid
    account_data = _fetch_data(f"{config['base_url']}/v1/accounts/{address}", api_key=api_key)
    grid_ok = _trongrid_ok(account_data)
    raw_trc20 = []
    scan_account = None
    if grid_ok:
        if account_data.get("data"):
            details = account_data["data"][0]
            balance_trx = Decimal(details.get("balance", 0)) / Decimal("1e6")
            raw_trc20 = details.get("trc20", []) or []
    else:
        # Reserva: TronScan accountv2 (saldo em sun + contagem de transações + tokens)
        scan_account = _tronscan_get("/api/accountv2", {"address": address}, tronscan_key)
        if scan_account is None:
            motivo = ""
            if isinstance(account_data, dict):
                motivo = account_data.get("error_fatal") or account_data.get("error_api") \
                    or account_data.get("message") or ""
            return {"error_fatal": "TRX: TronGrid e TronScan falharam; saldo não verificado"
                                   + (f" (TronGrid: {str(motivo)[:120]})" if motivo else "")}
        try:
            balance_trx = Decimal(str(scan_account.get("balanceStr")
                                      or scan_account.get("balance") or 0)) / Decimal("1e6")
        except Exception:
            balance_trx = Decimal(0)
        has_transactions = int(scan_account.get("totalTransactionCount") or 0) > 0
        partial_errors.append("TronGrid indisponível; saldo TRX obtido pela TronScan (reserva).")

    # 2) TRC-20: TronScan primeiro; fallback TronGrid (conhecidos) ou accountv2
    tron_tokens = _get_tron_tokens(address, tronscan_key)
    if tron_tokens is not None:
        balances_tokens = tron_tokens
    elif scan_account is not None:
        balances_tokens = _parse_tronscan_tokens(scan_account.get("withPriceTokens"))
    else:
        balances_tokens = _tron_known_tokens(raw_trc20)

    # 3) Histórico (só se a conta veio do TronGrid; o accountv2 já trouxe a contagem)
    if grid_ok:
        tx_data = _fetch_data(f"{config['base_url']}/v1/accounts/{address}/transactions",
                              params={"limit": 1}, api_key=api_key)
        if _trongrid_ok(tx_data):
            has_transactions = bool(tx_data.get("data"))
        else:
            scan_tx = _tronscan_get("/api/transaction",
                                    {"address": address, "start": 0, "limit": 1}, tronscan_key)
            if scan_tx is not None:
                has_transactions = int(scan_tx.get("total") or 0) > 0 or bool(scan_tx.get("data"))
            else:
                partial_errors.append("Histórico TRX não verificado (TronGrid e TronScan falharam).")

    # 4) USD: nativo + tokens (usa preço do TronScan quando veio; senão CoinGecko p/ símbolos conhecidos)
    total_usd = Decimal(0)
    trx_id = PRICE_API_CONFIG["ids_map"]["TRX"]
    if balance_trx > 0:
        p = get_real_time_prices([trx_id]).get(trx_id)
        if p:
            total_usd += balance_trx * p

    need_ids = []
    for t in balances_tokens:
        if t.get("usd") is None:
            pid = PRICE_API_CONFIG["ids_map"].get(t["symbol"])
            if pid:
                need_ids.append(pid)
    prices = get_real_time_prices(need_ids) if need_ids else {}
    for t in balances_tokens:
        if t.get("usd") is None:
            pid = PRICE_API_CONFIG["ids_map"].get(t["symbol"])
            if pid and pid in prices:
                t["usd"] = t["amount"] * prices[pid]
        if t.get("usd") is not None:
            total_usd += t["usd"]

    return {
        "network": "TRX",
        "address": address,
        "balance_native": balance_trx,
        "balances_tokens": balances_tokens,
        "nfts": [],
        "balance_usd": total_usd,
        "has_transactions": has_transactions,
        "explorer_link": f"{config['explorer_link_base']}{address}",
        "has_real_balance": (balance_trx > 0 or len(balances_tokens) > 0),
        "partial_errors": partial_errors,
    }


# =============================================================================
# SOLANA — nativo + SPL tokens/NFTs
# =============================================================================
def _solana_rpc(method, params):
    resp = requests.post(
        "https://api.mainnet-beta.solana.com",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Content-Type": "application/json"},
        timeout=12,
    )
    return resp.json()


def get_solana_data(address, api_key=None):
    """Saldo SOL + SPL tokens e NFTs (contas de token com decimais 0 e quantidade 1)."""
    try:
        balance_sol = Decimal(0)
        bal = _solana_rpc("getBalance", [address])
        if "result" in bal:
            balance_sol = Decimal(bal["result"]["value"]) / Decimal("1e9")

        balances_tokens = []
        nfts = []
        for program in (SPL_TOKEN_PROGRAM, SPL_TOKEN_2022_PROGRAM):
            resp = _solana_rpc("getTokenAccountsByOwner",
                               [address, {"programId": program}, {"encoding": "jsonParsed"}])
            for acc in (resp.get("result", {}) or {}).get("value", []):
                try:
                    info = acc["account"]["data"]["parsed"]["info"]
                    mint = info["mint"]
                    ta = info["tokenAmount"]
                    dec = int(ta.get("decimals", 0))
                    amount = Decimal(str(ta.get("uiAmountString") or ta.get("uiAmount") or "0"))
                except (KeyError, TypeError, ValueError):
                    continue
                if amount <= 0:
                    continue
                if dec == 0 and amount == 1:
                    # Heurística padrão para NFT SPL: fungível=0 decimais, oferta=1.
                    nfts.append({"collection": SPL_KNOWN.get(mint, (mint[:6] + "…", 0))[0],
                                 "contract": mint, "count": 1, "standard": "SPL-NFT"})
                else:
                    sym = SPL_KNOWN.get(mint, (mint[:4] + "…" + mint[-4:], dec))[0]
                    balances_tokens.append({"symbol": sym, "amount": amount, "contract": mint,
                                            "decimals": dec, "usd": None})

        # Preços: SOL nativo + tokens conhecidos (por símbolo) e por mint (CoinGecko solana platform)
        total_usd = Decimal(0)
        if balance_sol > 0:
            p = get_real_time_prices([PRICE_API_CONFIG["ids_map"]["SOL"]]).get(
                PRICE_API_CONFIG["ids_map"]["SOL"])
            if p:
                total_usd += balance_sol * p
        if balances_tokens:
            contract_prices = get_token_prices_by_contract(
                "solana", [t["contract"] for t in balances_tokens])
            for t in balances_tokens:
                pr = contract_prices.get(t["contract"].lower())
                if pr is None:
                    pid = PRICE_API_CONFIG["ids_map"].get(t["symbol"])
                    pr = get_real_time_prices([pid]).get(pid) if pid else None
                if pr is not None:
                    t["usd"] = t["amount"] * pr
                    total_usd += t["usd"]

        has_real = balance_sol > 0 or len(balances_tokens) > 0 or len(nfts) > 0
        return {
            "network": "SOL",
            "address": address,
            "balance_native": balance_sol,
            "balances_tokens": balances_tokens,
            "nfts": nfts,
            "balance_usd": total_usd,
            "has_transactions": has_real,
            "has_real_balance": has_real,
            "explorer_link": f"https://solscan.io/account/{address}",
        }
    except Exception as e:
        return {
            "network": "SOL", "address": address, "balance_native": Decimal(0),
            "balances_tokens": [], "nfts": [], "balance_usd": Decimal(0),
            "has_transactions": False, "has_real_balance": False,
            "explorer_link": f"https://solscan.io/account/{address}",
            "error_fatal": str(e),
        }


# =============================================================================
# ROTEADOR PRINCIPAL
# =============================================================================
def get_blockchain_data(address, network, api_key=None, tronscan_key=None):
    """Roteia a consulta para a função correta conforme a rede."""
    try:
        if network == "BTC":
            return get_btc_data(address, api_key)
        elif network in EVM_NETWORKS:
            return get_evm_data(address, network, api_key)
        elif network == "TRX":
            return get_trx_data(address, api_key, tronscan_key)
        elif network == "SOL":
            return get_solana_data(address, api_key)
        elif network == "LTC":
            return get_esplora_data(address, "LTC")
        elif network in BLOCKCHAIR_CHAINS:
            return get_blockchair_data(address, network)
        else:
            return {
                "balance_native": Decimal(0), "balances_tokens": [], "nfts": [],
                "balance_usd": Decimal(0), "has_transactions": False,
                "explorer_link": "#", "error": "Rede não suportada.",
            }
    except Exception as e:
        return {
            "balance_native": Decimal(0), "balances_tokens": [], "nfts": [],
            "balance_usd": Decimal(0), "has_transactions": False,
            "explorer_link": "#", "error_fatal": f"Erro interno: {str(e)}",
        }
