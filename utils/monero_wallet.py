"""
Monero Wallet Operations for Fenix
High-level wallet restoration, derivation, and balance checking.
"""

import time
from datetime import datetime
from .monero_rpc import MoneroRPCManager, get_rpc_manager
from .monero_forensics import analyze_seed_monero


# Monero blockchain constants
MONERO_GENESIS_TIMESTAMP = 1397818193  # 2014-04-18
MONERO_BLOCK_TIME = 120  # Average 2 minutes per block


def calculate_restore_height_from_date(creation_date, is_end_date=False):
    """
    Calculate approximate restore height from a date, via checkpoint interpolation.

    Args:
        creation_date (str or datetime): Date (YYYY-MM-DD or datetime).
        is_end_date (bool): When True, computes a height for the END of a time window.
            Instead of subtracting a safety margin (used for the start/restore height),
            it ADDS a margin so the whole end day is inclusive.

    Returns:
        int: Estimated block height.
    """
    if isinstance(creation_date, str):
        try:
            creation_date = datetime.strptime(creation_date, "%Y-%m-%d")
        except ValueError:
            print(f"[WARN] Invalid date format: {creation_date}, using height 0")
            return 0
    
    # Known checkpoints (date -> approximate block height)
    # These are more accurate than calculating from genesis
    CHECKPOINTS = [
        (datetime(2014, 4, 18), 0),          # Genesis
        (datetime(2016, 1, 1), 930000),
        (datetime(2017, 1, 1), 1220000),
        (datetime(2018, 1, 1), 1465000),
        (datetime(2019, 1, 1), 1730000),
        (datetime(2020, 1, 1), 1996000),
        (datetime(2021, 1, 1), 2260000),
        (datetime(2022, 1, 1), 2524000),
        (datetime(2023, 1, 1), 2787000),
        (datetime(2024, 1, 1), 3050000),
        (datetime(2025, 1, 1), 3313000),
        (datetime(2026, 1, 1), 3575000),     # Approximate
        (datetime(2026, 1, 27), 3595000),    # Current approximate
    ]
    
    # Find the closest checkpoint before the creation date
    prev_checkpoint = CHECKPOINTS[0]
    next_checkpoint = None
    
    for i, (cp_date, cp_height) in enumerate(CHECKPOINTS):
        if cp_date <= creation_date:
            prev_checkpoint = (cp_date, cp_height)
            if i + 1 < len(CHECKPOINTS):
                next_checkpoint = CHECKPOINTS[i + 1]
        else:
            break
    
    base_date, base_height = prev_checkpoint
    
    # Interpolate between checkpoints using actual block rate (~720 blocks/day)
    days_diff = (creation_date - base_date).days
    BLOCKS_PER_DAY = 720  # Approximately 720 blocks per day
    
    estimated_height = base_height + (days_diff * BLOCKS_PER_DAY)

    # Margem de segurança de 2 dias (~1440 blocos).
    # Início: subtrai (não perde blocos anteriores à criação).
    # Fim de janela: soma (inclui o dia final inteiro).
    safety_margin = 1440
    if is_end_date:
        result_height = int(estimated_height + safety_margin)
    else:
        result_height = max(0, int(estimated_height - safety_margin))

    tag = "END" if is_end_date else "DATE"
    print(f"[{tag}] Date: {creation_date.strftime('%Y-%m-%d')} -> Height: ~{result_height} (from checkpoint {base_date.strftime('%Y-%m-%d')}:{base_height})")
    return int(result_height)


