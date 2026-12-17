"""
Monero Wallet Forensics Analyzer for Fenix
Implements a robust 'One-Shot' lifecycle for investigating Monero seeds:
Setup -> Restore -> Sync -> Report -> Teardown

Supports both:
- Standard 25-word Monero seeds
- 16-word Polyseed (Cake Wallet, Stack Wallet, etc.)

As requested by Forensic Specialist requirements.
"""

import time
import json
import threading
from datetime import datetime
from .monero_rpc import MoneroRPCManager, get_rpc_manager

MONERO_ATOMIC_UNIT = 1e12


def _restore_polyseed_wallet(rpc, seed_phrase, wallet_name, restore_height, progress_callback):
    """
    Restore a wallet from a 16-word Polyseed.
    
    Polyseed requires special handling:
    1. Decode the seed using the polyseed library
    2. Extract spend_key and view_key
    3. Derive the public address
    4. Use generate_from_keys RPC method
    
    Args:
        rpc: MoneroRPCManager instance
        seed_phrase: 16-word Polyseed
        wallet_name: Name for the wallet file
        restore_height: Block height to start scanning
        progress_callback: Progress callback function
        
    Returns:
        dict: Keys extracted from Polyseed
    """
    _update_status(progress_callback, "restore", 12, "Detected Polyseed (16 words)...", 0, 0)
    
    try:
        from polyseed import Polyseed
    except ImportError:
        raise Exception(
            "Polyseed library not found. "
            "Install with: pip install git+https://github.com/DiosDelRayo/polyseed-python.git"
        )
    
    try:
        # Decode the Polyseed
        ps = Polyseed.decode(seed_phrase)
        
        # Extract keys using keygen(64) - first 32 bytes = spend, last 32 = view
        key_material = ps.keygen(64)
        spend_key = key_material[:32].hex()
        view_key = key_material[32:].hex()
        
        _update_status(progress_callback, "restore", 15, "Keys extracted from Polyseed...", 0, 0)
        
        # Get birthday timestamp embedded in seed
        birthday_timestamp = ps.get_birthday()
        
        # Calculate restore height from birthday if not provided
        effective_restore_height = restore_height
        if restore_height == 0:
            # Monero genesis: April 18, 2014
            genesis_timestamp = 1397818193
            seconds_diff = birthday_timestamp - genesis_timestamp
            # 120 seconds per block, minus safety margin
            effective_restore_height = max(0, int(seconds_diff / 120) - 5000)
            _update_status(progress_callback, "restore", 17, f"Calculated restore height: {effective_restore_height:,}", 0, 0)
        
        # Derive public address from keys
        try:
            from monero.ed25519 import public_from_secret_hex
            from monero import base58
            from monero.keccak import keccak_256
            
            # Derive public keys from private keys
            public_spend = public_from_secret_hex(spend_key)
            public_view = public_from_secret_hex(view_key)
            
            # Build the address (mainnet prefix = 18)
            prefix = bytes([18])
            pub_spend_bytes = bytes.fromhex(public_spend)
            pub_view_bytes = bytes.fromhex(public_view)
            
            data = prefix + pub_spend_bytes + pub_view_bytes
            
            # Calculate checksum
            checksum = keccak_256(data).digest()[:4]
            
            address_bytes = data + checksum
            
            # Encode in base58
            address = base58.encode(address_bytes.hex())
            
        except ImportError:
            raise Exception(
                "Monero library not found. "
                "Install with: pip install monero"
            )
        
        _update_status(progress_callback, "restore", 20, f"Address: {address[:16]}...", 0, 0)
        
        # Restore using generate_from_keys (required for Polyseed)
        rpc.rpc_call("generate_from_keys", {
            "filename": wallet_name,
            "address": address,
            "spendkey": spend_key,
            "viewkey": view_key,
            "password": "",
            "restore_height": effective_restore_height,
            "autosave_current": True
        })
        
        _update_status(progress_callback, "restore", 22, "Polyseed wallet restored!", 0, 0)
        
        return {
            "spend_key_private": spend_key,
            "view_key_private": view_key,
            "spend_key_public": public_spend,
            "view_key_public": public_view,
            "address": address,
            "effective_restore_height": effective_restore_height
        }
        
    except Exception as e:
        raise Exception(f"Error processing Polyseed: {str(e)}")


