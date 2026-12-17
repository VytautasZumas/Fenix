import sys
import os
import multiprocessing

# Windows/PyInstaller: quando a recuperação de seed usa vários núcleos, cada processo-filho
# re-executa o programa. freeze_support() faz o filho rodar sua tarefa e encerrar AQUI,
# antes dos imports pesados e de abrir a janela do app — sem isso, o .exe abriria várias
# janelas. No processo principal (início normal) esta chamada não faz nada.
multiprocessing.freeze_support()

import webbrowser
import threading
import time
import traceback
from flask import Flask, render_template, request, jsonify, stream_with_context, Response
import json

# Importar módulos utilitários
from utils.wallet_derivation import derive_addresses
from utils.blockchain_api import get_blockchain_data

# Importar módulos Monero
from utils.monero_rpc import get_rpc_manager
from utils.monero_wallet import MoneroWallet, calculate_restore_height_from_date
from utils.monero_analyzer import MoneroWalletAnalyzer, analisar_seed_monero
import uuid

# Armazenamento de análises em andamento (Monero Forensic Tool)
analyses = {}
analyses_lock = threading.Lock()

# Carrega a lista de palavras DIRETAMENTE do arquivo local.
try:
    from utils.bip39_wordlist import WORD_LIST
    print("OK: Lista de palavras BIP39 carregada com sucesso do arquivo local 'utils/bip39_wordlist.py'.")
except ImportError:
    print("ERRO FATAL: Arquivo 'utils/bip39_wordlist.py' não encontrado. A função 1248 não irá funcionar.")
    WORD_LIST = []

# --- Configurações da Aplicação ---
# DEBUG desligado por padrão: o debugger do Werkzeug permite execução remota de código
# se a porta for exposta — inaceitável numa ferramenta forense. Ligue só em dev via
# FENIX_DEBUG=1. FLASK_PORT=0 faz o SO escolher uma porta livre de loopback.
DEBUG_MODE = os.environ.get('FENIX_DEBUG', '') == '1'
FLASK_PORT = int(os.environ.get('FENIX_PORT', '7654'))
FLASK_HOST = '127.0.0.1'

# --- Inicialização do Flask ---
app = Flask(__name__)

# --- Rotas da Aplicação ---
@app.route('/')
def index():
    """ Rota principal que renderiza a interface HTML. """
    return render_template('index.html')

@app.route('/monero')
def monero_page():
    """ Rota para a página dedicada do Monero (Nova Ferramenta Forense). """
    return render_template('monero_tool.html')


@app.route('/convert_1248_to_seed', methods=['POST'])
def convert_1248_to_seed():
    """ Converte os números do painel 1248 para uma seed phrase. """
    try:
        if not WORD_LIST:
             return jsonify({"error": "A lista de palavras BIP39 não está disponível no servidor."}), 500

        data = request.get_json()
        if not data:
            return jsonify({"error": "Requisição JSON inválida."}), 400

        word_data = data.get('word_data')
        if not isinstance(word_data, list) or len(word_data) not in [12, 24]:
            return jsonify({"error": f"Número inválido de palavras ({len(word_data)}). São necessárias 12 ou 24."}), 400
        
        seed_words = []
        for i, word_digits in enumerate(word_data):
            if not (isinstance(word_digits, list) and len(word_digits) == 4):
                 return jsonify({"error": f"Formato inválido para os dados da palavra #{i+1}."}), 400
            number_as_string = "".join(map(str, word_digits))
            try:
                word_number = int(number_as_string)
            except (ValueError, TypeError):
                 return jsonify({"error": f"Valor numérico inválido '{number_as_string}' para a palavra #{i+1}."}), 400

            # Retrieve base_start (default to 1 as per frontend default)
            base_start = data.get('base_start', 1)
            
            if base_start == 1:
                # Base 1: 1-2048 -> Subtract 1 to get index
                if not (1 <= word_number <= 2048):
                    return jsonify({"error": f"Modo Base 1: O número ({word_number}) deve estar entre 1 e 2048 (Palavra #{i+1})."}), 400
                word_index = word_number - 1
            else:
                # Base 0: 0-2047 -> Index is the number
                if not (0 <= word_number <= 2047):
                    return jsonify({"error": f"Modo Base 0: O número ({word_number}) deve estar entre 0 e 2047 (Palavra #{i+1})."}), 400
                word_index = word_number
            
            seed_words.append(WORD_LIST[word_index])
        
        final_seed_phrase = " ".join(seed_words)
        return jsonify({"success": True, "seed_phrase": final_seed_phrase})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": "Ocorreu um erro interno no servidor durante a conversão."}), 500


# Buscas canceladas pelo usuário (id gerado no navegador). O laço da varredura confere
# este conjunto antes de cada endereço e encerra o stream assim que o id aparece aqui.
_CANCELLED_SEARCHES = set()
_CANCELLED_LOCK = threading.Lock()


def _search_cancelled(search_id):
    if not search_id:
        return False
    with _CANCELLED_LOCK:
        return search_id in _CANCELLED_SEARCHES


