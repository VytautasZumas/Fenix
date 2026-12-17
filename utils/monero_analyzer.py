#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Monero Forensic Investigation Tool
===================================
Script Python robusto para investigação forense de Monero (XMR).
Atua como wrapper que orquestra o binário oficial monero-wallet-rpc.

Função "One-Shot": SEED → RELATÓRIO FINANCEIRO

Autor: Ferramenta de Investigação Forense
Versão: 1.0.0
"""

import subprocess
import time
import os
import json
import tempfile
import shutil
import random
import signal
import atexit
from datetime import datetime
from typing import Optional, Dict, Any, List

try:
    import requests
except ImportError:
    raise ImportError("Dependência 'requests' não encontrada. Instale com: pip install requests")


# =============================================================================
# CONFIGURAÇÕES GLOBAIS
# =============================================================================

# Lista de nodes públicos Monero (mainnet) - ordenados por confiabilidade
# Updated 2026-02 - removed dead/unreliable nodes
PUBLIC_NODES = [
    "nodes.hashvault.pro:18081",        # HashVault Pool - muito estável
    "xmr-node.cakewallet.com:18081",    # Cake Wallet - rápido
    "node.community.rino.io:18081",     # RINO - confiável
    "node.sethforprivacy.com:18089",    # Seth For Privacy - confiável
    "node.monerodevs.org:18089",        # Monero Devs - confiável
    "p2pmd.xmrvsbeast.com:18081",       # XMRvsBeast - backup
]

# Número máximo de tentativas com nodes diferentes
MAX_NODE_RETRIES = 3

# Timeout padrão para requisições RPC (segundos)
RPC_TIMEOUT = 30

# Intervalo de polling para verificar sincronização (segundos)
SYNC_POLL_INTERVAL = 5

# Timeout máximo de sincronização (segundos) - 2 horas
MAX_SYNC_TIMEOUT = 7200


# =============================================================================
# FUNÇÕES AUXILIARES PARA DERIVAÇÃO DE CHAVES
# =============================================================================

def sc_reduce32(data: bytes) -> bytes:
    """
    Reduz um valor de 32 bytes módulo a ordem da curva l.
    Usado para derivação de chaves Monero.
    
    Args:
        data: 32 bytes de dados
        
    Returns:
        32 bytes reduzidos módulo l
    """
    # l = 2^252 + 27742317777372353535851937790883648493
    l = 2**252 + 27742317777372353535851937790883648493
    num = int.from_bytes(data, 'little')
    reduced = num % l
    return reduced.to_bytes(32, 'little')


def derive_view_key_from_spend_key(spend_key_hex: str) -> str:
    """
    Deriva a chave de visualização secreta a partir da chave de gasto secreta.
    Em Monero: view_key = H(spend_key) mod l
    
    Args:
        spend_key_hex: Chave de gasto em hexadecimal
        
    Returns:
        Chave de visualização em hexadecimal
    """
    try:
        from Crypto.Hash import keccak
        spend_key_bytes = bytes.fromhex(spend_key_hex)
        k = keccak.new(digest_bits=256)
        k.update(spend_key_bytes)
        hashed = k.digest()
        view_key = sc_reduce32(hashed)
        return view_key.hex()
    except ImportError:
        raise ImportError(
            "Biblioteca 'pycryptodome' não encontrada. "
            "Instale com: pip install pycryptodome"
        )


def derive_address_from_keys(spend_key_hex: str, view_key_hex: str, mainnet: bool = True) -> str:
    """
    Deriva o endereço público Monero a partir das chaves privadas.
    
    Args:
        spend_key_hex: Chave de gasto privada em hexadecimal
        view_key_hex: Chave de visualização privada em hexadecimal
        mainnet: Se True, usa prefixo mainnet (18), senão testnet (53)
        
    Returns:
        Endereço Monero (95 caracteres)
    """
    try:
        from monero.ed25519 import public_from_secret_hex
        from monero import base58
        from monero.keccak import keccak_256
        
        # Derivar chaves públicas a partir das privadas
        public_spend = public_from_secret_hex(spend_key_hex)
        public_view = public_from_secret_hex(view_key_hex)
        
        # Construir o endereço
        prefix = bytes([18]) if mainnet else bytes([53])  # 18 = mainnet, 53 = testnet
        pub_spend_bytes = bytes.fromhex(public_spend)
        pub_view_bytes = bytes.fromhex(public_view)
        
        data = prefix + pub_spend_bytes + pub_view_bytes
        
        # Calcular checksum
        checksum = keccak_256(data).digest()[:4]
        
        address_bytes = data + checksum
        
        # Codificar em base58
        address = base58.encode(address_bytes.hex())
        
        return address
        
    except ImportError:
        raise ImportError(
            "Biblioteca 'monero' não encontrada. "
            "Instale com: pip install monero"
        )


# =============================================================================
# CLASSE: MoneroRPCWrapper
# =============================================================================

class MoneroRPCWrapper:
    """
    Wrapper para comunicação JSON-RPC com o monero-wallet-rpc.
    Gerencia todas as chamadas RPC de forma simplificada.
    """
    
    def __init__(self, host: str = "127.0.0.1", port: int = 18083):
        """
        Inicializa o wrapper RPC.
        
        Args:
            host: Host do wallet-rpc (default: localhost)
            port: Porta do wallet-rpc
        """
        self.host = host
        self.port = port
        self.url = f"http://{host}:{port}/json_rpc"
        self.session = requests.Session()
    
    def _call(self, method: str, params: Optional[Dict] = None) -> Dict[str, Any]:
        """
        Executa uma chamada JSON-RPC.
        
        Args:
            method: Nome do método RPC
            params: Parâmetros do método (opcional)
            
        Returns:
            Resposta do RPC como dicionário
            
        Raises:
            Exception: Se a chamada falhar
        """
        payload = {
            "jsonrpc": "2.0",
            "id": "0",
            "method": method,
        }
        
        if params:
            payload["params"] = params
        
        try:
            response = self.session.post(
                self.url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=RPC_TIMEOUT
            )
            response.raise_for_status()
            result = response.json()
            
            if "error" in result:
                error = result["error"]
                raise Exception(f"RPC Error {error.get('code', 'N/A')}: {error.get('message', 'Unknown error')}")
            
            return result.get("result", {})
            
        except requests.exceptions.Timeout:
            raise Exception(f"Timeout na chamada RPC: {method}")
        except requests.exceptions.ConnectionError:
            raise Exception(f"Erro de conexão com wallet-rpc em {self.url}")
        except Exception as e:
            raise Exception(f"Erro na chamada RPC {method}: {str(e)}")
    
    def restore_deterministic_wallet(
        self,
        filename: str,
        seed: str,
        restore_height: int = 0,
        password: str = "",
        language: str = "English"
    ) -> Dict[str, Any]:
        """
        Restaura uma carteira determinística a partir da seed.
        
        Args:
            filename: Nome do arquivo da carteira
            seed: Frase mnemônica (25 palavras)
            restore_height: Altura do bloco para iniciar o scan
            password: Senha da carteira (opcional)
            language: Idioma da seed
            
        Returns:
            Informações da carteira restaurada
        """
        return self._call("restore_deterministic_wallet", {
            "filename": filename,
            "seed": seed,
            "restore_height": restore_height,
            "password": password,
            "language": language,
            "autosave_current": True
        })
    
    def generate_from_keys(
        self,
        filename: str,
        address: str = "",
        spendkey: str = "",
        viewkey: str = "",
        restore_height: int = 0,
        password: str = ""
    ) -> Dict[str, Any]:
        """
        Gera uma carteira a partir das chaves.
        Usado para restaurar carteiras Polyseed (16 palavras).
        
        Args:
            filename: Nome do arquivo da carteira
            address: Endereço da carteira (opcional, será derivado)
            spendkey: Chave de gasto privada (hex)
            viewkey: Chave de visualização privada (opcional, será derivada)
            restore_height: Altura do bloco para iniciar o scan
            password: Senha da carteira (opcional)
            
        Returns:
            Informações da carteira gerada
        """
        params = {
            "filename": filename,
            "restore_height": restore_height,
            "password": password,
            "autosave_current": True
        }
        
        if address:
            params["address"] = address
        if spendkey:
            params["spendkey"] = spendkey
        if viewkey:
            params["viewkey"] = viewkey
            
        return self._call("generate_from_keys", params)
    
    def query_key(self, key_type: str) -> Dict[str, Any]:
        """
        Consulta uma chave da carteira.
        
        Args:
            key_type: Tipo da chave ("spend_key", "view_key", "mnemonic")
            
        Returns:
            Dicionário com 'key' contendo a chave em hexadecimal
        """
        return self._call("query_key", {"key_type": key_type})
    
    def get_height(self) -> Dict[str, Any]:
        """
        Obtém a altura atual da carteira.
        
        Returns:
            Dicionário com 'height' (altura local)
        """
        return self._call("get_height")
    
    def get_address(self, account_index: int = 0) -> Dict[str, Any]:
        """
        Obtém endereços da carteira.
        
        Args:
            account_index: Índice da conta (default: 0)
            
        Returns:
            Dicionário com endereço principal e subendereços
        """
        return self._call("get_address", {"account_index": account_index})
    
    def get_balance(self, account_index: int = 0) -> Dict[str, Any]:
        """
        Obtém o saldo da carteira.
        
        Args:
            account_index: Índice da conta
            
        Returns:
            Dicionário com saldo total e desbloqueado
        """
        return self._call("get_balance", {
            "account_index": account_index,
            "all_accounts": True
        })
    
    def get_transfers(
        self,
        account_index: int = 0,
        in_: bool = True,
        out: bool = True,
        pending: bool = True,
        failed: bool = True,
        pool: bool = True
    ) -> Dict[str, Any]:
        """
        Obtém histórico de transações.
        
        Args:
            account_index: Índice da conta
            in_: Incluir transações recebidas
            out: Incluir transações enviadas
            pending: Incluir transações pendentes
            failed: Incluir transações falhadas
            pool: Incluir transações no mempool
            
        Returns:
            Dicionário com listas de transações por tipo
        """
        return self._call("get_transfers", {
            "account_index": account_index,
            "in": in_,
            "out": out,
            "pending": pending,
            "failed": failed,
            "pool": pool,
            "all_accounts": True,
            "subaddr_indices": []
        })
    
    def refresh(self) -> Dict[str, Any]:
        """
        Força atualização da carteira.
        
        Returns:
            Informações de refresh
        """
        return self._call("refresh")
    
    def close_wallet(self) -> Dict[str, Any]:
        """
        Fecha a carteira atual.
        
        Returns:
            Resultado da operação
        """
        return self._call("close_wallet")
    
    def stop_wallet(self) -> Dict[str, Any]:
        """
        Para o daemon wallet-rpc.
        
        Returns:
            Resultado da operação
        """
        return self._call("stop_wallet")


# =============================================================================
# CLASSE: MoneroWalletAnalyzer
# =============================================================================

import platform
from pathlib import Path

# ... existing code ...

class MoneroWalletAnalyzer:
    """
    Orquestra o processo completo de análise forense de uma seed Monero.
    Gerencia o ciclo de vida do monero-wallet-rpc e executa o pipeline.
    """
    
    def __init__(
        self,
        wallet_rpc_path: Optional[str] = None,
        daemon_address: Optional[str] = None,
        rpc_port: Optional[int] = None
    ):
        """
        Inicializa o analisador.
        
        Args:
            wallet_rpc_path: Caminho para o binário monero-wallet-rpc
            daemon_address: Endereço do node Monero (usa node público se None)
            rpc_port: Porta para o wallet-rpc (aleatória se None)
        """
        if wallet_rpc_path:
             self.wallet_rpc_path = wallet_rpc_path
        else:
             try:
                 self.wallet_rpc_path = str(self._detect_binary_path())
             except:
                 self.wallet_rpc_path = "monero-wallet-rpc"

        self.daemon_address = daemon_address or random.choice(PUBLIC_NODES)
        self.rpc_port = rpc_port or random.randint(18500, 18599)
        
        self.process: Optional[subprocess.Popen] = None
        self.rpc: Optional[MoneroRPCWrapper] = None
        self.temp_dir: Optional[str] = None
        self.wallet_name = "forensic_wallet"
        
        # Status de progresso
        self.status = {
            "stage": "idle",
            "progress": 0,
            "message": "Aguardando...",
            "current_height": 0,
            "target_height": 0
        }
        
        # Callback para atualização de status (usado pela API)
        self.status_callback = None
        
        # Chaves criptográficas (preenchidas durante restauração)
        self._keys = {}
        
        # Registrar cleanup no exit
        atexit.register(self.cleanup)
        atexit.register(self._cleanup_log_files)

    def _detect_binary_path(self) -> Path:
        """
        Detecta o caminho do binário monero-wallet-rpc.
        Suporta execução normal e PyInstaller (--onefile).
        """
        import sys
        
        system = platform.system().lower()
        binary_name = "monero-wallet-rpc.exe" if system == "windows" else "monero-wallet-rpc"
        
        # Verificar se está rodando congelado (PyInstaller)
        if getattr(sys, 'frozen', False):
            # No PyInstaller, sys._MEIPASS é a pasta temporária onde os arquivos são extraídos
            base_path = Path(sys._MEIPASS)
            # Tentar encontrar na raiz (se adicionado diretamente) ou em bins/monero/...
            candidates = [
                base_path / binary_name,
                base_path / "bins" / "monero" / ("windows" if system == "windows" else system) / binary_name
            ]
        else:
            # Modo script normal
            project_root = Path(__file__).parent.parent
            base_path = project_root
            candidates = [
                project_root / "bins" / "monero" / ("windows" if system == "windows" else system) / binary_name
            ]

        for path in candidates:
            if path.exists():
                return path
            
        return Path(binary_name) # Fallback para PATH do sistema
    
    def _cleanup_log_files(self):
        """Remove arquivos de log do monero-wallet-rpc do diretório do script."""
        try:
            import glob
            script_dir = os.path.dirname(os.path.abspath(__file__))
            log_pattern = os.path.join(script_dir, "monero-wallet-rpc.log*")
            for log_file in glob.glob(log_pattern):
                try:
                    os.remove(log_file)
                except:
                    pass
        except:
            pass
    
    def _update_status(self, stage: str, progress: int, message: str, 
                       current_height: int = 0, target_height: int = 0):
        """Atualiza o status interno e chama callback se definido."""
        self.status = {
            "stage": stage,
            "progress": progress,
            "message": message,
            "current_height": current_height,
            "target_height": target_height
        }
        if self.status_callback:
            self.status_callback(self.status)
    
    def _start_wallet_rpc(self) -> bool:
        """
        Inicia o processo monero-wallet-rpc em background.
        
        Returns:
            True se iniciado com sucesso
        """
        self._update_status("setup", 5, "Criando diretório temporário...")
        
        # Criar diretório temporário para arquivos da carteira
        self.temp_dir = tempfile.mkdtemp(prefix="monero_forensic_")
        
        self._update_status("setup", 10, f"Iniciando wallet-rpc na porta {self.rpc_port}...")
        
        # Construir comando (logs completamente desativados)
        cmd = [
            self.wallet_rpc_path,
            "--daemon-address", self.daemon_address,
            "--rpc-bind-port", str(self.rpc_port),
            "--rpc-bind-ip", "127.0.0.1",
            "--wallet-dir", self.temp_dir,
            "--disable-rpc-login",
            "--log-level", "0",
            "--log-file", "/dev/null",
            "--confirm-external-bind"
        ]
        
        try:
            # Iniciar processo em background (cwd=temp_dir, logs para /dev/null)
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=self.temp_dir,
                start_new_session=True
            )
            
            # Aguardar o RPC ficar disponível
            self._update_status("setup", 15, "Aguardando wallet-rpc inicializar...")
            
            self.rpc = MoneroRPCWrapper(port=self.rpc_port)
            
            max_attempts = 30
            for attempt in range(max_attempts):
                try:
                    # Verificar se o processo ainda está rodando
                    if self.process.poll() is not None:
                        stderr = self.process.stderr.read().decode() if self.process.stderr else ""
                        raise Exception(f"wallet-rpc encerrou inesperadamente: {stderr}")
                    
                    # Tentar uma chamada simples
                    self.rpc.get_height()
                    self._update_status("setup", 20, "wallet-rpc iniciado com sucesso!")
                    return True
                    
                except requests.exceptions.ConnectionError:
                    time.sleep(1)
                    continue
                except Exception as e:
                    if "No wallet file" in str(e):
                        # Esperado - ainda não há carteira aberta
                        return True
                    time.sleep(1)
                    continue
            
            raise Exception("Timeout aguardando wallet-rpc inicializar")
            
        except FileNotFoundError:
            raise Exception(
                f"Binário '{self.wallet_rpc_path}' não encontrado. "
                "Certifique-se de que o monero-wallet-rpc está instalado e no PATH."
            )
        except Exception as e:
            self.cleanup()
            raise
    
    def _restore_wallet(self, seed: str, restore_height: int) -> Dict[str, Any]:
        """
        Restaura a carteira a partir da seed.
        Suporta seeds de 25 palavras (padrão) e 16 palavras (Polyseed).
        
        Args:
            seed: Frase mnemônica (16 ou 25 palavras)
            restore_height: Altura inicial do scan (ignorado para Polyseed se 0)
            
        Returns:
            Informações da carteira restaurada
        """
        words = seed.strip().split()
        
        if len(words) == 16:
            # Polyseed (16 palavras) - usado por Cake Wallet, Stack Wallet, etc.
            return self._restore_polyseed_wallet(seed, restore_height)
        else:
            # Seed padrão Monero (25 palavras)
            return self._restore_standard_wallet(seed, restore_height)
    
    def _restore_polyseed_wallet(self, seed: str, restore_height: int) -> Dict[str, Any]:
        """
        Restaura uma carteira a partir de uma Polyseed (16 palavras).
        
        Args:
            seed: Frase mnemônica de 16 palavras
            restore_height: Altura inicial (se 0, usa a data embutida na seed)
            
        Returns:
            Informações da carteira restaurada
        """
        self._update_status("restore", 22, "Detectada Polyseed (16 palavras)...")
        
        try:
            from polyseed import Polyseed
        except ImportError:
            raise Exception(
                "Biblioteca 'polyseed' não encontrada. "
                "Instale com: pip install git+https://github.com/DiosDelRayo/polyseed-python.git"
            )
        
        try:
            # Decodificar a Polyseed
            ps = Polyseed.decode(seed)
            
            # Extrair chaves usando keygen(64) - primeiros 32 bytes = spend, últimos 32 = view
            key_material = ps.keygen(64)
            spend_key = key_material[:32].hex()
            view_key = key_material[32:].hex()
            
            # Guardar chaves para o relatório
            self._keys = {
                "spend_key_private": spend_key,
                "view_key_private": view_key
            }
            
            self._update_status("restore", 23, f"Chaves extraídas da Polyseed...")
            
            # Obter data de criação embutida na seed
            birthday_timestamp = ps.get_birthday()
            
            # Calcular altura de restauração a partir do birthday se não fornecida
            if restore_height == 0:
                # Monero genesis: April 18, 2014
                genesis_timestamp = 1397818193
                seconds_diff = birthday_timestamp - genesis_timestamp
                # 120 segundos por bloco, menos margem de segurança
                restore_height = max(0, int(seconds_diff / 120) - 5000)
                self._update_status("restore", 25, f"Altura calculada: {restore_height:,}")
            
            # Derivar o endereço público e chaves públicas
            from monero.ed25519 import public_from_secret_hex
            public_spend = public_from_secret_hex(spend_key)
            public_view = public_from_secret_hex(view_key)
            
            self._keys["spend_key_public"] = public_spend
            self._keys["view_key_public"] = public_view
            
            address = derive_address_from_keys(spend_key, view_key)
            self._update_status("restore", 27, f"Endereço: {address[:16]}...")
            
            # Restaurar usando generate_from_keys
            result = self.rpc.generate_from_keys(
                filename=self.wallet_name,
                address=address,
                spendkey=spend_key,
                viewkey=view_key,
                restore_height=restore_height
            )
            
            self._update_status("restore", 30, f"Carteira Polyseed restaurada!")
            
            return result
            
        except Exception as e:
            raise Exception(f"Erro ao processar Polyseed: {str(e)}")
    
    def _restore_standard_wallet(self, seed: str, restore_height: int) -> Dict[str, Any]:
        """
        Restaura uma carteira a partir da seed padrão de 25 palavras.
        
        Args:
            seed: Frase mnemônica de 25 palavras
            restore_height: Altura inicial do scan
            
        Returns:
            Informações da carteira restaurada
        """
        self._update_status("restore", 25, f"Restaurando carteira (25 palavras) da altura {restore_height:,}...")
        
        result = self.rpc.restore_deterministic_wallet(
            filename=self.wallet_name,
            seed=seed,
            restore_height=restore_height
        )
        
        address = result.get("address", "N/A")
        self._update_status("restore", 28, f"Extraindo chaves criptográficas...")
        
        # Extrair chaves da carteira restaurada
        try:
            spend_result = self.rpc.query_key("spend_key")
            view_result = self.rpc.query_key("view_key")
            
            spend_key = spend_result.get("key", "")
            view_key = view_result.get("key", "")
            
            # Derivar chaves públicas
            from monero.ed25519 import public_from_secret_hex
            public_spend = public_from_secret_hex(spend_key) if spend_key else ""
            public_view = public_from_secret_hex(view_key) if view_key else ""
            
            self._keys = {
                "spend_key_private": spend_key,
                "view_key_private": view_key,
                "spend_key_public": public_spend,
                "view_key_public": public_view
            }
        except Exception as e:
            # Se falhar, continuar sem as chaves
            self._update_status("restore", 29, f"Aviso: não foi possível extrair chaves: {str(e)[:30]}...")
        
        self._update_status("restore", 30, f"Carteira restaurada: {address[:12]}...")
        
        return result
    
    def _wait_for_sync(self, restore_height: int = 0) -> int:
        """
        Aguarda a sincronização completa da carteira.
        
        Args:
            restore_height: Altura inicial de restauração (para exibir progresso correto)
        
        Returns:
            Altura final sincronizada
        """
        # Obter altura alvo (altura atual da blockchain)
        try:
            # Fazer uma chamada HTTP simples para obter a altura do daemon
            daemon_host = self.daemon_address.split(':')[0]
            daemon_port = self.daemon_address.split(':')[1] if ':' in self.daemon_address else '18081'
            import urllib.request
            import json as json_lib
            req = urllib.request.Request(
                f"http://{daemon_host}:{daemon_port}/json_rpc",
                data=json_lib.dumps({"jsonrpc": "2.0", "id": "0", "method": "get_info"}).encode(),
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                info = json_lib.loads(resp.read().decode())
                target_height = info.get("result", {}).get("height", 0)
        except:
            target_height = 3600000  # Fallback para altura aproximada
        
        # Usar restore_height como altura atual inicial
        current_display_height = restore_height if restore_height > 0 else 1
        
        self._update_status("sync", 35, f"Iniciando sincronização a partir do bloco {current_display_height:,}...", 
                           current_display_height, target_height)
        
        start_time = time.time()
        
        try:
            # O refresh() do monero-wallet-rpc é blocking e retorna quando termina
            # Mas pode demorar muito se começar do zero, então fazemos com timeout
            self._update_status("sync", 40, f"Escaneando blockchain (blocos {current_display_height:,} → {target_height:,})...",
                               current_display_height, target_height)
            
            # Aumentar timeout para o refresh
            old_timeout = RPC_TIMEOUT
            self.rpc.session.timeout = 300  # 5 minutos para refresh
            
            try:
                refresh_result = self.rpc.refresh()
                blocks_fetched = refresh_result.get("blocks_fetched", 0)
                received_money = refresh_result.get("received_money", False)
                
                self._update_status("sync", 80, f"Refresh concluído! Blocos processados: {blocks_fetched}",
                                   restore_height + blocks_fetched, target_height)
                
            except Exception as e:
                self._update_status("sync", 45, f"Refresh com erro, tentando continuar: {str(e)[:50]}...")
            finally:
                self.rpc.session.timeout = old_timeout
            
            # Obter altura final
            height_result = self.rpc.get_height()
            wallet_height = height_result.get("height", 0)
            
            elapsed = time.time() - start_time
            self._update_status("sync", 90, f"Sincronização concluída em {elapsed:.1f}s! Altura: {wallet_height:,}")
            
            return wallet_height
            
        except Exception as e:
            # Se falhar, tentar obter altura mesmo assim
            try:
                height_result = self.rpc.get_height()
                return height_result.get("height", 0)
            except:
                raise Exception(f"Erro na sincronização: {str(e)}")
    
    def _get_wallet_data(self) -> Dict[str, Any]:
        """
        Coleta todos os dados da carteira.
        
        Returns:
            Dicionário com endereços, saldos e transações
        """
        self._update_status("query", 92, "Coletando endereços...")
        
        # Obter endereços
        address_result = self.rpc.get_address()
        primary_address = address_result.get("address", "")
        addresses = address_result.get("addresses", [])
        
        subaddresses = []
        for addr in addresses:
            if addr.get("address_index", 0) > 0:
                subaddresses.append({
                    "index": addr.get("address_index"),
                    "address": addr.get("address"),
                    "label": addr.get("label", ""),
                    "used": addr.get("used", False)
                })
        
        self._update_status("query", 94, "Coletando saldos...")
        
        # Obter saldos
        balance_result = self.rpc.get_balance()
        balance_atomic = balance_result.get("balance", 0)
        unlocked_atomic = balance_result.get("unlocked_balance", 0)
        
        # Converter de piconero para XMR (1 XMR = 10^12 piconero)
        balance_xmr = balance_atomic / 1e12
        unlocked_xmr = unlocked_atomic / 1e12
        
        self._update_status("query", 96, "Coletando transações...")
        
        # Obter transações (pode falhar se não houver nenhuma)
        try:
            transfers_result = self.rpc.get_transfers()
        except Exception as e:
            # Se falhar, assumir que não há transações
            self._update_status("query", 97, f"Nenhuma transação encontrada ou erro: {str(e)[:30]}...")
            transfers_result = {}
        
        transactions = []
        
        # Processar diferentes tipos de transferências
        for tx_type, tx_list in transfers_result.items():
            if isinstance(tx_list, list):
                for tx in tx_list:
                    # Converter timestamp
                    ts = tx.get("timestamp", 0)
                    date_str = datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S') if ts else "N/A"
                    
                    transactions.append({
                        "txid": tx.get("txid", ""),
                        "amount": tx.get("amount", 0),
                        "valor_xmr": tx.get("amount", 0) / 1e12,
                        "fee": tx.get("fee", 0),
                        "height": tx.get("height", 0),
                        "timestamp": ts,
                        "data": date_str,
                        "payment_id": tx.get("payment_id", ""),
                        "tipo": "in" if tx_type == "in" else "out",
                        "confirmacoes": tx.get("confirmations", 0),
                        "altura_bloco": tx.get("height", 0)
                    })
        
        # Ordenar por data (mais recente primeiro)
        transactions.sort(key=lambda x: x["timestamp"], reverse=True)
        
        return {
            "endereco_principal": primary_address,
            "subenderecos": subaddresses,
            "saldo": {
                "atomico": balance_atomic,
                "xmr": f"{balance_xmr:.12f}"
            },
            "saldo_desbloqueado": {
                "atomico": unlocked_atomic,
                "xmr": f"{unlocked_xmr:.12f}"
            },
            "total_transacoes": len(transactions),
            "transacoes": transactions,
            "chaves": self._keys
        }
    
    def analyze(self, seed: str, restore_height: int = 0, status_callback = None) -> Dict[str, Any]:
        """
        Executa a análise completa.
        
        Args:
            seed: Frase mnemônica
            restore_height: Altura inicial
            status_callback: Função callback(status_dict)
            
        Returns:
            Relatório de análise
        """
        self.status_callback = status_callback
        start_time = time.time()
        
        try:
            # 1. Start RPC
            if not self._start_wallet_rpc():
                raise Exception("Falha ao iniciar RPC")
            
            # 2. Restore Wallet
            self._restore_wallet(seed, restore_height)
            
            # 3. Synchronize
            final_height = self._wait_for_sync(restore_height)
            
            # 4. Query Data
            wallet_data = self._get_wallet_data()
            
            # 5. Compile Final Report
            elapsed = time.time() - start_time
            
            report = {
                "status": "success",
                "data_analise": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                "tempo_analise_segundos": round(elapsed, 2),
                "node_utilizado": self.daemon_address,
                "altura_sync": final_height,
                **wallet_data
            }
            
            self._update_status("completed", 100, "Análise concluída com sucesso!")
            
            return report
            
        except Exception as e:
            self._update_status("error", 0, f"Erro fatal: {str(e)}")
            raise e
        finally:
            self.cleanup()
    
    def cleanup(self):
        """Limpa recursos (processos e arquivos temporários)."""
        # Parar RPC e Processo
        if self.rpc:
            try:
                # Tentar fechar carteira graciosamente
                self.rpc.close_wallet()
                self.rpc.stop_wallet()
            except:
                pass
        
        if self.process:
            try:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
            except:
                pass
            self.process = None
            
        # Remover diretório temporário
        if self.temp_dir and os.path.exists(self.temp_dir):
            try:
                shutil.rmtree(self.temp_dir, ignore_errors=True)
            except:
                pass
        
        self.rpc = None
        self.temp_dir = None


# Wrapper simplificado para uso externo
def analisar_seed_monero(seed_phrase: str, restore_height: int = 0, status_callback=None):
    analyzer = MoneroWalletAnalyzer()
    return analyzer.analyze(seed_phrase, restore_height, status_callback)


if __name__ == "__main__":
    # Teste rápido
    print("Testando MoneroWalletAnalyzer...")
    try:
        # Exemplo: seed de teste (não use com fundos reais)
        # analyzer = MoneroWalletAnalyzer()
        # res = analyzer.analyze("...", 3000000)
        # print(json.dumps(res, indent=2))
        pass
    except Exception as e:
        print(f"Erro: {e}")
