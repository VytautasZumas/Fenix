"""
Monero RPC Manager for Fenix
Manages monero-wallet-rpc process, remote node connections, and cleanup.
"""

import os
import sys
import platform
import subprocess
import time
import random
import atexit
import requests
import json
import glob
import shutil
from pathlib import Path


import socket

class MoneroRPCManager:
    """
    Manages the monero-wallet-rpc process and RPC communication.
    
    Features:
    - Auto-detects OS and uses appropriate binary
    - Manages RPC process lifecycle
    - Rotates between remote nodes for privacy
    - Automatic cleanup on exit
    """
    
    # Pool of trusted remote nodes (rotated for privacy)
    # Updated 2026-07 - removido node.community.rino.io (hostname não resolve mais em DNS)
    REMOTE_NODES = [
        "nodes.hashvault.pro:18081",        # HashVault - muito estável
        "xmr-node.cakewallet.com:18081",    # Cake Wallet - rápido
        "node.sethforprivacy.com:18089",    # Seth For Privacy - confiável
        "node.monerodevs.org:18089",        # Monero Devs - confiável
        "p2pmd.xmrvsbeast.com:18081",       # XMRvsBeast - backup
    ]
    
    DEFAULT_RPC_HOST = "127.0.0.1"
    
    def __init__(self, wallet_dir=None, rpc_port=None, auto_cleanup=True):
        """
        Initialize Monero RPC Manager.
        
        Args:
            wallet_dir (str): Directory for wallet files (default: temp_wallets/)
            rpc_port (int): RPC port to use (default: random free port)
            auto_cleanup (bool): Auto-cleanup files on exit (default: True)
        """
        self.rpc_host = self.DEFAULT_RPC_HOST
        self.rpc_port = rpc_port or self._find_free_port()
        self.rpc_url = f"http://{self.rpc_host}:{self.rpc_port}/json_rpc"
        
        # Determine wallet directory
        if wallet_dir:
            self.wallet_dir = Path(wallet_dir)
        else:
            # Use project's temp_wallets directory
            project_root = Path(__file__).parent.parent
            self.wallet_dir = project_root / "temp_wallets"
        
        self.wallet_dir.mkdir(parents=True, exist_ok=True)
        
        self.process = None
        self.current_node = None
        self.current_node_height = 0  # altura real obtida ao validar o nó (0 = desconhecida)
        self.auto_cleanup = auto_cleanup
        self.current_wallet_file = None
        
        # Register cleanup on exit
        if self.auto_cleanup:
            atexit.register(self.cleanup_all)
    
    def _find_free_port(self):
        """Find a free port on localhost."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(('127.0.0.1', 0))
                return s.getsockname()[1]
        except:
            return 18082  # Fallback to default
    
    def detect_binary_path(self):
        """
        Detect the correct monero-wallet-rpc binary for current OS.
        
        Returns:
            Path: Path to the binary
        
        Raises:
            FileNotFoundError: If binary not found
        """
        project_root = Path(__file__).parent.parent
        bins_dir = project_root / "bins" / "monero"
        
        system = platform.system().lower()
        
        if system == "windows":
            binary_path = bins_dir / "windows" / "monero-wallet-rpc.exe"
        elif system == "darwin":  # macOS
            binary_path = bins_dir / "macos" / "monero-wallet-rpc"
        elif system == "linux":
            binary_path = bins_dir / "linux" / "monero-wallet-rpc"
        else:
            raise OSError(f"Unsupported operating system: {system}")
        
        if not binary_path.exists():
            raise FileNotFoundError(
                f"O binário monero-wallet-rpc não foi encontrado em:\n{binary_path}\n\n"
                f"Causa provável: um antivírus (ex.: Moonlock/CleanMyMac no macOS, ou o "
                f"antivírus do Windows) detectou o binário Monero como 'coinminer' e o "
                f"apagou/colocou em quarentena. Adicione a pasta bins/monero/ à lista de "
                f"arquivos confiáveis do antivírus e reinstale o binário."
            )

        return binary_path
    
    def select_random_node(self):
        """
        Select a random remote node from the pool.
        
        Returns:
            str: Node address (host:port)
        """
        return random.choice(self.REMOTE_NODES)
    
    @staticmethod
    def test_node_latency(node_address, timeout=5):
        """
        Test latency and availability of a Monero node.
        
        Args:
            node_address: Node in format host:port
            timeout: Connection timeout in seconds
            
        Returns:
            dict: {node, latency_ms, height, online, error}
        """
        import time as _time
        result = {
            "node": node_address,
            "latency_ms": None,
            "height": 0,
            "online": False,
            "error": None
        }
        
        try:
            url = f"http://{node_address}/json_rpc"
            payload = {"jsonrpc": "2.0", "id": "0", "method": "get_info"}
            
            start = _time.time()
            response = requests.post(url, json=payload, timeout=timeout)
            elapsed = (_time.time() - start) * 1000  # ms
            
            if response.status_code == 200:
                data = response.json()
                if "result" in data:
                    result["online"] = True
                    result["latency_ms"] = round(elapsed)
                    result["height"] = data["result"].get("height", 0)
                else:
                    result["error"] = "Invalid response"
            else:
                result["error"] = f"HTTP {response.status_code}"
        except requests.exceptions.ConnectTimeout:
            result["error"] = "Timeout"
        except requests.exceptions.ConnectionError:
            result["error"] = "Connection refused"
        except Exception as e:
            result["error"] = str(e)[:50]
        
        return result
    
    @classmethod
    def test_all_nodes(cls, timeout=5):
        """
        Test all configured nodes and return sorted by latency.
        
        Returns:
            list[dict]: Nodes sorted by latency (fastest first), offline nodes at end
        """
        import concurrent.futures
        
        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            futures = {
                executor.submit(cls.test_node_latency, node, timeout): node 
                for node in cls.REMOTE_NODES
            }
            for future in concurrent.futures.as_completed(futures):
                results.append(future.result())
        
        # Sort: online first (by latency), then offline
        online = sorted([r for r in results if r["online"]], key=lambda x: x["latency_ms"])
        offline = [r for r in results if not r["online"]]
        
        return online + offline

    def start_rpc_server(self, daemon_address=None):
        """
        Start the monero-wallet-rpc process.
        
        Args:
            daemon_address (str): Remote node address (default: random from pool)
        
        Returns:
            bool: True if started successfully
        
        Raises:
            Exception: If RPC server fails to start
        """
        if self.process and self.process.poll() is None:
            print("[INFO] RPC server already running")
            return True

        # Detecta o binário UMA vez, antes de tentar os nós. Se ele não existir
        # (tipicamente apagado por antivírus), falha imediatamente com a causa real,
        # em vez de mascarar como "nenhum nó acessível" depois de varrer todos os nós.
        self.detect_binary_path()

        # Build node priority list: chosen node first, then others as fallback
        if daemon_address:
            # User chose a specific node — try it first, then fallback to others
            fallback_nodes = [n for n in self.REMOTE_NODES if n != daemon_address]
            random.shuffle(fallback_nodes)
            nodes_to_try = [daemon_address] + fallback_nodes
        else:
            nodes_to_try = self.REMOTE_NODES.copy()
            random.shuffle(nodes_to_try)
        
        total_nodes = len(nodes_to_try)
        for attempt, node in enumerate(nodes_to_try):  # Try ALL nodes
            try:
                print(f"[INFO] Tentando nó Monero (attempt {attempt + 1}/{total_nodes}): {node}")

                # 1) Pré-teste de acessibilidade do nó REMOTO (resolve DNS + get_info).
                #    Evita subir o wallet-rpc para um nó morto (ex.: hostname que não resolve).
                probe = self.test_node_latency(node, timeout=5)
                if not probe.get("online"):
                    print(f"[SKIP] Nó indisponível ({probe.get('error')}): {node}")
                    continue

                self.current_node = node
                self.current_node_height = probe.get("height", 0) or 0
                print(f"   Nó acessível: {node} (altura ~{self.current_node_height:,}, {probe.get('latency_ms')} ms)")
                print(f"   Porta local: {self.rpc_port}")

                # Detect binary
                binary_path = self.detect_binary_path()

                # Build command with trusted daemon flag
                cmd = [
                    str(binary_path),
                    f"--daemon-address={node}",
                    f"--rpc-bind-port={self.rpc_port}",
                    "--disable-rpc-login",
                    f"--wallet-dir={str(self.wallet_dir)}",
                    "--trusted-daemon",  # Allow RPC to trust remote daemon
                    "--log-level=0",
                ]

                # Start process
                self.process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True
                )

                # 2) Espera o wallet-rpc LOCAL responder (máx. 15s).
                local_ready = False
                for i in range(30):
                    if self._check_rpc_ready():
                        local_ready = True
                        break
                    time.sleep(0.5)

                if not local_ready:
                    print(f"[ERROR] wallet-rpc local não respondeu para {node}")
                    self.stop_rpc_server()
                    continue

                # Sucesso: o nó já foi validado como acessível no pré-teste (get_info OK),
                # e o wallet-rpc local está pronto. A conexão com o daemon é exercitada de
                # fato no refresh, após a carteira ser restaurada (get_height exige carteira).
                print(f"[SUCCESS] Monero RPC pronto na porta {self.rpc_port}")
                print(f"[SUCCESS] Conectado a nó acessível: {node} (altura ~{self.current_node_height:,})")
                return True

            except Exception as e:
                print(f"[ERROR] Error with node {node}: {str(e)}")
                self.stop_rpc_server()
                continue

        # All nodes failed
        raise Exception("Nenhum nó Monero acessível. Verifique a conexão de internet/DNS.")
    
    def _check_daemon_connection(self):
        """
        Verify that RPC is connected to daemon.
        Tries multiple times as connection may take a few seconds.
        
        Returns:
            bool: True if connected to daemon
        """
        max_attempts = 10
        for attempt in range(max_attempts):
            try:
                # Try to get blockchain height to verify connection
                result = self.rpc_call("get_height")
                if 'height' in result and result['height'] > 0:
                    return True
            except Exception as e:
                # Connection not ready yet, wait and retry
                print(f"[DEBUG] _check_daemon_connection attempt {attempt+1} failed: {e}")
                if attempt < max_attempts - 1:
                    time.sleep(1)  # Wait 1 second between attempts
                continue
        
        return False
    
    def _check_rpc_ready(self):
        """
        Check if RPC server is ready to accept requests.
        
        Returns:
            bool: True if ready
        """
        try:
            response = requests.post(
                self.rpc_url,
                json={"jsonrpc": "2.0", "id": "0", "method": "get_version"},
                timeout=1
            )
            return response.status_code == 200
        except:
            return False
    
    def stop_rpc_server(self):
        """Stop the monero-wallet-rpc process gracefully."""
        if self.process:
            try:
                # Try to stop wallet first
                if self.current_wallet_file:
                    self.rpc_call("close_wallet")
                
                # Terminate process
                self.process.terminate()
                
                # Wait up to 5 seconds for graceful shutdown
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    # Force kill if not stopped
                    self.process.kill()
                    self.process.wait()
                
                print("[STOP] Monero RPC stopped")
            except Exception as e:
                print(f"[WARN] Error stopping RPC: {str(e)}")
            finally:
                self.process = None
                self.current_wallet_file = None
    
    def rpc_call(self, method, params=None):
        """
        Make a JSON-RPC call to monero-wallet-rpc.
        
        Args:
            method (str): RPC method name
            params (dict): Parameters for the method
        
        Returns:
            dict: Response result
        
        Raises:
            Exception: If RPC call fails
        """
        if not self.process or self.process.poll() is not None:
            raise Exception("RPC server not running. Call start_rpc_server() first.")
        
        payload = {
            "jsonrpc": "2.0",
            "id": "0",
            "method": method
        }
        
        if params:
            payload["params"] = params
        
        try:
            # Timeout depends on operation type
            if method == "refresh":
                timeout = 3600  # 60 minutes for blockchain refresh
            elif method in ["restore_deterministic_wallet", "generate_from_keys"]:
                timeout = 3600  # 60 minutes for wallet restoration
            else:
                timeout = 300  # 5 minutes for other operations
                
            response = requests.post(self.rpc_url, json=payload, timeout=timeout)
            response.raise_for_status()
            
            data = response.json()
            
            if "error" in data:
                error_msg = data["error"].get("message", "Unknown error")
                raise Exception(f"RPC Error: {error_msg}")
            
            return data.get("result", {})
            
        except requests.exceptions.RequestException as e:
            raise Exception(f"RPC request failed: {str(e)}")
    
    def cleanup_all(self, secure_delete=True):
        """
        Clean up all Monero-related files and processes.
        
        Args:
            secure_delete (bool): Overwrite files before deletion
        
        Returns:
            dict: Cleanup report
        """
        report = {
            'wallets_deleted': 0,
            'keys_deleted': 0,
            'cache_cleared': False,
            'rpc_stopped': False
        }
        
        print("[CLEANUP] Starting Monero cleanup...")
        
        # 1. Stop RPC server
        if self.process:
            self.stop_rpc_server()
            report['rpc_stopped'] = True
        
        # 2. Delete .keys files (CRITICAL!)
        for keys_file in self.wallet_dir.glob("*.keys"):
            if secure_delete:
                self._secure_delete(keys_file)
            else:
                keys_file.unlink()
            report['keys_deleted'] += 1
        
        # 3. Delete wallet cache and address files.
        # Wallets are created as "investigation_<timestamp>" (see monero_forensics),
        # plus legacy "recovered_wallet_*". The ".keys" files are handled above; here we
        # remove the cache file (no extension) and the ".address.txt" sidecar. Missing
        # these was leaving scanned wallet data on disk after every analysis.
        wallet_patterns = ["investigation_*", "recovered_wallet_*"]
        for pattern in wallet_patterns:
            for wallet_file in self.wallet_dir.glob(pattern):
                if str(wallet_file).endswith('.keys'):
                    continue  # already removed as key material above
                if secure_delete:
                    self._secure_delete(wallet_file)
                else:
                    wallet_file.unlink()
                report['wallets_deleted'] += 1
        
        # 4. Delete cache directory
        cache_dir = self.wallet_dir / ".cache"
        if cache_dir.exists():
            shutil.rmtree(cache_dir, ignore_errors=True)
            report['cache_cleared'] = True
        
        print(f"[CLEANUP] Cleanup complete: {report}")
        return report
    
    def _secure_delete(self, filepath, passes=3):
        """
        Securely delete a file by overwriting it multiple times.
        Implements DoD 5220.22-M standard (3 passes).
        
        Args:
            filepath (Path): File to delete
            passes (int): Number of overwrite passes (default: 3)
        """
        if not filepath.exists():
            return
        
        size = filepath.stat().st_size
        
        try:
            with open(filepath, 'r+b') as f:
                for pass_num in range(passes):
                    f.seek(0)
                    if pass_num == 0:
                        f.write(b'\x00' * size)  # Pass 1: zeros
                    elif pass_num == 1:
                        f.write(b'\xFF' * size)  # Pass 2: ones
                    else:
                        f.write(os.urandom(size))  # Pass 3: random
                    f.flush()
                    os.fsync(f.fileno())
        except Exception as e:
            print(f"[WARN] Secure delete failed for {filepath}: {e}")
        
        # Final deletion
        filepath.unlink()
    
    
    def get_daemon_height(self):
        """
        Get the current height of the connected remote node.
        Used to verify if wallet is fully synced.
        
        Tries multiple methods:
        0. Height already obtained when the node was validated (start_rpc_server)
        1. Direct daemon JSON-RPC get_info
        2. Direct daemon /get_height endpoint
        3. Fallback to approximate current height (updated monthly)

        Returns:
            int: Daemon height (or approximate if failed)
        """
        # Método 0: altura real já obtida na validação do nó (mais confiável).
        if self.current_node_height and self.current_node_height > 0:
            return self.current_node_height

        if not self.current_node:
            return self._get_fallback_height()
        
        # Method 1: Try JSON-RPC get_info
        try:
            url = f"http://{self.current_node}/json_rpc"
            payload = {
                "jsonrpc": "2.0",
                "id": "0",
                "method": "get_info"
            }
            response = requests.post(url, json=payload, timeout=10)
            if response.status_code == 200:
                data = response.json()
                if "result" in data:
                    height = data["result"].get("height", 0)
                    if height > 0:
                        print(f"[RPC] Daemon height from get_info: {height:,}")
                        return height
        except Exception as e:
            print(f"[RPC] get_info failed for {self.current_node}: {e}")
        
        # Method 2: Try /get_height endpoint
        try:
            url = f"http://{self.current_node}/get_height"
            response = requests.post(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                height = data.get("height", 0)
                if height > 0:
                    print(f"[RPC] Daemon height from /get_height: {height:,}")
                    return height
        except Exception as e:
            print(f"[RPC] /get_height failed for {self.current_node}: {e}")
        
        # Method 3: Try without JSON-RPC wrapper (some nodes)
        try:
            url = f"http://{self.current_node}/get_info"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                height = data.get("height", 0)
                if height > 0:
                    print(f"[RPC] Daemon height from /get_info: {height:,}")
                    return height
        except Exception as e:
            print(f"[RPC] /get_info GET failed for {self.current_node}: {e}")
        
        # Fallback: Use approximate height
        print(f"[RPC] WARNING: Could not get daemon height, using fallback")
        return self._get_fallback_height()
    
    def _get_fallback_height(self):
        """
        Returns approximate current Monero blockchain height.
        Updated monthly for accuracy. ~720 blocks/day.
        """
        # Known checkpoint: Feb 2026 ≈ 3,600,000 blocks
        # Genesis: 2014-04-18, ~720 blocks/day
        from datetime import datetime
        
        # Base checkpoint
        checkpoint_date = datetime(2026, 2, 1)
        checkpoint_height = 3_580_000
        
        # Calculate days since checkpoint
        now = datetime.now()
        days_diff = (now - checkpoint_date).days
        
        # Add ~720 blocks per day
        estimated_height = checkpoint_height + (days_diff * 720)
        
        print(f"[RPC] Using fallback height: {estimated_height:,}")
        return estimated_height

    def get_status(self):
        """
        Get current status of RPC manager.
        
        Returns:
            dict: Status information
        """
        return {
            'rpc_running': self.process is not None and self.process.poll() is None,
            'rpc_port': self.rpc_port,
            'current_node': self.current_node,
            'wallet_dir': str(self.wallet_dir),
            'current_wallet': self.current_wallet_file,
            'auto_cleanup': self.auto_cleanup
        }


# Singleton instance for global access
_rpc_manager_instance = None

def get_rpc_manager():
    """
    Get or create the global RPC manager instance.
    
    Returns:
        MoneroRPCManager: Global RPC manager instance
    """
    global _rpc_manager_instance
    if _rpc_manager_instance is None:
        _rpc_manager_instance = MoneroRPCManager()
    return _rpc_manager_instance