@app.route('/cancel_search', methods=['POST'])
def cancel_search():
    data = request.get_json(silent=True) or {}
    search_id = str(data.get('search_id') or '').strip()
    if not search_id:
        return jsonify({"error": "search_id ausente."}), 400
    with _CANCELLED_LOCK:
        _CANCELLED_SEARCHES.add(search_id)
    return jsonify({"cancelled": True})


@app.route('/derive_and_check', methods=['POST'])
def derive_and_check():
    """ Rota para receber os dados da seed e STREAMAR o progresso e resultados. """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Requisição JSON inválida."}), 400

    def generate_results():
        try:
            seed_phrase = data.get('seed_phrase')
            passphrase = data.get('passphrase', '')
            selected_networks = data.get('selected_networks', [])
            account_indices_str = data.get('account_indices', '0')
            address_indices_str = data.get('address_indices', '0-10')
            bitcoin_address_types = data.get('bitcoin_address_types', [])
            api_keys = data.get('api_keys', {}) 
            change_types = data.get('change_types', [0])
            search_id = str(data.get('search_id') or '').strip()

            if not seed_phrase:
                yield json.dumps({"type": "error", "message": "Seed phrase é obrigatória."}) + "\n"
                return

            # Caminhos de carteiras comerciais (opcional): [{network, path, addr_type, wallet}]
            custom_paths = data.get('custom_paths') or None

            derived_wallets_full_list = derive_addresses(
                seed_phrase, passphrase, selected_networks,
                account_indices_str, address_indices_str,
                bitcoin_address_types, change_types,
                custom_paths=custom_paths
            )
            
            total_wallets = len(derived_wallets_full_list)
            # Informa o total inicial
            yield json.dumps({"type": "start", "total": total_wallets}) + "\n"

            # Envia a lista COMPLETA de carteiras geradas para fins de exportação (independente de saldo)
            yield json.dumps({
                "type": "all_derived_wallets", 
                "data": derived_wallets_full_list
            }) + "\n"
            
            # Falhas de consulta agregadas: a mesma causa (ex.: chave Etherscan ausente)
            # repete em centenas de enderecos — avisa uma vez e conta as ocorrencias.
            seen_warnings = {}

            for index, wallet_info in enumerate(derived_wallets_full_list):
                if _search_cancelled(search_id):
                    print(f"Busca cancelada pelo usuário após {index} de {total_wallets} endereço(s).")
                    yield json.dumps({"type": "cancelled", "current": index,
                                      "total": total_wallets}) + "\n"
                    return
                address = wallet_info['address']
                network = wallet_info['network']
                
                # Notifica progresso atual (antes da busca, para GUI ficar responsiva)
                yield json.dumps({
                    "type": "progress", 
                    "current": index + 1, 
                    "total": total_wallets,
                    "message": f"Consultando {network}: {address}..."
                }) + "\n"

                api_key_for_network = api_keys.get('tron') if network == "TRX" else api_keys.get('ethereum')
                blockchain_data = get_blockchain_data(address, network, api_key_for_network,
                                                      tronscan_key=api_keys.get('tronscan'))

                # Consulta que falhou NAO e endereco vazio: precisa aparecer para o perito,
                # senao o laudo registra "sem ativos" onde a busca nem chegou a acontecer.
                if blockchain_data:
                    problemas = []
                    if blockchain_data.get("error_fatal"):
                        problemas.append(str(blockchain_data["error_fatal"]))
                    problemas.extend(str(e) for e in (blockchain_data.get("partial_errors") or []))
                    for causa in problemas:
                        vistas = seen_warnings.get(causa, 0)
                        seen_warnings[causa] = vistas + 1
                        if vistas == 0:
                            yield json.dumps({
                                "type": "warning", "network": network, "message": causa
                            }) + "\n"

                if blockchain_data and not blockchain_data.get("error_fatal"):
                    if blockchain_data.get('has_real_balance', False) or blockchain_data.get('has_transactions', False):
                        result_item = {**wallet_info, **blockchain_data}
                        
                        # Converte Decimal para string para serialização JSON
                        result_item["balance_native"] = str(result_item.get('balance_native', '0'))

                        # Converte saldos de tokens (lista de dicts com Decimais)
                        tokens = result_item.get('balances_tokens', []) or []
                        result_item["balances_tokens"] = [
                            {
                                "symbol": t.get("symbol", "?"),
                                "amount": str(t.get("amount", "0")),
                                "usd": (str(t["usd"]) if t.get("usd") is not None else None),
                                "contract": t.get("contract", ""),
                            }
                            for t in tokens
                        ]
                        # NFTs (já serializáveis: strings/ints)
                        result_item["nfts"] = result_item.get("nfts", []) or []

                        result_item["balance_usd"] = str(result_item.get('balance_usd', '0'))
                        
                        if network == "BTC":
                            result_item["balance_satoshi"] = str(result_item.get('balance_satoshi', '0'))
                        
                        # Envia item encontrado IMEDIATAMENTE
                        yield json.dumps({"type": "found", "data": result_item}) + "\n"
                
                # Pequeno delay para evitar rate limits agressivos e dar suavidade à UI
                time.sleep(0.1) 
            
            # Finaliza
            yield json.dumps({
                "type": "completed",
                "warnings": [{"message": m, "count": c} for m, c in seen_warnings.items()],
            }) + "\n"

        except Exception as e:
            traceback.print_exc()
            yield json.dumps({"type": "error", "message": str(e)}) + "\n"
        finally:
            if search_id:
                with _CANCELLED_LOCK:
                    _CANCELLED_SEARCHES.discard(search_id)

    return Response(stream_with_context(generate_results()), mimetype='application/x-ndjson')

