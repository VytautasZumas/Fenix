from bip_utils import (
    Bip39MnemonicValidator, Bip39SeedGenerator,
    Bip44, Bip44Coins, Bip44Changes,
    Bip49, Bip49Coins,
    Bip84, Bip84Coins,
    Bip86, Bip86Coins,
    Bip32Secp256k1, Bip32PathParser,
    Bip32KeyIndex,
    WifEncoder,
    Secp256k1PrivateKey, Secp256k1PublicKey
)
from bip_utils.addr import (
    EthAddrEncoder, TrxAddrEncoder, SolAddrEncoder,
    P2PKHAddrEncoder, P2SHAddrEncoder, P2WPKHAddrEncoder, P2TRAddrEncoder
)

def parse_range_input(input_str):
    """Parse a range input string (e.g., '0-5' or '1,3,5') into a list of integers)."""
    if not input_str:
        return []
    
    if ',' in input_str:
        return [int(x.strip()) for x in input_str.split(',') if x.strip().isdigit()]
    
    if '-' in input_str:
        parts = input_str.split('-')
        if len(parts) == 2 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
            return list(range(int(parts[0]), int(parts[1]) + 1))
    
    if input_str.strip().isdigit():
        return [int(input_str)]
    
    return []

def derive_custom_network(seed_bytes, account_idx, addr_idx, config, change_type):
    """Derive addresses for custom networks (BASE, OPTIMISM, ARBITRUM)."""
    try:
        if change_type != 0:
            return None

        path_template = config["path_template"]
        path = path_template.format(account=account_idx, address=addr_idx)
        
        bip32_ctx = Bip32Secp256k1.FromSeed(seed_bytes)
        bip32_ctx = bip32_ctx.DerivePath(path)
        
        private_key = bip32_ctx.PrivateKey().Raw().ToHex()
        public_key = bip32_ctx.PublicKey()
        
        secp_pub_key = Secp256k1PublicKey.FromBytes(public_key.RawCompressed().ToBytes())
        address = config["address_format"](secp_pub_key)
        
        return {
            "address": address,
            "derivation_path": path,
            "private_key": private_key
        }
    except Exception as e:
        print(f"Erro ao derivar endereço para rede personalizada: {str(e)}")
        return None

def derive_electrum(seed_phrase, passphrase, scheme, address_indices_str, change_types):
    """
    Deriva endereços Bitcoin de seeds Electrum (conferido com os vetores de teste do Electrum).
      electrum_standard: m/{change}/{i}, endereços P2PKH (1...)
      electrum_segwit  : m/0'/{change}/{i}, endereços P2WPKH (bc1q...)
      electrum_v1      : esquema antigo (antes de 2.0), P2PKH não comprimido, sem passphrase
    Só Bitcoin: o Electrum não gera endereços de outras redes.
    """
    from bip_utils import (ElectrumV1, ElectrumV1SeedGenerator,
                           ElectrumV2SeedGenerator, ElectrumV2Standard, ElectrumV2Segwit)
    from bip_utils import WifPubKeyModes

    address_indices = parse_range_input(address_indices_str) or [0]
    change_types = change_types or [0]
    wallets = []

    if scheme == "electrum_v1":
        wallet = ElectrumV1.FromSeed(ElectrumV1SeedGenerator(seed_phrase).Generate())
        addr_type, path_fmt = "P2PKH", "electrum-v1 {c}/{i}"
    else:
        seed_bytes = ElectrumV2SeedGenerator(seed_phrase).Generate(passphrase or "")
        if scheme == "electrum_segwit":
            wallet = ElectrumV2Segwit.FromSeed(seed_bytes)
            addr_type, path_fmt = "BECH32", "m/0'/{c}/{i}"
        else:
            wallet = ElectrumV2Standard.FromSeed(seed_bytes)
            addr_type, path_fmt = "P2PKH", "m/{c}/{i}"

    for change in change_types:
        for idx in address_indices:
            try:
                address = wallet.GetAddress(change, idx)
                priv = wallet.GetPrivateKey(change, idx)
                raw = priv.Raw().ToBytes()
                if scheme == "electrum_v1":
                    wif = WifEncoder.Encode(Secp256k1PrivateKey.FromBytes(raw), net_ver=b"\x80",
                                            pub_key_mode=WifPubKeyModes.UNCOMPRESSED)
                else:
                    wif = WifEncoder.Encode(Secp256k1PrivateKey.FromBytes(raw), net_ver=b"\x80")
                wallets.append({
                    "network": "BTC",
                    "address": address,
                    "derivation_path": path_fmt.format(c=change, i=idx),
                    "private_key": wif,
                    "address_type": addr_type,
                    "seed_scheme": scheme,
                })
            except Exception as e:
                print(f"Erro ao derivar Electrum ({scheme}) cadeia {change} índice {idx}: {e}")
    return wallets