def _restore_standard_wallet(rpc, seed_phrase, wallet_name, restore_height, progress_callback):
    """
    Restore a wallet from a standard 25-word Monero seed.
    
    Args:
        rpc: MoneroRPCManager instance
        seed_phrase: 25-word standard seed
        wallet_name: Name for the wallet file
        restore_height: Block height to start scanning
        progress_callback: Progress callback function
        
    Returns:
        dict: Empty dict (keys will be queried later from RPC)
    """
    _update_status(progress_callback, "restore", 15, f"Restoring wallet (25 words) from height {restore_height:,}...", 0, 0)
    
    rpc.rpc_call("restore_deterministic_wallet", {
        "filename": wallet_name,
        "password": "",
        "seed": seed_phrase,
        "restore_height": restore_height,
        "language": "English",
        "autosave_current": True
    })
    
    return {}


def analyze_seed_monero(seed_phrase, restore_height=0, progress_callback=None, daemon_address=None, end_height=0):
    """
    Analyzes a Monero seed returning a full financial report.

    Args:
        seed_phrase (str): 25-word Monero seed or 16-word Polyseed
        restore_height (int): Block height to start scanning from (0 = genesis)
        progress_callback (callable): Function to receive status updates
        daemon_address (str): Optional remote node to prefer.
        end_height (int): Optional END of a known time window. When > 0 and below the
            chain tip, the sync target is capped at this height and the reported
            transactions are limited to the [restore_height, end_height] window —
            useful when the investigator knows the wallet's active period.

    Returns:
        dict: Full financial report including address, balance, and transactions.
    """
    
    # 1. Setup: Start RPC with random port
    rpc = MoneroRPCManager(auto_cleanup=True)
    
    report = {
        "status": "failed",
        "timestamp": datetime.now().isoformat(),
        "input_height": restore_height,
        "data": {}
    }
    
    # Store keys from Polyseed restoration (if applicable)
    polyseed_keys = {}
    
    try:
        _update_status(progress_callback, "setup", 5, "Initializing forensics environment...", 0, 0)
        
        # Start RPC server (finds free port automatically)
        if not rpc.start_rpc_server(daemon_address=daemon_address):
            raise Exception("Failed to start Monero RPC server")
            
        wallet_name = f"investigation_{int(time.time())}"
        
        _update_status(progress_callback, "restore", 10, f"Analyzing seed type...", 0, 0)
        
        # 2. Detect seed type and restore wallet accordingly
        words = seed_phrase.strip().split()
        
        if len(words) == 16:
            # Polyseed (16 words) - used by Cake Wallet, Stack Wallet, etc.
            polyseed_keys = _restore_polyseed_wallet(rpc, seed_phrase, wallet_name, restore_height, progress_callback)
            # Update restore_height if it was calculated from Polyseed birthday
            if polyseed_keys.get("effective_restore_height"):
                restore_height = polyseed_keys["effective_restore_height"]
        elif len(words) == 25:
            # Standard Monero seed (25 words)
            _restore_standard_wallet(rpc, seed_phrase, wallet_name, restore_height, progress_callback)
        else:
            raise Exception(f"Invalid seed: expected 16 or 25 words, got {len(words)}")
        
        rpc.current_wallet_file = wallet_name
        
        # 2.5 Immediate Feedback: Get Address AND Keys (before sync!)
        try:
             addr_res_preview = rpc.rpc_call("get_address", {"account_index": 0})
             preview_addr = addr_res_preview.get('addresses', [{}])[0].get('address', 'Unknown')
             report["data"]["primary_address"] = preview_addr
             
             # Get ALL keys immediately (before waiting for sync)
             spend_key_private = rpc.rpc_call("query_key", {"key_type": "spend_key"}).get("key", "")
             view_key_private = rpc.rpc_call("query_key", {"key_type": "view_key"}).get("key", "")
             
             # Derive public keys from private keys using Ed25519
             spend_key_public = ""
             view_key_public = ""
             try:
                 from nacl.bindings import crypto_scalarmult_ed25519_base_noclamp
                 import binascii
                 
                 if spend_key_private:
                     spend_secret = binascii.unhexlify(spend_key_private)
                     spend_pub = crypto_scalarmult_ed25519_base_noclamp(spend_secret)
                     spend_key_public = binascii.hexlify(spend_pub).decode()
                 
                 if view_key_private:
                     view_secret = binascii.unhexlify(view_key_private)
                     view_pub = crypto_scalarmult_ed25519_base_noclamp(view_secret)
                     view_key_public = binascii.hexlify(view_pub).decode()
             except ImportError:
                 # If nacl not available, extract from address (first 64 chars after network byte)
                 if preview_addr and len(preview_addr) > 95:
                     try:
                         import base58
                         decoded = base58.b58decode(preview_addr)
                         spend_key_public = decoded[1:33].hex()
                         view_key_public = decoded[33:65].hex()
                     except:
                         pass
             except Exception as e:
                 print(f"[FORENSICS] Could not derive public keys: {e}")
             
             report["data"]["spend_key"] = spend_key_private
             report["data"]["view_key"] = view_key_private
             
             # Send early data via progress callback (all 4 keys)
             if progress_callback:
                 progress_callback({
                     "status": "early_keys",
                     "progress": 22,
                     "message": f"🔐 Endereço e chaves obtidos!",
                     "current_height": 0,
                     "target_height": 0,
                     "early_data": {
                         "primary_address": preview_addr,
                         "spend_key_private": spend_key_private,
                         "view_key_private": view_key_private,
                         "spend_key_public": spend_key_public,
                         "view_key_public": view_key_public
                     }
                 })
             
             _update_status(progress_callback, "restore", 23, f"🔐 Endereço: {preview_addr[:12]}...{preview_addr[-8:]}", 0, 0)
        except Exception as e:
             print(f"[FORENSICS] Warning: Could not get early keys: {e}")
             pass
        
        # 3. Synchronization (Critical Step)
        _update_status(progress_callback, "sync", 25, f"Sincronizando a partir do bloco {restore_height:,}...", restore_height, 0)
        
        # Altura alvo. A altura obtida na validação do nó (current_node_height) é real;
        # se por algum motivo não houver, recorre a uma estimativa.
        daemon_height = rpc.get_daemon_height()
        is_real_height = bool(getattr(rpc, "current_node_height", 0))

        if daemon_height > 0 and is_real_height:
            print(f"[FORENSICS] Altura da cadeia (nó verificado): {daemon_height:,}")
        elif daemon_height > 0:
            print(f"[FORENSICS] AVISO: usando altura ESTIMADA (nó não retornou altura real): {daemon_height:,}")
        else:
            print("[FORENSICS] AVISO: usando altura estimada (fallback)")
            daemon_height = 3_600_000  # Fallback

        # Alvo efetivo da sincronização: se uma altura final de janela foi informada
        # e está abaixo da ponta da cadeia, sincroniza apenas até ela (economiza tempo).
        effective_target = daemon_height
        if end_height and 0 < end_height < daemon_height:
            effective_target = end_height
            print(f"[FORENSICS] Janela temporal: alvo limitado a {effective_target:,} (fim), cadeia em {daemon_height:,}")

        blocks_to_scan = max(1, effective_target - restore_height)
        estimated_mins = blocks_to_scan / 720  # ~720 blocks/min on good connection
        _update_status(progress_callback, "sync", 26, f"📊 Altura alvo: {effective_target:,} | Blocos a escanear: {blocks_to_scan:,} (~{estimated_mins:.0f} min)", restore_height, effective_target)
        
        # O monero-wallet-rpc NÃO expõe progresso por bloco: 'refresh' é uma chamada
        # única e bloqueante e, enquanto ela roda, 'get_height' também fica bloqueado.
        # Por isso a barra antiga travava em 25%. Aqui rodamos 'refresh' numa thread de
        # fundo e movemos a barra por TEMPO decorrido (curva assintótica: sempre anda,
        # nunca finge concluir), repetindo o refresh caso a cadeia avance, com detecção
        # de estagnação e mensagens claras.
        synced_successfully = False
        wallet_height = 0
        ui_progress = 26
        # Estimativa conservadora (~400 blocos/s) só para modelar a curva de tempo;
        # a barra completa de fato quando o refresh retorna, independentemente disso.
        estimated_secs = max(15, blocks_to_scan / 400)
        sync_start = time.time()
        stall_count = 0
        MAX_REFRESH_ROUNDS = 40  # cada rodada = um refresh completo até o ponto atual

        for round_idx in range(MAX_REFRESH_ROUNDS):
            refresh_state = {"done": False, "error": None, "blocks_fetched": 0}

            def _bg_refresh(state=refresh_state):
                try:
                    res = rpc.rpc_call("refresh")
                    state["blocks_fetched"] = res.get("blocks_fetched", 0)
                except Exception as e:
                    state["error"] = str(e)
                finally:
                    state["done"] = True

            worker = threading.Thread(target=_bg_refresh, daemon=True)
            worker.start()

            # Enquanto o refresh trabalha, anima a barra por tempo decorrido.
            while not refresh_state["done"]:
                elapsed = time.time() - sync_start
                frac = elapsed / (elapsed + estimated_secs)  # -> 1 assintoticamente
                ui_progress = 26 + int(frac * 60)            # faixa 26%..86%
                mins, secs = int(elapsed // 60), int(elapsed % 60)
                tempo = f"{mins}m{secs:02d}s" if mins else f"{secs}s"
                _update_status(progress_callback, "sync", ui_progress,
                               f"\U0001f504 Sincronizando... {tempo} decorridos (alvo: bloco {effective_target:,})",
                               restore_height, effective_target)
                time.sleep(1.5)

            worker.join(timeout=5)

            # Erro no refresh (ex.: conexao caiu). Tenta novamente algumas vezes.
            if refresh_state["error"]:
                err_str = refresh_state["error"]
                stall_count += 1
                if stall_count >= 3:
                    err_msg = f"Falha de sincronizacao apos varias tentativas: {err_str[:80]}"
                    _update_status(progress_callback, "error", 0, err_msg, wallet_height, effective_target)
                    raise Exception(err_msg)
                _update_status(progress_callback, "sync", ui_progress,
                               f"\u26a0\ufe0f Reconectando ao no ({stall_count}/3)...",
                               restore_height, effective_target)
                time.sleep(3)
                continue

            # Refresh concluido: agora get_height responde (lock liberado).
            try:
                wallet_height = rpc.rpc_call("get_height").get("height", 0)
            except Exception:
                wallet_height = 0

            print(f"[FORENSICS] Rodada {round_idx+1}: refresh trouxe "
                  f"{refresh_state['blocks_fetched']} blocos, wallet em {wallet_height:,}")

            # Chegou ao alvo?
            if wallet_height >= effective_target - 5:
                synced_successfully = True
                break

            # Ultimo refresh nao trouxe blocos: carteira tao sincronizada quanto o no
            # consegue entregar.
            if refresh_state["blocks_fetched"] == 0:
                if wallet_height >= effective_target - 100:
                    synced_successfully = True
                    break
                stall_count += 1
                if stall_count >= 3:
                    print(f"[FORENSICS] Sync estagnou em {wallet_height:,} "
                          f"(alvo {effective_target:,}); prosseguindo com o que ha.")
                    synced_successfully = True
                    break
            else:
                stall_count = 0  # houve progresso; zera contador

        # Verificacao final
        if not synced_successfully:
            if wallet_height >= effective_target - 100:
                synced_successfully = True
            else:
                err_msg = f"Timeout na sincronizacao. Wallet: {wallet_height:,}, Alvo: {effective_target:,}"
                _update_status(progress_callback, "error", 0, err_msg, wallet_height, effective_target)
                raise Exception(err_msg)

        _update_status(progress_callback, "sync", 90,
                       f"\u2705 Sincronizacao concluida! Altura: {wallet_height:,}",
                       wallet_height, effective_target)
            
        # 4. Query Data
        _update_status(progress_callback, "analysis", 95, "📊 Extraindo dados financeiros...", wallet_height, daemon_height)
        
        # Get Address
        addr_res = rpc.rpc_call("get_address", {"account_index": 0})
        primary_address = addr_res['addresses'][0]['address']
        
        # Get Balance
        bal_res = rpc.rpc_call("get_balance", {"account_index": 0})
        balance_atomic = bal_res.get('balance', 0)
        unlocked_atomic = bal_res.get('unlocked_balance', 0)
        
        # Get Keys
        # For Polyseed, we already have the keys from the restoration process
        if polyseed_keys:
            keys = {
                'spend_key_private': polyseed_keys.get('spend_key_private', ''),
                'view_key_private': polyseed_keys.get('view_key_private', ''),
                'spend_key_public': polyseed_keys.get('spend_key_public', ''),
                'view_key_public': polyseed_keys.get('view_key_public', '')
            }
        else:
            # Standard seed - query keys from RPC
            keys = {}
            try:
                sk_res = rpc.rpc_call("query_key", {"key_type": "spend_key"})
                keys['spend_key_private'] = sk_res.get('key', '')
                
                vk_res = rpc.rpc_call("query_key", {"key_type": "view_key"})
                keys['view_key_private'] = vk_res.get('key', '')
                
                keys['spend_key_public'] = "Presente no Endereço"
                keys['view_key_public'] = "Presente no Endereço"
            except Exception as k_err:
                print(f"[WARN] Failed to get keys: {k_err}")
        
        # Get Transfers (History)
        transf_res = rpc.rpc_call("get_transfers", {
             "in": True, "out": True, "pending": True, "failed": True, "pool": True
        })
        
        transactions = []

        # Helper to parse tx list. Quando uma janela temporal foi informada, ignora
        # transações fora do intervalo [restore_height, end_height] (confirmadas).
        def parse_txs(tx_list, direction):
            if not tx_list: return
            for tx in tx_list:
                h = tx.get('height') or 0
                if end_height and h:  # 0/None => pendentes/pool: mantém
                    if h < restore_height or h > end_height:
                        continue
                transactions.append({
                    "txid": tx.get('txid'),
                    "valor_atomic": tx.get('amount'),
                    "valor_xmr": "{:.12f}".format(tx.get('amount') / MONERO_ATOMIC_UNIT),
                    "fee": tx.get('fee', 0),
                    "altura_bloco": tx.get('height'),
                    "timestamp": tx.get('timestamp'),
                    "data": datetime.fromtimestamp(tx.get('timestamp', 0)).strftime('%Y-%m-%d %H:%M:%S'),
                    "payment_id": tx.get('payment_id', ''),
                    "tipo": direction.lower(), # frontend expects 'in', 'out'
                    "confirmacoes": daemon_height - tx.get('height') if daemon_height > 0 else 0
                })

        parse_txs(transf_res.get('in', []), "IN")
        parse_txs(transf_res.get('out', []), "OUT")
        parse_txs(transf_res.get('pending', []), "PENDING")
        parse_txs(transf_res.get('failed', []), "FAILED")
        parse_txs(transf_res.get('pool', []), "POOL")
        
        # Sort by timestamp desc
        transactions.sort(key=lambda x: x['timestamp'] or 0, reverse=True)
        
        # Compile Report (Matching Frontend Schema)
        report["status"] = "success"
        report["data"] = {
            "endereco_principal": primary_address,
            "saldo": {
                "xmr": "{:.12f}".format(balance_atomic / MONERO_ATOMIC_UNIT),
                "atomico": balance_atomic
            },
            "saldo_desbloqueado": {
                "xmr": "{:.12f}".format(unlocked_atomic / MONERO_ATOMIC_UNIT),
                "atomico": unlocked_atomic
            },
            "total_transacoes": len(transactions),
            "transacoes": transactions,
            "chaves": keys,
            "altura_sync": wallet_height,
            "node_utilizado": rpc.current_node,
            "tempo_analise_segundos": 0,
            "data_analise": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }
        
        _update_status(progress_callback, "completed", 100, f"Analysis complete.", wallet_height, daemon_height)
        
    except Exception as e:
        import traceback
        print(f"[FORENSICS ERROR] Exception during analysis: {e}")
        traceback.print_exc()
        report["status"] = "error"
        report["error"] = str(e)
        _update_status(progress_callback, "error", 0, f"Error: {e}", 0, 0)
        
    finally:
        # 5. Teardown
        # _notify(progress_callback, "Cleaning up forensic environment...") 
        # Avoid notifying in teardown to prevent overwriting 'completed' status in UI
        rpc.cleanup_all()
        
    return report

def _retry_rpc_call(rpc, method, params=None, retries=3):
    """Helper to retry RPC calls on connection failure."""
    for attempt in range(retries):
        try:
            return rpc.rpc_call(method, params)
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(2)
                continue
            raise e

def _update_status(callback, stage, progress, message, current_height, target_height):
    """
    Helper for progress callbacks. 
    Handles both legacy (string) and new (dict) callback styles.
    """
    if not callback:
        print(f"[FORENSICS] {message}")
        return

    try:
        # Try to call with dict (New Style for Frontend)
        status_payload = {
            "stage": stage,
            "progress": progress,
            "message": message,
            "current_height": current_height,
            "target_height": target_height
        }
        
        # We need to detect what the callback accepts.
        # But python typing is loose. We'll try to pass the dict. 
        # If the consumer expects a string, we might issue.
        # Check if the callback name or doc suggests string.
        # Hack: Pass dict.
        callback(status_payload)
    except TypeError:
        # If passing dict fails (e.g. arguments mismatch), fallback to string
        try:
            callback(message)
        except:
            print(f"[FORENSICS-FAIL] {message}")
            pass
    except Exception as e:
        print(f"[FORENSICS-ERR] Callback failed: {e}")
