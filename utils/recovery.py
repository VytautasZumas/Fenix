from bip_utils import (
    Bip39MnemonicValidator, Bip39SeedGenerator, 
    Bip44, Bip44Coins, Bip44Changes,
    Bip49, Bip49Coins,
    Bip84, Bip84Coins
)

def check_address_match(phrase, network_type, fragment):
    """
    Derives standard addresses (Account 0, Indices 0-19) for the given phrase and network
    and checks if 'fragment' is part of any of them.
    """
    try:
        seed_bytes = Bip39SeedGenerator(phrase).Generate()
        
        # Determine the correct Bip object based on network
        bip_obj = None
        
        if network_type == 'EVM': # Ethereum standard (m/44'/60'/0'/0/0)
            bip_obj = Bip44.FromSeed(seed_bytes, Bip44Coins.ETHEREUM)
        elif network_type == 'TRX': # Tron standard (m/44'/195'/0'/0/0)
            bip_obj = Bip44.FromSeed(seed_bytes, Bip44Coins.TRON)
        elif network_type == 'BTC_LEGACY': # P2PKH (m/44'/0'/0'/0/0)
            bip_obj = Bip44.FromSeed(seed_bytes, Bip44Coins.BITCOIN)
        elif network_type == 'BTC_SEGWIT': # P2SH (m/49'/0'/0'/0/0)
            bip_obj = Bip49.FromSeed(seed_bytes, Bip49Coins.BITCOIN)
        elif network_type == 'BTC_NATIVE': # Bech32 (m/84'/0'/0'/0/0)
            bip_obj = Bip84.FromSeed(seed_bytes, Bip84Coins.BITCOIN)
        else:
            return True # Unknown network type, ignore filter

        # Get Account 0 level object
        acc_obj = bip_obj.Purpose().Coin().Account(0)
        
        # Check standard external addresses (Indices 0 to 19)
        fragment_lower = fragment.lower()
        
        for i in range(20):
            address = acc_obj.Change(Bip44Changes.CHAIN_EXT).AddressIndex(i).PublicKey().ToAddress()
            if fragment_lower in address.lower():
                return True
                
        return False

    except Exception as e:
        print(f"Error checking address match: {e}")
        return False

def recover_missing_word(words, wordlist, unknown_position=False, target_address=None, target_network=None):
    """
    Recover a missing word in a BIP39 seed phrase.
    Supports filtering by partial address match.
    """
    try:
        if not wordlist:
            return []
        
        validator = Bip39MnemonicValidator()
        valid_candidates = []
        
        # Clean inputs
        clean_words = [w for w in words if w and w.strip()]
        count = len(clean_words)
        
        if count == 11:
            target_length = 12
        elif count == 23:
            target_length = 24
        elif count == 12 and not unknown_position:
             target_length = 12
        elif count == 24 and not unknown_position:
             target_length = 24
        else:
             if unknown_position:
                 raise ValueError(f"Para 'Posição Desconhecida', forneça exatamente 11 ou 23 palavras. Você enviou {count}.")

        def process_candidate(phrase, inserted, idx):
            # Inner helper to validate and filter
            if validator.IsValid(phrase):
                # Filter check
                if target_address and target_network:
                    if not check_address_match(phrase, target_network, target_address):
                        return # Skip if doesn't match
                
                valid_candidates.append({
                    "phrase": phrase,
                    "inserted_word": inserted,
                    "index": idx
                })

        if unknown_position:
            # Strategy: Iterate through positions 0 to N
            for pos in range(target_length): 
                for candidate_word in wordlist:
                    test_words = clean_words[:pos] + [candidate_word] + clean_words[pos:]
                    test_phrase = " ".join(test_words)
                    process_candidate(test_phrase, candidate_word, pos)
                        
        else:
            # Fixed position strategy
            missing_indices = [i for i, w in enumerate(words) if not w or w.strip() == ""]
            if len(missing_indices) != 1:
                 raise ValueError("Para 'Posição Fixa', deixe EXATAMENTE 1 campo vazio.")
            
            missing_idx = missing_indices[0]
            
            for candidate_word in wordlist:
                test_words = list(words)
                test_words[missing_idx] = candidate_word
                test_phrase = " ".join(test_words)
                process_candidate(test_phrase, candidate_word, missing_idx)

        # Deduplicate results based on phrase
        unique_results = {item['phrase']: item for item in valid_candidates}
        return list(unique_results.values())

    except Exception as e:
        print(f"Erro na recuperação: {e}")
        raise e