# Codificação de endereço/chave para caminhos personalizados (secp256k1).
_UTXO_P2PKH = {  # rede: (versão P2PKH, versão WIF)
    "LTC": (b"\x30", b"\xb0"), "DOGE": (b"\x1e", b"\x9e"), "DASH": (b"\x4c", b"\xcc"),
}


def _expand(template, accounts, changes, indexes):
    """Gera os caminhos concretos de um template com {a}, {c} e {i}."""
    out = []
    for a in (accounts if "{a}" in template else [0]):
        for c in (changes if "{c}" in template else [0]):
            for i in (indexes if "{i}" in template else [0]):
                out.append(template.format(a=a, c=c, i=i))
    return out


def derive_custom_paths(seed_bytes, custom_paths, selected_networks,
                        account_indices_str, address_indices_str, change_types):
    """
    Deriva endereços a partir de caminhos explícitos (presets de carteiras comerciais).
    custom_paths: [{"network": "SOL", "path": "m/44'/501'/{i}'/0'", "addr_type": None,
                    "wallet": "Phantom"}, ...]
    {a}=conta, {c}=cadeia (change), {i}=índice. Só redes marcadas em selected_networks.
    """
    from bip_utils import Bip32Slip10Ed25519
    accounts = parse_range_input(account_indices_str) or [0]
    indexes = parse_range_input(address_indices_str) or [0]
    changes = change_types or [0]
    nets = set(selected_networks or [])
    secp_root = Bip32Secp256k1.FromSeed(seed_bytes)
    ed_root = None
    seen, wallets = set(), []

    for spec in custom_paths:
        network = spec.get("network")
        if nets and network not in nets:
            continue
        addr_type = spec.get("addr_type") or "N/A"
        wallet_name = spec.get("wallet", "")
        for path in _expand(spec.get("path", ""), accounts, changes, indexes):
            key = (network, path, addr_type)
            if key in seen:
                # mesmo caminho em duas carteiras: junta os nomes
                for w in wallets:
                    if (w["network"], w["derivation_path"], w["address_type"]) == key and wallet_name \
                            and wallet_name not in w.get("wallet", ""):
                        w["wallet"] = (w.get("wallet", "") + ", " + wallet_name).strip(", ")
                continue
            seen.add(key)
            try:
                if network == "SOL":
                    ed_root = ed_root or Bip32Slip10Ed25519.FromSeed(seed_bytes)
                    node = ed_root.DerivePath(path)
                    address = SolAddrEncoder.EncodeKey(node.PublicKey().KeyObject())
                    private_key = node.PrivateKey().Raw().ToHex()
                else:
                    node = secp_root.DerivePath(path)
                    pub = Secp256k1PublicKey.FromBytes(node.PublicKey().RawCompressed().ToBytes())
                    raw_priv = node.PrivateKey().Raw().ToBytes()
                    if network == "BTC":
                        address = NETWORK_CONFIGS["BTC"]["address_formats"][addr_type](pub)
                        private_key = WifEncoder.Encode(Secp256k1PrivateKey.FromBytes(raw_priv), net_ver=b"\x80")
                    elif network == "BCH":
                        from bip_utils import BchP2PKHAddrEncoder
                        address = BchP2PKHAddrEncoder.EncodeKey(pub.RawCompressed().ToBytes(),
                                                                hrp="bitcoincash", net_ver=b"\x00")
                        private_key = WifEncoder.Encode(Secp256k1PrivateKey.FromBytes(raw_priv), net_ver=b"\x80")
                    elif network == "ZEC":
                        address = P2PKHAddrEncoder.EncodeKey(pub.RawCompressed().ToBytes(), net_ver=b"\x1c\xb8")
                        private_key = WifEncoder.Encode(Secp256k1PrivateKey.FromBytes(raw_priv), net_ver=b"\x80")
                    elif network in _UTXO_P2PKH:
                        ver, wif_ver = _UTXO_P2PKH[network]
                        address = P2PKHAddrEncoder.EncodeKey(pub.RawCompressed().ToBytes(), net_ver=ver)
                        private_key = WifEncoder.Encode(Secp256k1PrivateKey.FromBytes(raw_priv), net_ver=wif_ver)
                    elif network in NETWORK_CONFIGS and "address_format" in NETWORK_CONFIGS[network]:
                        address = NETWORK_CONFIGS[network]["address_format"](pub)
                        private_key = raw_priv.hex()
                    else:
                        print(f"Aviso: rede {network} sem suporte em caminho personalizado. Pulando.")
                        break
                wallets.append({
                    "network": network,
                    "address": address,
                    "derivation_path": path,
                    "private_key": private_key,
                    "address_type": addr_type,
                    "wallet": wallet_name,
                })
            except Exception as e:
                print(f"Erro ao derivar {network} {path}: {e}")
    return wallets