@app.route('/recover_seed', methods=['POST'])
def recover_seed_route():
    try:
        from utils.recovery import recover_missing_word
        if not WORD_LIST:
             return jsonify({"error": "Wordlist não carregada."}), 500

        data = request.get_json()
        words = data.get('words', [])
        unknown_pos = data.get('unknown_position', False)
        target_addr = data.get('filter_address', None)
        target_net = data.get('filter_network', None)
        
        # Clean empty filter strings
        if target_addr and not target_addr.strip(): target_addr = None
        if target_net and not target_net.strip(): target_net = None
        
        # Basic type check
        if not isinstance(words, list):
             return jsonify({"error": "Formato de dados inválido."}), 400

        candidates = recover_missing_word(
            words, WORD_LIST, 
            unknown_position=unknown_pos,
            target_address=target_addr,
            target_network=target_net
        )
        
        return jsonify({"success": True, "candidates": candidates, "count": len(candidates)})

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/recover_advanced', methods=['POST'])
def recover_advanced_route():
    """
    Modos síncronos leves da recuperação:
      - 'suggest' : sugere correções para palavras fora da wordlist.
    Os modos de busca (missing, missing_unknown, typo, permutation, passphrase) agora
    usam /recover_stream, que mostra progresso e permite cancelar.
    """
    try:
        from utils import recovery_advanced as ra
        if not WORD_LIST:
            return jsonify({"error": "Wordlist não carregada."}), 500

        data = request.get_json() or {}
        mode = data.get('mode')
        words = data.get('words', [])

        if mode == 'suggest':
            return jsonify({"success": True,
                            "suggestions": ra.suggest_word_corrections(words, WORD_LIST)})
        return jsonify({"error": f"Modo '{mode}' deve usar /recover_stream."}), 400

    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/recover_stream', methods=['POST'])