class MoneroWallet:
    """
    High-level interface for Monero wallet operations.
    
    Supports:
    - Restore from seed (25 words standard or 16 words Polyseed)
    - View-only and full-access modes
    - Subaddress generation
    - Balance checking with progress tracking
    """
    
    def __init__(self, rpc_manager=None):
        """
        Initialize Monero Wallet.
        
        Args:
            rpc_manager (MoneroRPCManager): RPC manager instance (uses global if None)
        """
        self.rpc = rpc_manager or get_rpc_manager()
        self.wallet_name = None
        self.is_view_only = False
    
    def restore_from_seed(self, seed_phrase, password="", restore_height=0, 
                          wallet_name=None, language="English"):
        """
        Restore wallet from seed phrase.
        
        Args:
            seed_phrase (str): 25-word Monero seed or 16-word Polyseed
            password (str): Wallet password (empty for no encryption)
            restore_height (int): Block height to start scanning from
            wallet_name (str): Wallet filename (auto-generated if None)
            language (str): Seed language (default: English)
        
        Returns:
            dict: Wallet info (address, keys, etc.)
        
        Raises:
            Exception: If restoration fails
        """
        # Ensure RPC is running
        if not self.rpc.process or self.rpc.process.poll() is not None:
            self.rpc.start_rpc_server()
        
        # Generate wallet name if not provided
        if not wallet_name:
            timestamp = int(time.time())
            wallet_name = f"recovered_wallet_{timestamp}"
        
        self.wallet_name = wallet_name
        
        # Validate seed
        words = seed_phrase.strip().split()
        if len(words) not in [13, 16, 25]:
            raise ValueError(
                f"Invalid seed: expected 13, 16, or 25 words, got {len(words)}"
            )
        
        is_polyseed = len(words) == 16
        
        print(f"[INFO] Restoring wallet from {'Polyseed' if is_polyseed else 'standard'} seed...")
        print(f"   Restore height: {restore_height}")
        
        try:
            # Restore deterministic wallet
            result = self.rpc.rpc_call("restore_deterministic_wallet", {
                "filename": wallet_name,
                "password": password,
                "seed": seed_phrase,
                "restore_height": restore_height,
                "language": language,
                "autosave_current": True
            })
            
            self.rpc.current_wallet_file = wallet_name
            
            print(f"[SUCCESS] Wallet restored: {result.get('address', 'N/A')}")
            
            # Return basic info - full info will be retrieved later if needed
            return {
                'wallet_name': wallet_name,
                'primary_address': result.get('address', 'N/A'),
                'is_view_only': False
            }
            
        except Exception as e:
            raise Exception(f"Failed to restore wallet: {str(e)}")
    
    def restore_view_only(self, address, view_key, restore_height=0, 
                          wallet_name=None, password=""):
        """
        Restore view-only wallet (recommended for balance checking).
        Faster and more secure than full restoration.
        
        Args:
            address (str): Primary Monero address
            view_key (str): Private view key
            restore_height (int): Block height to start scanning
            wallet_name (str): Wallet filename
            password (str): Wallet password
        
        Returns:
            dict: Wallet info
        """
        if not self.rpc.process or self.rpc.process.poll() is not None:
            self.rpc.start_rpc_server()
        
        if not wallet_name:
            timestamp = int(time.time())
            wallet_name = f"view_only_{timestamp}"
        
        self.wallet_name = wallet_name
        self.is_view_only = True
        
        print(f"[INFO] Restoring view-only wallet...")
        
        try:
            result = self.rpc.rpc_call("generate_from_keys", {
                "filename": wallet_name,
                "address": address,
                "viewkey": view_key,
                "password": password,
                "restore_height": restore_height,
                "autosave_current": True
            })
            
            self.rpc.current_wallet_file = wallet_name
            
            print(f"[SUCCESS] View-only wallet restored")
            return self.get_wallet_info()
            
        except Exception as e:
            raise Exception(f"Failed to restore view-only wallet: {str(e)}")
    
    def refresh_wallet(self, progress_callback=None):
        """
        Refresh wallet (scan blockchain for transactions).
        This is the time-consuming operation.
        
        Args:
            progress_callback (callable): Function called with progress updates
                Signature: callback(blocks_scanned, total_blocks, message)
        
        Returns:
            dict: Refresh result with blocks scanned
        """
        print("[INFO] Refreshing wallet (scanning blockchain)...")
        
        try:
            # Start refresh
            result = self.rpc.rpc_call("refresh")
            
            blocks_fetched = result.get('blocks_fetched', 0)
            received_money = result.get('received_money', False)
            
            print(f"[SUCCESS] Refresh complete: {blocks_fetched} blocks scanned")
            
            if progress_callback:
                progress_callback(blocks_fetched, blocks_fetched, "Scan complete")
            
            return result
            
        except Exception as e:
            error_msg = str(e)
            if "no connection to daemon" in error_msg.lower():
                raise Exception(
                    f"Cannot connect to Monero daemon ({self.rpc.current_node}). "
                    "This may be due to:\n"
                    "1. Node is temporarily down\n"
                    "2. Firewall blocking connection\n"
                    "3. Internet connectivity issues\n\n"
                    "The system will automatically retry with a different node."
                )
            else:
                raise Exception(f"Wallet refresh failed: {error_msg}")
    
    def generate_subaddresses(self, account_index=0, count=20):
        """
        Generate multiple subaddresses for an account.
        All subaddresses are scanned simultaneously - very efficient!
        
        Args:
            account_index (int): Account index (default: 0)
            count (int): Number of subaddresses to generate
        
        Returns:
            list: List of subaddress dictionaries
        """
        print(f"[INFO] Generating {count} subaddresses for account {account_index}...")
        
        subaddresses = []
        
        try:
            # Create subaddresses
            for i in range(count):
                result = self.rpc.rpc_call("create_address", {
                    "account_index": account_index
                })
                
                subaddresses.append({
                    'account_index': account_index,
                    'address_index': result.get('address_index'),
                    'address': result.get('address')
                })
            
            print(f"[SUCCESS] Generated {len(subaddresses)} subaddresses")
            return subaddresses
            
        except Exception as e:
            raise Exception(f"Subaddress generation failed: {str(e)}")
    
    def get_balance(self, account_index=0, address_indices=None):
        """
        Get balance for account or specific subaddresses.
        
        Args:
            account_index (int): Account index
            address_indices (list): Specific address indices (None = all)
        
        Returns:
            dict: Balance information
        """
        try:
            params = {"account_index": account_index}
            
            if address_indices:
                params["address_indices"] = address_indices
            
            result = self.rpc.rpc_call("get_balance", params)
            
            balance_atomic = result.get('balance', 0)
            unlocked_atomic = result.get('unlocked_balance', 0)
            
            # Convert from atomic units (1 XMR = 1e12 atomic units)
            balance_xmr = balance_atomic / 1e12
            unlocked_xmr = unlocked_atomic / 1e12
            
            per_subaddress = result.get('per_subaddress', [])
            
            return {
                'balance_atomic': balance_atomic,
                'balance_xmr': balance_xmr,
                'unlocked_atomic': unlocked_atomic,
                'unlocked_xmr': unlocked_xmr,
                'per_subaddress': per_subaddress,
                'has_balance': balance_atomic > 0
            }
            
        except Exception as e:
            raise Exception(f"Balance check failed: {str(e)}")
    
    def get_address(self, account_index=0, address_index=0):
        """
        Get specific subaddress.
        
        Args:
            account_index (int): Account index
            address_index (int): Address index
        
        Returns:
            str: Monero address
        """
        try:
            result = self.rpc.rpc_call("get_address", {
                "account_index": account_index,
                "address_index": [address_index]
            })
            
            addresses = result.get('addresses', [])
            return addresses[0].get('address') if addresses else None
            
        except Exception as e:
            raise Exception(f"Get address failed: {str(e)}")
    
    def get_wallet_info(self):
        """
        Get comprehensive wallet information.
        
        Returns:
            dict: Wallet details (address, keys, balance, etc.)
        """
        try:
            # Get primary address
            addr_result = self.rpc.rpc_call("get_address", {
                "account_index": 0,
                "address_index": [0]
            })
            
            primary_address = addr_result.get('addresses', [{}])[0].get('address')
            
            # Get balance
            balance = self.get_balance(0)
            
            # Get keys (if not view-only)
            keys = {}
            if not self.is_view_only:
                try:
                    query_result = self.rpc.rpc_call("query_key", {"key_type": "mnemonic"})
                    keys['seed'] = query_result.get('key')
                except:
                    pass
                
                try:
                    query_result = self.rpc.rpc_call("query_key", {"key_type": "spend_key"})
                    keys['spend_key_private'] = query_result.get('key')
                except:
                    pass
            
            # Always try to get view key
            try:
                query_result = self.rpc.rpc_call("query_key", {"key_type": "view_key"})
                keys['view_key_private'] = query_result.get('key')
            except:
                pass
            
            return {
                'wallet_name': self.wallet_name,
                'primary_address': primary_address,
                'is_view_only': self.is_view_only,
                'balance_xmr': balance['balance_xmr'],
                'unlocked_xmr': balance['unlocked_xmr'],
                'has_balance': balance['has_balance'],
                'keys': keys
            }
            
        except Exception as e:
            raise Exception(f"Get wallet info failed: {str(e)}")
    
    def close_wallet(self):
        """Close the current wallet."""
        if self.wallet_name:
            try:
                self.rpc.rpc_call("close_wallet")
                print(f"[INFO] Wallet closed: {self.wallet_name}")
                self.wallet_name = None
                self.rpc.current_wallet_file = None
            except Exception as e:
                print(f"[WARN] Error closing wallet: {str(e)}")
    
    def export_keys_for_recreation(self):
        """
        Export all necessary keys for wallet recreation in official Monero GUI.
        
        Returns:
            dict: Keys needed for recreation
        """
        if self.is_view_only:
            raise Exception("Cannot export spend keys from view-only wallet")
        
        try:
            wallet_info = self.get_wallet_info()
            
            export_data = {
                'primary_address': wallet_info['primary_address'],
                'seed_phrase': wallet_info['keys'].get('seed'),
                'spend_key_private': wallet_info['keys'].get('spend_key_private'),
                'view_key_private': wallet_info['keys'].get('view_key_private'),
                'instructions': {
                    'en': 'Use the seed phrase to restore in Monero GUI or CLI wallet.',
                    'pt': 'Use a seed phrase para restaurar na carteira Monero GUI ou CLI.'
                }
            }
            
            return export_data
            
        except Exception as e:
            raise Exception(f"Key export failed: {str(e)}")