# Mapeamento de redes
NETWORK_CONFIGS = {
    "BTC": {
        "coin_type": Bip44Coins.BITCOIN,
        "derivation_paths": {
            "P2PKH": {"purpose": 44, "coin_type": Bip44Coins.BITCOIN},
            "P2SH": {"purpose": 49, "coin_type": Bip49Coins.BITCOIN},
            "BECH32": {"purpose": 84, "coin_type": Bip84Coins.BITCOIN},
            "TAPROOT": {"purpose": 86, "coin_type": Bip86Coins.BITCOIN}
        },
        "address_formats": {
            "P2PKH": lambda pub_key: P2PKHAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes(), net_ver=b"\x00"),
            "P2SH": lambda pub_key: P2SHAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes(), net_ver=b"\x05"),
            "BECH32": lambda pub_key: P2WPKHAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes(), hrp="bc"),
            "TAPROOT": lambda pub_key: P2TRAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes(), hrp="bc")
        },
        "private_key_format": "WIF"
    },
    "ETH": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes())
    },
    "BSC": {
        "coin_type": Bip44Coins.BINANCE_SMART_CHAIN,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes())
    },
    "MATIC": {
        "coin_type": Bip44Coins.POLYGON,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes())
    },
    "TRX": {
        "coin_type": Bip44Coins.TRON,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: TrxAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes())
    },
    "BASE": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    "OPTIMISM": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    "ARBITRUM": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    # Novas redes EVM: mesmo endereço/chave que Ethereum (coin_type 60), difere só a chain.
    "AVAX": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    "GNOSIS": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    "LINEA": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    "SCROLL": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    "BLAST": {
        "coin_type": Bip44Coins.ETHEREUM,
        "private_key_format": "HEX",
        "address_format": lambda pub_key: EthAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    "SOL": {
        "coin_type": Bip44Coins.SOLANA,
        "private_key_format": "BASE58", # Solana common format
        "address_format": lambda pub_key: SolAddrEncoder.EncodeKey(pub_key.RawCompressed().ToBytes()),
    },
    # UTXO altcoins — endereço e WIF via encoders padrão do bip_utils.
    # Criminosos migram fundos para moedas menos monitoradas; cobri-las evita pontos cegos.
    "LTC":  {"coin_type": Bip44Coins.LITECOIN,     "private_key_format": "WIF"},
    "DOGE": {"coin_type": Bip44Coins.DOGECOIN,     "private_key_format": "WIF"},
    "DASH": {"coin_type": Bip44Coins.DASH,         "private_key_format": "WIF"},
    "BCH":  {"coin_type": Bip44Coins.BITCOIN_CASH, "private_key_format": "WIF"},
    "ZEC":  {"coin_type": Bip44Coins.ZCASH,        "private_key_format": "WIF"},
}