def recover_stream_route():
    """
    Recuperação de seed em streaming (NDJSON). Despacha por 'mode':
      - 'missing'          : 1-2 palavras faltantes (posições vazias ou '?')
      - 'missing_unknown'  : 1 palavra faltante em posição desconhecida (11 ou 23 palavras)
      - 'typo'             : corrige palavras fora da wordlist (erro de digitação/OCR)
      - 'permutation'      : ordem embaralhada (trava as certas em 'fixed_indices')
      - 'passphrase'       : dicionário/máscara à passphrase (exige endereço-alvo)
    Eventos: start, progress (checked/total/found/eta), result (candidate), done, error, cancelled.
    Cancelamento: envie o mesmo 'search_id' a /cancel_search.
    """
    from utils import recovery_advanced as ra
    data = request.get_json() or {}
    mode = data.get('mode')
    words = data.get('words', [])
    addr = (data.get('filter_address') or '').strip() or None
    net = (data.get('filter_network') or '').strip() or None
    search_id = str(data.get('search_id') or '').strip()

    # Detecta o idioma da seed pelas palavras conhecidas e usa a wordlist correspondente
    # (português, espanhol, etc.). O app carrega a lista em inglês; aqui trocamos quando
    # as palavras forem de outro idioma.
    active_wl, lang_label = WORD_LIST, "inglês"
    if WORD_LIST:
        try:
            if mode == 'passphrase':
                detect_src = (data.get('seed_phrase') or '').split()
            elif mode == 'mixed' and data.get('position_specs'):
                # No modo Misto as palavras vêm em position_specs (known/options/prefix).
                detect_src = []
                for s in data.get('position_specs') or []:
                    s = s or {}
                    if s.get('type') == 'known':
                        detect_src.append(s.get('word') or '')
                    elif s.get('type') == 'options':
                        detect_src.extend(s.get('words') or [])
            else:
                detect_src = words
            active_wl, lang_label = ra.detect_language(detect_src, WORD_LIST)
        except Exception:
            active_wl, lang_label = WORD_LIST, "inglês"

    def generate():
        import queue as _queue
        if not WORD_LIST:
            yield json.dumps({"type": "error", "message": "Wordlist não carregada."}) + "\n"
            return

        q = _queue.Queue(maxsize=1000)
        started = time.time()

        def on_progress(info):
            info = dict(info, type="progress")
            if info.get("total") and info.get("checked"):
                el = time.time() - started
                info["eta"] = round(el / info["checked"] * (info["total"] - info["checked"]), 1)
            info["elapsed"] = round(time.time() - started, 1)
            try:
                q.put(info, timeout=5)
            except Exception:
                pass

        def cancel_check():
            return _search_cancelled(search_id)

        def worker():
            try:
                if data.get('scheme') == 'electrum':
                    # Seeds Electrum: validação por prefixo de versão (sem checksum BIP39),
                    # palavras da lista inglesa. Cobre faltantes e erros de digitação.
                    src = words if mode != 'mixed' else [
                        (s.get('word') if (s or {}).get('type') == 'known' else '')
                        for s in (data.get('position_specs') or [])]
                    res = ra.recover_electrum(src, WORD_LIST, progress_callback=on_progress,
                                              cancel_check=cancel_check)
                elif mode == 'missing':
                    res = ra.recover_missing_words(words, active_wl, target_address=addr,
                                                   target_network=net, progress_callback=on_progress,
                                                   cancel_check=cancel_check)
                elif mode == 'missing_unknown':
                    res = ra.recover_missing_unknown(words, active_wl, target_address=addr,
                                                     target_network=net, progress_callback=on_progress,
                                                     cancel_check=cancel_check)
                elif mode == 'typo':
                    res = ra.recover_typos(words, active_wl, target_address=addr, target_network=net)
                elif mode == 'permutation':
                    res = ra.recover_permutation(words, active_wl, fixed_indices=data.get('fixed_indices'),
                                                 target_address=addr, target_network=net)
                elif mode == 'mixed':
                    res = ra.recover_mixed(words, active_wl, position_specs=data.get('position_specs'),
                                           target_address=addr, target_network=net,
                                           progress_callback=on_progress, cancel_check=cancel_check)
                elif mode == 'passphrase':
                    res = ra.recover_passphrase(data.get('seed_phrase', '').strip(), target_address=addr,
                                                target_network=net, passphrases=data.get('passphrases'),
                                                masks=data.get('masks'), progress_callback=on_progress,
                                                cancel_check=cancel_check)
                else:
                    q.put({"type": "error", "message": f"Modo desconhecido: {mode}"})
                    return
                q.put({"type": "_result", "data": res})
            except ValueError as e:
                q.put({"type": "error", "message": str(e)})
            except Exception as e:
                traceback.print_exc()
                q.put({"type": "error", "message": str(e)})
            finally:
                q.put({"type": "_end"})

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        yield json.dumps({"type": "start", "mode": mode}) + "\n"

        final = None
        while True:
            try:
                ev = q.get(timeout=1)
            except Exception:
                yield json.dumps({"type": "ping"}) + "\n"   # mantém a conexão viva
                continue
            if ev.get("type") == "_end":
                break
            if ev.get("type") == "_result":
                final = ev["data"]
                for cand in final.get("candidates", []):
                    yield json.dumps({"type": "result", "candidate": cand}) + "\n"
                continue
            yield json.dumps(ev) + "\n"

        if search_id:
            with _CANCELLED_LOCK:
                _CANCELLED_SEARCHES.discard(search_id)

        if final is not None:
            yield json.dumps({
                "type": "done",
                "total_found": final.get("total_found", len(final.get("candidates", []))),
                "shown": len(final.get("candidates", [])),
                "truncated": final.get("truncated", False),
                "checked": final.get("checked"),
                "cancelled": final.get("cancelled", False),
                "filtered": bool(addr),
                "language": lang_label,
                "scheme": final.get("scheme"),
                "elapsed": round(time.time() - started, 1),
            }) + "\n"

    return Response(stream_with_context(generate()), mimetype='application/x-ndjson')