# Altcoins UTXO derivadas pelo caminho BIP44 padrão (endereço via ToAddress do coin).
UTXO_ALTCOINS = ["LTC", "DOGE", "DASH", "BCH", "ZEC"]

# INÍCIO DA ALTERAÇÃO
def derive_addresses(seed_phrase, passphrase, selected_networks,
                    account_indices_str, address_indices_str, bitcoin_address_types, change_types,
                    custom_paths=None):
# FIM DA ALTERAÇÃO
    # Detecta o esquema da seed (BIP39 em qualquer idioma, Electrum novo ou antigo).
    # Seeds Electrum não são BIP39: derivá-las como BIP39 daria endereços errados.
    from utils.seed_identifier import detect_derivation_scheme, normalize
    seed_phrase = " ".join(normalize(seed_phrase))
    scheme = detect_derivation_scheme(seed_phrase)
    if scheme and scheme.startswith("electrum"):
        return derive_electrum(seed_phrase, passphrase, scheme,
                               address_indices_str, change_types)
    if scheme not in ("bip39", "slip39"):
        words = seed_phrase.split()
        if len(words) not in [12, 15, 18, 21, 24]:
            raise ValueError("Seed phrase inválida. Deve conter 12, 15, 18, 21 ou 24 palavras. "
                             "Use 'Identificar Seed' para ver o tipo.")
        raise ValueError("Seed phrase inválida. Verifique a ortografia das palavras "
                         "ou use 'Identificar Seed' para ver o tipo.")

    # INÍCIO DA ALTERAÇÃO
    # Gera a semente usando a passphrase. Se a passphrase for uma string vazia, o resultado é o mesmo que sem ela.
    if scheme == "slip39":
        # Trezor Shamir: o master secret das shares é a seed BIP32 (passphrase decifra o segredo).
        from utils.seed_identifier import slip39_master_secret
        seed_bytes = slip39_master_secret(seed_phrase.split(), passphrase)
    else:
        seed_bytes = Bip39SeedGenerator(seed_phrase).Generate(passphrase)

    # Carteira comercial escolhida: deriva só os caminhos dela (inclui não-padrão,
    # ex.: Phantom m/44'/501'/i'/0', Ledger Live m/44'/60'/a'/0/0).
    if custom_paths:
        return derive_custom_paths(seed_bytes, custom_paths, selected_networks,
                                   account_indices_str, address_indices_str, change_types)
    # FIM DA ALTERAÇÃO
    
    all_derived_wallets = []

    account_indices = parse_range_input(account_indices_str)
    address_indices = parse_range_input(address_indices_str)

    if not account_indices:
        account_indices = [0]
    if not address_indices:
        address_indices = [0] 
    
    COIN_TYPE_MAP = {
        "BTC": 0,
        "ETH": 60,
        "BSC": 60,
        "MATIC": 60,
        "TRX": 195,
        "SOL": 501,
        "BASE": 60,
        "OPTIMISM": 60,
        "ARBITRUM": 60,
        "AVAX": 60,
        "GNOSIS": 60,
        "LINEA": 60,
        "SCROLL": 60,
        "BLAST": 60,
        "LTC": 2,
        "DOGE": 3,
        "DASH": 5,
        "ZEC": 133,
        "BCH": 145
    }

    for network in selected_networks:
        config = NETWORK_CONFIGS.get(network)
        if not config:
            print(f"Aviso: Configuração para rede {network} não encontrada. Pulando.")
            continue

        print(f"Derivando para rede: {network}")
        
        coin_type_num = COIN_TYPE_MAP.get(network, 60)

        for account_idx in account_indices:
            for change_type in change_types:
                if network == "BTC":
                    if not bitcoin_address_types:
                        print("Aviso: Nenhum tipo de endereço Bitcoin selecionado. Pulando BTC.")
                        continue

                    for btc_addr_type in bitcoin_address_types:
                        btc_der_config = config["derivation_paths"].get(btc_addr_type)
                        if not btc_der_config:
                            print(f"Aviso: Tipo de endereço BTC {btc_addr_type} não configurado. Pulando.")
                            continue

                        try:
                            
                            if btc_der_config["purpose"] == 44:
                                bip_obj = Bip44.FromSeed(seed_bytes, btc_der_config["coin_type"])
                                path_template = f"m/44'/{COIN_TYPE_MAP['BTC']}'/{account_idx}'/{change_type}/{{address}}"
                            elif btc_der_config["purpose"] == 49:
                                bip_obj = Bip49.FromSeed(seed_bytes, btc_der_config["coin_type"])
                                path_template = f"m/49'/{COIN_TYPE_MAP['BTC']}'/{account_idx}'/{change_type}/{{address}}"
                            elif btc_der_config["purpose"] == 84:
                                bip_obj = Bip84.FromSeed(seed_bytes, btc_der_config["coin_type"])
                                path_template = f"m/84'/{COIN_TYPE_MAP['BTC']}'/{account_idx}'/{change_type}/{{address}}"
                            elif btc_der_config["purpose"] == 86:
                                bip_obj = Bip86.FromSeed(seed_bytes, btc_der_config["coin_type"])
                                path_template = f"m/86'/{COIN_TYPE_MAP['BTC']}'/{account_idx}'/{change_type}/{{address}}"
                            else:
                                continue

                            account_node = bip_obj.Purpose().Coin().Account(account_idx)
                            
                            change_bip_enum = Bip44Changes.CHAIN_EXT if change_type == 0 else Bip44Changes.CHAIN_INT
                            change_node = account_node.Change(change_bip_enum)


                            for addr_idx in address_indices:
                                
                                address_node = change_node.AddressIndex(addr_idx)
                                private_key = address_node.PrivateKey().Raw().ToHex()
                                
                                if config["private_key_format"] == "WIF":
                                    priv_key_bytes = address_node.PrivateKey().Raw().ToBytes()
                                    priv_key = Secp256k1PrivateKey.FromBytes(priv_key_bytes)
                                    private_key = WifEncoder.Encode(priv_key, net_ver=b"\x80")

                                pub_key = address_node.PublicKey()
                                address = config["address_formats"][btc_addr_type](pub_key)
                                
                                derivation_path = path_template.format(address=addr_idx)

                                all_derived_wallets.append({
                                    "network": network,
                                    "address": address,
                                    "derivation_path": derivation_path,
                                    "private_key": private_key,
                                    "address_type": btc_addr_type
                                })
                            
                        except Exception as e:
                            print(f"Erro ao derivar endereço(s) para BTC {btc_addr_type} na conta {account_idx}, change {change_type}: {str(e)}")

                elif network == "SOL":
                     # Derivação Solana Standard (m/44'/501'/account'/change'/addr)
                    bip_obj = Bip44.FromSeed(seed_bytes, config["coin_type"])
                    
                    # Account Node
                    account_node = bip_obj.Purpose().Coin().Account(account_idx)
                    
                    # Change Node (0 = External/Normal)
                    change_bip_enum = Bip44Changes.CHAIN_EXT if change_type == 0 else Bip44Changes.CHAIN_INT
                    change_node = account_node.Change(change_bip_enum)

                    for addr_idx in address_indices:
                        addr_node = change_node.AddressIndex(addr_idx)
                        
                        private_key_obj = addr_node.PrivateKey()
                        public_key_obj = addr_node.PublicKey()
                        
                        private_key_hex = private_key_obj.Raw().ToHex()
                        # Solana usually uses Base58 for keys, but we store Hex for consistency or Base58 if preferred
                        # Let's verify what the user might expect. Hex is safe for internal.
                        
                        address = config["address_format"](public_key_obj)
                        
                        path = f"m/44'/{COIN_TYPE_MAP['SOL']}'/{account_idx}'/{change_type}'/{addr_idx}'" # Solana uses hardened path usually for account?
                        # bip_utils Bip44 for Solana:
                        # Standard path: m/44'/501'/account'/change'/address_index'
                        # NOTE: Solana Bip44 in bip_utils defaults to HARDENED for account?
                        # Actually Bip44 standard says account is hardened. bip_utils handles this.
                        # The ' path string above is just for display.
                        
                        all_derived_wallets.append({
                            "network": network,
                            "address": address,
                            "private_key": private_key_hex,
                            "public_key": public_key_obj.RawCompressed().ToHex(),
                            "derivation_path": path,
                            "balance_native": 0,
                            "balance_usd": 0,
                            "balances_tokens": {},
                            "address_type": "Standard"
                        })

                elif network in ["ETH", "BSC", "MATIC", "BASE", "OPTIMISM", "ARBITRUM",
                                 "AVAX", "GNOSIS", "LINEA", "SCROLL", "BLAST", "TRX"]:
                    try:
                        bip_obj = Bip44.FromSeed(seed_bytes, config["coin_type"])
                        account_node = bip_obj.Purpose().Coin().Account(account_idx)
                        
                        change_bip_enum = Bip44Changes.CHAIN_EXT if change_type == 0 else Bip44Changes.CHAIN_INT
                        change_node = account_node.Change(change_bip_enum)

                        for addr_idx in address_indices:
                            
                            address_node = change_node.AddressIndex(addr_idx)
                            private_key = address_node.PrivateKey().Raw().ToHex()
                            
                            pub_key = address_node.PublicKey()
                            address = config["address_format"](pub_key)
                            
                            derivation_path = f"m/44'/{coin_type_num}'/{account_idx}'/{change_type}/{addr_idx}"

                            all_derived_wallets.append({
                                "network": network,
                                "address": address,
                                "derivation_path": derivation_path,
                                "private_key": private_key,
                                "address_type": "N/A"
                            })

                    except Exception as e:
                        print(f"Erro ao derivar conta {account_idx} ou endereço para {network} na cadeia {change_type}: {str(e)}")

                elif network in UTXO_ALTCOINS:
                    try:
                        bip_obj = Bip44.FromSeed(seed_bytes, config["coin_type"])
                        change_bip_enum = Bip44Changes.CHAIN_EXT if change_type == 0 else Bip44Changes.CHAIN_INT
                        change_node = bip_obj.Purpose().Coin().Account(account_idx).Change(change_bip_enum)

                        for addr_idx in address_indices:
                            node = change_node.AddressIndex(addr_idx)
                            address = node.PublicKey().ToAddress()
                            private_key = node.PrivateKey().ToWif()
                            derivation_path = f"m/44'/{coin_type_num}'/{account_idx}'/{change_type}/{addr_idx}"

                            all_derived_wallets.append({
                                "network": network,
                                "address": address,
                                "derivation_path": derivation_path,
                                "private_key": private_key,
                                "address_type": "N/A"
                            })

                    except Exception as e:
                        print(f"Erro ao derivar {network} conta {account_idx} cadeia {change_type}: {str(e)}")

    return all_derived_wallets