@app.route('/decode_physical', methods=['POST'])
def decode_physical_route():
    """
    Decodifica backups físicos (JSON):
      - mode='prefixes': {words:['aban','abou',...]} -> palavras BIP39 completas
      - mode='numbers' : {numbers:[...], base_start:1} -> palavras (placa 1248)
    """
    try:
        from utils import decode_physical as dp
        data = request.get_json() or {}
        mode = data.get('mode')
        if mode == 'prefixes':
            return jsonify({"success": True, "result": dp.words_from_prefixes(data.get('words', []))})
        if mode == 'numbers':
            words = dp.words_from_numbers(data.get('numbers', []), data.get('base_start', 1))
            return jsonify({"success": True, "words": words, "seed_phrase": " ".join(words)})
        return jsonify({"error": f"Modo desconhecido: {mode}"}), 400
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/identify_seed', methods=['POST'])
def identify_seed_route():
    """
    Identifica o tipo de seed (BIP39, Electrum, Monero, SLIP39, Aezeed...).
    100% offline. A frase NÃO é gravada em log; a resposta traz só o SHA-256.
    JSON: {seed: "palavra palavra ..."}
    """
    try:
        from utils.seed_identifier import identify_seed
        data = request.get_json() or {}
        seed = (data.get('seed') or '').strip()
        if not seed:
            return jsonify({"error": "Informe a seed."}), 400
        if len(seed) > 2000:
            return jsonify({"error": "Texto longo demais para uma seed."}), 400
        return jsonify({"success": True, "result": identify_seed(seed)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/decode_image', methods=['POST'])
def decode_image_route():
    """
    Decodifica um QR code de uma imagem enviada (multipart 'image').
    A imagem é gravada em arquivo temporário e apagada em seguida (higiene forense).
    (O OCR de fotos de seed foi removido por baixa confiabilidade.)
    """
    import tempfile
    tmp_path = None
    try:
        from utils import decode_physical as dp
        if 'image' not in request.files:
            return jsonify({"error": "Nenhuma imagem enviada (campo 'image')."}), 400

        file = request.files['image']
        suffix = os.path.splitext(file.filename or '')[1] or '.png'
        fd, tmp_path = tempfile.mkstemp(suffix=suffix)
        os.close(fd)
        file.save(tmp_path)

        decoded = dp.decode_qr(tmp_path)
        return jsonify({"success": True, "decoded": decoded})

    except RuntimeError as e:
        return jsonify({"error": str(e)}), 501
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

@app.route('/save_export', methods=['POST'])
def save_export_route():
    """
    Grava um arquivo exportado (CSV/JSON) direto na pasta Downloads do usuário.

    Motivo: no app desktop (pywebview/WKWebView no macOS), baixar via Blob/`<a download>`
    faz a janela NAVEGAR para o conteúdo, substituindo o painel — o usuário fica travado.
    Aqui o backend grava o arquivo e o front só faz um fetch (sem navegação). Funciona
    igual em macOS e Windows, pois `Path.home()/'Downloads'` resolve nos dois.
    """
    try:
        from pathlib import Path
        data = request.get_json(silent=True) or {}
        content = data.get('content', '')
        # Sanitiza: só o nome do arquivo, sem componentes de caminho.
        filename = os.path.basename((data.get('filename') or 'export.csv').strip()) or 'export.csv'

        downloads = Path.home() / 'Downloads'
        if not downloads.is_dir():
            downloads = Path.home()  # fallback se a pasta Downloads não existir

        target = downloads / filename
        # Não sobrescreve: acrescenta " (1)", " (2)"... se já existir.
        stem, suffix = target.stem, target.suffix
        counter = 1
        while target.exists():
            target = downloads / f"{stem} ({counter}){suffix}"
            counter += 1

        target.write_text(content, encoding='utf-8')
        return jsonify({"success": True, "path": str(target), "filename": target.name})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/batch_check_balances', methods=['POST'])
def batch_check_balances_route():
    data = request.get_json()
    candidates = data.get('candidates', []) # List of candidate objects or strings
    # Chaves de API opcionais enviadas pelo cliente (antes vinham de um global inexistente).
    api_keys = data.get('api_keys', {}) or {}

    if not candidates:
        return jsonify({"error": "Lista de candidatos vazia"}), 400

    def generate_batch_results():
        total = len(candidates)
        yield json.dumps({"type": "start", "total": total}) + "\n"

        api_key_eth = api_keys.get('ethereum')
        api_key_tron = api_keys.get('tron')
        api_key_tronscan = api_keys.get('tronscan')

        for i, item in enumerate(candidates):
            phrase = item['phrase'] if isinstance(item, dict) else item
            
            # --- 1. Derive Addresses ---
            # Using simple single-address derivation for "Quick Check"
            # Import derivation logic locally if needed, or use a simplified helper
            # We will use recover_missing_word's import context or re-import bip_utils here
            try:
                from bip_utils import Bip39SeedGenerator, Bip44, Bip44Coins, Bip44Changes
                
                seed_bytes = Bip39SeedGenerator(phrase).Generate()
                
                # ETH Address
                bip_eth = Bip44.FromSeed(seed_bytes, Bip44Coins.ETHEREUM)
                addr_eth = bip_eth.Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT).AddressIndex(0).PublicKey().ToAddress()
                
                # TRX Address
                bip_trx = Bip44.FromSeed(seed_bytes, Bip44Coins.TRON)
                addr_trx = bip_trx.Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT).AddressIndex(0).PublicKey().ToAddress()
                
            except Exception as e:
                yield json.dumps({"type": "error", "message": f"Erro derivacao: {str(e)}"}) + "\n"
                continue

            # --- 2. Check Balances ---
            # We check ETH and TRX sequentially.
            
            found_assets = []
            
            # Check ETH
            data_eth = get_blockchain_data(addr_eth, "ETH", api_key_eth)
            if data_eth and data_eth.get('has_real_balance'):
                found_assets.append(f"ETH: {data_eth.get('balance_usd', '0')}")

            # Check TRX
            data_trx = get_blockchain_data(addr_trx, "TRX", api_key_tron, tronscan_key=api_key_tronscan)
            if data_trx and data_trx.get('has_real_balance'):
                found_assets.append(f"TRX: {data_trx.get('balance_usd', '0')}")
                
            # If we found something, or just to update status
            balance_msg = " + ".join(found_assets) if found_assets else "0.00"
            has_funds = len(found_assets) > 0
            
            yield json.dumps({
                "type": "update",
                "index": i,
                "phrase": phrase,
                "has_funds": has_funds,
                "balance_msg": balance_msg
            }) + "\n"
            
            # Message to update progress bar text
            yield json.dumps({
                "type": "progress",
                "current": i + 1,
                "total": total,
                "message": f"Verificando {i+1}/{total}..."
            }) + "\n"

    return Response(stream_with_context(generate_batch_results()), mimetype='application/x-ndjson')

# --- Monero Routes ---
@app.route('/monero/check_rpc_status', methods=['GET'])
def monero_check_rpc_status():
    """Check if Monero RPC is available and ready."""
    try:
        rpc = get_rpc_manager()
        status = rpc.get_status()
        
        # Try to detect binary
        try:
            binary_path = rpc.detect_binary_path()
            binary_found = True
        except Exception as e:
            binary_found = False
            binary_path = None
        
        return jsonify({
            "success": True,
            "status": "ready" if binary_found else "error",
            "rpc_running": status['rpc_running'],
            "binary_found": binary_found,
            "binary_path": str(binary_path) if binary_path else None,
            "wallet_dir": status['wallet_dir']
        })
        
    except Exception as e:
        return jsonify({
            "success": False,
            "status": "error",
            "message": str(e)
        }), 500


@app.route('/monero/restore_and_check', methods=['POST'])
def monero_restore_and_check():
    """
    Restore Monero wallet and stream balance checking progress.
    Supports both standard seed and Polyseed, view-only and full access.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Invalid JSON request"}), 400
    
    def generate_monero_results():
        try:
            # Extract parameters
            seed_phrase = data.get('seed_phrase', '').strip()
            # We ignore other params for now as forensic script is one-shot for Account 0
            # If date is provided, we use it for restore height
            creation_date = data.get('creation_date')
            restore_height = 0
            
            if not seed_phrase:
                yield json.dumps({"type": "error", "message": "Seed phrase is required"}) + "\n"
                return

            yield json.dumps({"type": "start", "message": "Initializing analysis..."}) + "\n"
            
            # Helper to calculate height
            if creation_date:
                try:
                    restore_height = calculate_restore_height_from_date(creation_date)
                    yield json.dumps({"type": "progress", "message": f"Calculated restore height: {restore_height}"}) + "\n"
                except:
                    pass

            # Import robust forensic tool
            from utils.monero_forensics import analyze_seed_monero
            
            # Callback to stream progress to frontend
            def progress_handler(m):
                # Handle both dict (new) and string (legacy)
                if isinstance(m, dict):
                    msg_content = m.get('message', '')
                    item = {
                        "type": "progress", 
                        "message": msg_content, 
                        "progress": m.get('progress', 0),
                        "status": m.get('status', ''),
                        "current_height": m.get('current_height', 0),
                        "target_height": m.get('target_height', 0)
                    }
                    # Include early_data if present (for showing keys before sync completes)
                    if 'early_data' in m:
                        item['early_data'] = m['early_data']
                else:
                    item = {"type": "progress", "message": str(m)}
                msg_queue.put(item)
            
            # BETTER APPROACH:
            # Since analyze_seed_monero is designed as a blocking function with callback,
            # and Flask needs a generator for streaming.
            # We will use a queue to bridge the callback and the generator.
            import queue
            import threading
            
            msg_queue = queue.Queue()
            
            def run_analysis():
                try:
                    report = analyze_seed_monero(
                        seed_phrase, 
                        restore_height=restore_height, 
                        progress_callback=progress_handler
                    )
                    # Support new report format
                    if isinstance(report.get("data"), dict):
                        # Flatten or prep for the streaming consumer which might expect something else
                        # The streaming consumer consumes 'report' (data)
                        pass
                        
                    msg_queue.put({"type": "report", "data": report})
                except Exception as e:
                    msg_queue.put({"type": "error", "message": str(e)})
                finally:
                    msg_queue.put(None) # Sentinel to end
            
            # Start analysis in separate thread
            t = threading.Thread(target=run_analysis)
            t.start()
            
            # Main generator loop consuming queue
            while True:
                item = msg_queue.get()
                if item is None:
                    break
                
                # Forward progress
                if item['type'] == 'progress':
                    yield json.dumps(item) + "\n"
                    # HACK: Intercept address from progress message to show it early
                    msg = item.get('message', '')
                    if "Wallet Restored. Address:" in msg:
                        try:
                            addr = msg.split("Address: ")[1].strip()
                            yield json.dumps({
                                "type": "found",
                                "data": {
                                    'account_index': 0,
                                    'address_index': 0,
                                    'address': addr,
                                    'balance_xmr': 0, # Placeholder
                                    'balance_atomic': 0,
                                    'network': 'XMR',
                                    'derivation_path': "m/44'/128'/0'/0/0"
                                }
                            }) + "\n"
                        except:
                            pass
                
                # Handle Final Report
                elif item['type'] == 'report':
                    report = item['data']
                    if report['status'] == 'success':
                        report_data = report['data']
                        
                        # Yield wallet loaded
                        yield json.dumps({
                            "type": "wallet_restored",
                            "data": {
                                "primary_address": report_data['primary_address'],
                                "wallet_name": "Monero Session"
                            }
                        }) + "\n"
                        
                        # Yield Balance/Address as "found" item
                        yield json.dumps({
                            "type": "found",
                            "data": {
                                'account_index': 0,
                                'address_index': 0,
                                'address': report_data['primary_address'],
                                'balance_xmr': report_data['balance_xmr'],
                                'balance_atomic': report_data['balance_atomic'],
                                'network': 'XMR',
                                'derivation_path': "m/44'/128'/0'/0/0"
                            }
                        }) + "\n"
                        
                        # Yield Summary
                        yield json.dumps({
                            "type": "completed",
                            "summary": {
                                "total_found": 1,
                                "total_balance_xmr": report_data['balance_xmr'],
                                "blocks_scanned": "Full Sync"
                            }
                        }) + "\n"
                    else:
                        yield json.dumps({"type": "error", "message": report.get('error', 'Unknown error')}) + "\n"
                
                elif item['type'] == 'error':
                    yield json.dumps(item) + "\n"

        except Exception as e:
            traceback.print_exc()
            yield json.dumps({"type": "error", "message": str(e)}) + "\n"
    
    return Response(stream_with_context(generate_monero_results()), mimetype='application/x-ndjson')


@app.route('/monero/cleanup', methods=['POST'])
def monero_cleanup():
    """Manually trigger Monero cleanup (files and processes)."""
    try:
        rpc = get_rpc_manager()
        report = rpc.cleanup_all(secure_delete=True)
        
        return jsonify({
            "success": True,
            "report": report,
            "message": "Cleanup completed successfully"
        })
        
    except Exception as e:
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500

# =============================================================================
# MONERO FORENSIC TOOL API
# =============================================================================

def run_analysis_task(analysis_id: str, seed: str, restore_height: int, selected_node: str = "", end_height: int = 0):
    """
    Executa a análise em background e atualiza o estado global.
    end_height > 0 limita a sincronização e as transações à janela temporal informada.
    """
    def status_callback(status):
        """Atualiza o status da análise."""
        with analyses_lock:
            if analysis_id in analyses:
                update_data = {
                    "status": status.get("stage") or status.get("status", "processing"),
                    "progress": status.get("progress", 0),
                    "message": status.get("message", ""),
                    "current_height": status.get("current_height", 0),
                    "target_height": status.get("target_height", 0)
                }
                # Include early_data if present (for showing keys before sync completes)
                if "early_data" in status:
                    update_data["early_data"] = status["early_data"]
                analyses[analysis_id].update(update_data)
    
    
    try:
        # Importar o analisador robusto (Forensics)
        from utils.monero_forensics import analyze_seed_monero
        
        # O analisador agora suporta status_callback
        result = analyze_seed_monero(
            seed_phrase=seed,
            restore_height=restore_height,
            progress_callback=status_callback,
            daemon_address=selected_node if selected_node else None,
            end_height=end_height
        )
        
        with analyses_lock:
            if analysis_id in analyses:
                analyses[analysis_id].update({
                    "status": "completed",
                    "progress": 100,
                    "message": "Análise concluída!",
                    "result": result["data"], # Forensics returns {status, data, error}
                    "error": None
                })
                
    except Exception as e:
        with analyses_lock:
            if analysis_id in analyses:
                analyses[analysis_id].update({
                    "status": "error",
                    "progress": 0,
                    "message": str(e),
                    "result": None,
                    "error": str(e)
                })

@app.route('/api/test_nodes', methods=['GET'])
def test_monero_nodes():
    """
    Testa latência de todos os nós Monero configurados.
    Retorna lista ordenada por latência (mais rápido primeiro).
    """
    try:
        from utils.monero_rpc import MoneroRPCManager
        results = MoneroRPCManager.test_all_nodes(timeout=5)
        return jsonify({"nodes": results})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/analyze', methods=['POST'])
def start_monero_analysis():
    """
    Inicia uma análise de seed Monero (Async).
    """
    try:
        data = request.get_json()
        
        if not data:
            return jsonify({"error": "JSON body required"}), 400
        
        seed = data.get('seed', '').strip()
        restore_height = data.get('restore_height', 0)
        selected_node = data.get('node', '').strip()  # Optional: user-chosen node
        end_height = data.get('end_height', 0)         # Optional: fim da janela (altura)
        end_date = (data.get('end_date') or '').strip()  # Optional: fim da janela (data)

        # Validação básica
        if not seed:
            return jsonify({"error": "Seed é obrigatório"}), 400

        words = seed.split()
        if len(words) not in [16, 25]:
            return jsonify({
                "error": f"Seed deve ter 16 ou 25 palavras, recebeu {len(words)}"
            }), 400

        try:
            restore_height = int(restore_height)
            if restore_height < 0: restore_height = 0
        except:
            restore_height = 0

        # Altura final da janela: prioriza altura explícita; senão converte a data final.
        try:
            end_height = int(end_height)
            if end_height < 0:
                end_height = 0
        except:
            end_height = 0
        if not end_height and end_date:
            try:
                end_height = calculate_restore_height_from_date(end_date, is_end_date=True)
            except Exception:
                end_height = 0
        # Ignora janela inválida (fim <= início).
        if end_height and restore_height and end_height <= restore_height:
            return jsonify({"error": "A data/altura final deve ser posterior à inicial."}), 400

        # Criar ID único
        analysis_id = str(uuid.uuid4())
        
        # Inicializar estado
        with analyses_lock:
            analyses[analysis_id] = {
                "id": analysis_id,
                "status": "starting",
                "progress": 0,
                "message": "Iniciando análise...",
                "current_height": 0,
                "target_height": 0,
                "result": None,
                "error": None
            }
        
        # Executar em thread
        thread = threading.Thread(
            target=run_analysis_task,
            args=(analysis_id, seed, restore_height, selected_node, end_height),
            daemon=True
        )
        thread.start()
        
        return jsonify({
            "analysis_id": analysis_id,
            "status": "started"
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/status/<analysis_id>', methods=['GET'])
def get_monero_analysis_status(analysis_id):
    """
    Obtém o status de uma análise em andamento.
    """
    with analyses_lock:
        if analysis_id not in analyses:
            return jsonify({"error": "Análise não encontrada"}), 404
        
        return jsonify(analyses[analysis_id])


# --- Ponto de Entrada Principal ---
def _configure_frozen_paths():
    """Ajusta os diretórios de template/static quando empacotado com PyInstaller."""
    if getattr(sys, 'frozen', False):
        app.template_folder = os.path.join(sys._MEIPASS, 'templates')
        app.static_folder = os.path.join(sys._MEIPASS, 'static')


def _start_flask_server():
    """
    Sobe o Flask via servidor WSGI do werkzeug numa porta livre de loopback e
    devolve (servidor, url). Bindar em porta 0 deixa o SO escolher uma porta livre,
    evitando conflitos e não expondo uma porta fixa/previsível.
    """
    from werkzeug.serving import make_server
    # FENIX_PORT=0 (padrão recomendado) => porta efêmera escolhida pelo SO.
    requested_port = FLASK_PORT if os.environ.get('FENIX_PORT') else 0
    server = make_server(FLASK_HOST, requested_port, app, threaded=True)
    bound_port = server.server_port
    url = f"http://{FLASK_HOST}:{bound_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, url


def _run_desktop(url):
    """
    Abre a interface numa janela nativa (webview do SO) — sem navegador e sem
    expor porta à rede. Usa WKWebView no macOS, WebView2 no Windows, GTK/Qt no Linux.
    Retorna True se a janela foi aberta; False se não for possível — aí o chamador
    cai para o navegador local.

    No Windows o pywebview depende de componentes DO SISTEMA OPERACIONAL, que não
    cabem dentro do executável: o .NET Framework (via pythonnet/clr) e o runtime do
    WebView2. Em máquina sem .NET, com os DLLs bloqueados pelo Windows (Mark of the
    Web, após transferir por zip/rede) ou rodando a partir de unidade mapeada, a
    carga do CLR falha. Isso NUNCA pode derrubar a ferramenta: a perícia roda
    exatamente igual no navegador local, que existe em qualquer Windows.
    """
    # Escotilha de emergência: em máquina onde a janela nativa não funciona, o perito
    # pode forçar o modo navegador sem precisar de nenhuma alteração no executável.
    if os.environ.get('FENIX_NO_GUI', '') == '1':
        print("[INFO] FENIX_NO_GUI=1 — janela nativa desativada por opção do usuário.")
        return False

    try:
        import webview  # pywebview
    except Exception as e:
        print(f"[AVISO] pywebview indisponivel ({type(e).__name__}: {e}).")
        return False

    try:
        webview.create_window(
            "Fênix — Investigação de Carteiras",
            url,
            width=1280,
            height=900,
            min_size=(1000, 700),
        )
        # Encerra o processo (e dispara os atexit de limpeza) ao fechar a janela.
        webview.start()
        return True
    except Exception as e:
        print(f"[AVISO] Nao foi possivel abrir a janela nativa ({type(e).__name__}: {e}).")
        print("[AVISO] Causas comuns no Windows: .NET Framework ausente ou desatualizado,")
        print("        arquivos bloqueados pelo Windows (Mark of the Web) apos copia por")
        print("        zip/rede, ou execucao a partir de unidade de rede mapeada.")
        print("[AVISO] Nada disso impede a analise: seguindo no navegador local.")
        return False


if __name__ == '__main__':
    try:
        # Saída sem buffer. Num .exe congelado o stdout é redirecionado e as mensagens
        # de diagnóstico (por que a janela nativa não abriu, qual a URL do servidor)
        # ficariam presas no buffer justamente quando o perito mais precisa lê-las.
        for _stream in (sys.stdout, sys.stderr):
            try:
                _stream.reconfigure(line_buffering=True)
            except Exception:
                pass  # console=False: stdout pode ser None/não reconfigurável

        _configure_frozen_paths()

        if DEBUG_MODE:
            # Modo dev: recarga automática do Flask, sem janela desktop.
            print(f"[DEV] Fênix em http://{FLASK_HOST}:{FLASK_PORT} (debug)")
            app.run(host=FLASK_HOST, port=FLASK_PORT, debug=True)
        else:
            server, url = _start_flask_server()
            print(f"Servidor Fênix (loopback) em {url}")
            if not _run_desktop(url):
                # Fallback: janela nativa indisponível, abre no navegador local.
                print("[AVISO] Janela nativa indisponível — abrindo no navegador local.")
                print(f"[AVISO] Se o navegador não abrir sozinho, acesse: {url}")
                threading.Timer(1.0, lambda: webbrowser.open_new(url)).start()
                try:
                    while True:
                        time.sleep(3600)
                except KeyboardInterrupt:
                    pass

    except Exception as e:
        import traceback
        traceback.print_exc()
        print("\n[ERRO CRÍTICO] Ocorreu um erro ao iniciar a aplicação.")
        print(f"Detalhes: {e}")
        input("\nPressione ENTER para fechar...")