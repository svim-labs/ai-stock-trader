"""Wallet utilities for address derivation and transaction signing"""

import json
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


def derive_ethereum_address(private_key: str) -> str:
    """
    Derive Ethereum address from private key
    
    Args:
        private_key: Private key hex string (with or without 0x prefix)
    
    Returns:
        Ethereum address (0x-prefixed hex string)
    """
    try:
        from eth_account import Account
        
        # Remove 0x prefix if present
        pk_hex = private_key.strip()
        if pk_hex.startswith("0x"):
            pk_hex = pk_hex[2:]
        
        account = Account.from_key(pk_hex)
        return account.address
    except ImportError:
        raise ImportError("eth_account package is required for Ethereum address derivation")
    except Exception as e:
        raise ValueError(f"Failed to derive Ethereum address: {e}")


def derive_solana_address(private_key: str) -> str:
    """
    Derive Solana address from private key
    
    Args:
        private_key: Private key hex string or base58 string
    
    Returns:
        Solana address (base58-encoded string)
    """
    try:
        import base58
        
        # Try to parse as hex first
        pk_hex = private_key.strip()
        if pk_hex.startswith("0x"):
            pk_hex = pk_hex[2:]
        
        try:
            # Try to decode as hex
            pk_bytes = bytes.fromhex(pk_hex)
            if len(pk_bytes) == 32:
                # Valid 32-byte private key
                return base58.b58encode(pk_bytes).decode('utf-8')
            else:
                # Try as base58
                return base58.b58encode(base58.b58decode(pk_hex)).decode('utf-8')
        except ValueError:
            # Not hex, try as base58
            try:
                decoded = base58.b58decode(pk_hex)
                if len(decoded) == 32:
                    return base58.b58encode(decoded).decode('utf-8')
                else:
                    raise ValueError("Invalid private key length")
            except Exception:
                raise ValueError("Invalid private key format")
    except ImportError:
        raise ImportError("base58 package is required for Solana address derivation")
    except Exception as e:
        raise ValueError(f"Failed to derive Solana address: {e}")


def derive_wallet_address(private_key: str, chain: str) -> str:
    """
    Derive wallet address for a specific chain
    
    Args:
        private_key: Private key string
        chain: Chain name ("ethereum", "solana", etc.)
    
    Returns:
        Wallet address for the specified chain
    """
    chain_lower = chain.lower()
    
    if chain_lower in ["ethereum", "eth", "mainnet", "base", "arbitrum", "arb", "bnb", "bsc", "binance"]:
        return derive_ethereum_address(private_key)
    elif chain_lower in ["solana", "sol"]:
        return derive_solana_address(private_key)
    else:
        raise ValueError(f"Unsupported chain: {chain}")


class TransactionSigner:
    """Tool for signing transactions across multiple blockchain networks"""

    def __init__(self, private_key: str):
        """
        Initialize transaction signer
        
        Args:
            private_key: Private key string (hex or base58)
        """
        self.private_key = private_key.strip()
        # Remove 0x prefix if present
        if self.private_key.startswith("0x"):
            self.private_key_hex = self.private_key[2:]
        else:
            self.private_key_hex = self.private_key
        
        # Initialize Ethereum account
        try:
            from eth_account import Account
            self.eth_account = Account.from_key(self.private_key_hex)
        except ImportError:
            logger.warning("eth_account not installed, Ethereum signing will not work")
            self.eth_account = None
        except Exception as e:
            logger.warning(f"Could not initialize Ethereum account: {e}")
            self.eth_account = None

    def sign_ethereum_transaction(self, transaction: dict[str, Any]) -> dict[str, Any]:
        """
        Sign an Ethereum-compatible transaction (Ethereum, Base, Arbitrum, BNB Chain)
        
        Args:
            transaction: Transaction object with fields like:
                - to: recipient address
                - value: amount in wei
                - data: transaction data (hex)
                - gas: gas limit (will be auto-filled if missing)
                - gasPrice or maxFeePerGas: gas pricing (will be auto-filled if missing)
                - nonce: transaction nonce (will be auto-filled if missing)
                - chainId: chain ID (1 for Ethereum, 8453 for Base, 42161 for Arbitrum, 56 for BNB)
        
        Returns:
            Signed transaction with r, s, v fields
        """
        if not self.eth_account:
            raise ValueError("Ethereum account not initialized. Install eth-account package.")
        
        try:
            from eth_account import Account
            
            # Ensure transaction has required fields
            tx_dict = dict(transaction)
            
            # Normalize field names (handle both camelCase and snake_case)
            field_mapping = {
                "chain_id": "chainId",
                "gas_limit": "gas",
                "gasLimit": "gas",
                "gas_price": "gasPrice",
                "max_fee_per_gas": "maxFeePerGas",
                "max_priority_fee_per_gas": "maxPriorityFeePerGas",
            }
            
            # Apply field name normalization
            for old_name, new_name in field_mapping.items():
                if old_name in tx_dict and new_name not in tx_dict:
                    tx_dict[new_name] = tx_dict.pop(old_name)
            
            # Normalize nonce field name if needed
            if "nonce" not in tx_dict:
                for key in list(tx_dict.keys()):
                    if key.lower() == "nonce" and key != "nonce":
                        tx_dict["nonce"] = tx_dict.pop(key)
                        break
            
            # Set from address if not present
            if "from" not in tx_dict:
                tx_dict["from"] = self.eth_account.address
            
            # Ensure chainId is set
            if "chainId" not in tx_dict and "chain_id" not in tx_dict:
                tx_dict["chainId"] = 1
            elif "chain_id" in tx_dict and "chainId" not in tx_dict:
                tx_dict["chainId"] = tx_dict.pop("chain_id")
            
            # Convert numeric fields to integers
            numeric_fields = ["gas", "gasLimit", "nonce", "chainId", "chain_id", 
                            "gasPrice", "maxFeePerGas", "maxPriorityFeePerGas", "value"]
            for field in numeric_fields:
                if field in tx_dict:
                    if isinstance(tx_dict[field], str):
                        if tx_dict[field].startswith("0x"):
                            tx_dict[field] = int(tx_dict[field], 16)
                        else:
                            try:
                                tx_dict[field] = int(tx_dict[field])
                            except ValueError:
                                pass
                    elif isinstance(tx_dict[field], (float,)):
                        tx_dict[field] = int(tx_dict[field])
                    elif not isinstance(tx_dict[field], int):
                        try:
                            tx_dict[field] = int(tx_dict[field])
                        except (ValueError, TypeError):
                            pass
            
            # Auto-fill missing required fields
            if "gas" not in tx_dict and "gasLimit" not in tx_dict:
                tx_dict["gas"] = 21000
                logger.warning("Missing 'gas' field, using default: 21000")
            elif "gasLimit" in tx_dict and "gas" not in tx_dict:
                tx_dict["gas"] = tx_dict.pop("gasLimit")
            
            # Check for EIP-1559 or legacy format
            has_eip1559 = "maxFeePerGas" in tx_dict or "maxPriorityFeePerGas" in tx_dict
            has_legacy = "gasPrice" in tx_dict
            
            if not has_eip1559 and not has_legacy:
                chain_id = tx_dict.get("chainId", 1)
                if chain_id in [1, 42161, 8453, 56]:  # Ethereum, Arbitrum, Base, BNB Chain
                    tx_dict["maxFeePerGas"] = 20000000000  # 20 gwei
                    tx_dict["maxPriorityFeePerGas"] = 2000000000  # 2 gwei
                    logger.warning("Missing gas pricing fields, using defaults (20 gwei)")
                else:
                    tx_dict["gasPrice"] = 20000000000  # 20 gwei
                    logger.warning("Missing 'gasPrice' field, using default: 20 gwei")
            
            # Handle nonce - ensure it's present and properly converted
            if "nonce" not in tx_dict:
                # Try to get from original transaction
                original_nonce = transaction.get("nonce") or transaction.get("Nonce")
                if original_nonce is not None:
                    if isinstance(original_nonce, str):
                        if original_nonce.startswith("0x"):
                            tx_dict["nonce"] = int(original_nonce, 16)
                        else:
                            tx_dict["nonce"] = int(original_nonce)
                    elif isinstance(original_nonce, (int, float)):
                        tx_dict["nonce"] = int(original_nonce)
                    else:
                        tx_dict["nonce"] = int(original_nonce)
                else:
                    tx_dict["nonce"] = 0
                    logger.warning("Missing 'nonce' field, using default: 0")
            else:
                # Ensure nonce is an integer
                if not isinstance(tx_dict["nonce"], int):
                    if isinstance(tx_dict["nonce"], str):
                        if tx_dict["nonce"].startswith("0x"):
                            tx_dict["nonce"] = int(tx_dict["nonce"], 16)
                        else:
                            tx_dict["nonce"] = int(tx_dict["nonce"])
                    else:
                        tx_dict["nonce"] = int(tx_dict["nonce"])
            
            # Ensure value is set (default to 0)
            if "value" not in tx_dict:
                tx_dict["value"] = 0
            else:
                if isinstance(tx_dict["value"], str):
                    if tx_dict["value"].startswith("0x"):
                        tx_dict["value"] = int(tx_dict["value"], 16)
                    else:
                        tx_dict["value"] = int(tx_dict["value"])
            
            # Ensure data is set (default to empty)
            if "data" not in tx_dict:
                tx_dict["data"] = b""
            elif isinstance(tx_dict["data"], str):
                if tx_dict["data"].startswith("0x"):
                    tx_dict["data"] = bytes.fromhex(tx_dict["data"][2:])
                else:
                    tx_dict["data"] = bytes.fromhex(tx_dict["data"])
            elif isinstance(tx_dict["data"], bytes):
                pass  # Already bytes
            else:
                tx_dict["data"] = bytes(tx_dict["data"])
            
            # Ensure numeric fields are integers (final pass)
            numeric_fields_final = ["gas", "nonce", "chainId", "gasPrice", "maxFeePerGas", "maxPriorityFeePerGas"]
            for field in numeric_fields_final:
                if field in tx_dict:
                    if isinstance(tx_dict[field], str):
                        if tx_dict[field].startswith("0x"):
                            tx_dict[field] = int(tx_dict[field], 16)
                        else:
                            try:
                                tx_dict[field] = int(tx_dict[field])
                            except ValueError:
                                pass
                    elif not isinstance(tx_dict[field], int):
                        try:
                            tx_dict[field] = int(tx_dict[field])
                        except (ValueError, TypeError):
                            pass
            
            # Sign the transaction
            signed_tx = Account.sign_transaction(tx_dict, self.private_key_hex)
            
            # Extract signed transaction data
            raw_tx_hex = signed_tx.raw_transaction.hex()
            tx_hash = signed_tx.hash.hex() if hasattr(signed_tx.hash, 'hex') else str(signed_tx.hash)
            
            # Convert transaction dict to JSON-serializable format
            serializable_tx = {}
            for key, value in tx_dict.items():
                if isinstance(value, bytes):
                    serializable_tx[key] = value.hex()
                elif isinstance(value, (int, str, bool, type(None))):
                    serializable_tx[key] = value
                elif hasattr(value, 'hex'):  # HexBytes or similar
                    serializable_tx[key] = value.hex()
                else:
                    serializable_tx[key] = str(value)
            
            # Preserve additional fields from original transaction
            for key, value in transaction.items():
                if key in ["data", "value"]:
                    continue  # Use tx_dict version
                if key == "nonce":
                    continue  # Use tx_dict nonce (the one used for signing)
                if key not in serializable_tx:
                    if isinstance(value, (int, str, bool, type(None))):
                        serializable_tx[key] = value
                    elif isinstance(value, dict):
                        serializable_tx[key] = value
                    elif isinstance(value, list):
                        serializable_tx[key] = value
            
            # Return signed transaction
            result = {
                "rawTransaction": raw_tx_hex,
                "hash": tx_hash,
                "r": hex(signed_tx.r),
                "s": hex(signed_tx.s),
                "v": int(signed_tx.v),
                "transaction": serializable_tx,
            }
            
            # Include nonce at top level for easy access
            if "nonce" in serializable_tx:
                result["nonce"] = serializable_tx["nonce"]
            
            return result
        except Exception as e:
            error_msg = str(e)
            logger.error(f"Error signing Ethereum transaction: {e}")
            
            # Provide helpful error message
            if "must include these fields" in error_msg or "missing required" in error_msg.lower():
                missing_fields = []
                if "gas" in error_msg.lower() and "gas" not in transaction:
                    missing_fields.append("gas (gas limit)")
                if "gasPrice" in error_msg.lower() and "gasPrice" not in transaction and "maxFeePerGas" not in transaction:
                    missing_fields.append("gasPrice or maxFeePerGas")
                if "nonce" in error_msg.lower() and "nonce" not in transaction:
                    missing_fields.append("nonce")
                
                if missing_fields:
                    raise ValueError(
                        f"Transaction missing required fields: {', '.join(missing_fields)}. "
                        f"Please provide these fields in the transaction object."
                    )
            
            raise

    def sign_base_transaction(self, transaction: dict[str, Any]) -> dict[str, Any]:
        """Sign a Base transaction (same as Ethereum, chainId=8453)"""
        tx_dict = dict(transaction)
        tx_dict["chainId"] = 8453  # Base mainnet
        return self.sign_ethereum_transaction(tx_dict)

    def sign_arbitrum_transaction(self, transaction: dict[str, Any]) -> dict[str, Any]:
        """Sign an Arbitrum transaction (same as Ethereum, chainId=42161)"""
        tx_dict = dict(transaction)
        tx_dict["chainId"] = 42161  # Arbitrum One
        return self.sign_ethereum_transaction(tx_dict)

    def sign_bnb_transaction(self, transaction: dict[str, Any]) -> dict[str, Any]:
        """Sign a BNB Chain transaction (same as Ethereum, chainId=56)"""
        tx_dict = dict(transaction)
        tx_dict["chainId"] = 56  # BNB Chain mainnet
        return self.sign_ethereum_transaction(tx_dict)

    def sign_solana_transaction(self, transaction: dict[str, Any]) -> dict[str, Any]:
        """
        Sign a Solana transaction
        
        Args:
            transaction: Solana transaction object with fields like:
                - message: base58-encoded message (preferred)
                - OR instructions: array of instruction objects
                - recentBlockhash: recent blockhash (if building from instructions)
                - feePayer: fee payer public key (optional, will use derived address)
        
        Returns:
            Signed transaction with signature
        """
        try:
            import base58
            
            # Try to use solders library if available
            try:
                from solders.keypair import Keypair
                from solders.transaction import Transaction
                from solders.message import Message
                from solders.hash import Hash
                
                # Parse private key
                pk_bytes = None
                try:
                    pk_hex = self.private_key.strip()
                    if pk_hex.startswith("0x"):
                        pk_hex = pk_hex[2:]
                    pk_bytes = bytes.fromhex(pk_hex)
                    if len(pk_bytes) != 32:
                        raise ValueError("Private key must be 32 bytes")
                except ValueError:
                    # Try as base58
                    try:
                        pk_bytes = base58.b58decode(self.private_key.strip())
                        if len(pk_bytes) != 32:
                            raise ValueError("Private key must be 32 bytes")
                    except Exception:
                        raise ValueError("Invalid private key format for Solana")
                
                keypair = Keypair.from_bytes(pk_bytes)
                
                tx_dict = dict(transaction)
                
                # Create message from provided data
                message = None
                if "message" in tx_dict:
                    # If message is provided as base58 string (preferred)
                    message_bytes = base58.b58decode(tx_dict["message"])
                    message = Message.from_bytes(message_bytes)
                elif "instructions" in tx_dict:
                    # Build message from instructions (requires full implementation)
                    raise ValueError(
                        "Building Solana message from instructions requires full implementation. "
                        "Please provide 'message' field as base58-encoded message."
                    )
                else:
                    raise ValueError(
                        "Solana transaction must include either 'message' (base58) or 'instructions' field"
                    )
                
                # Get recent blockhash (required for transaction)
                recent_blockhash = None
                if "recentBlockhash" in tx_dict:
                    recent_blockhash_str = tx_dict["recentBlockhash"]
                    if isinstance(recent_blockhash_str, str):
                        recent_blockhash = Hash.from_string(recent_blockhash_str)
                    else:
                        recent_blockhash = Hash.from_bytes(recent_blockhash_str)
                elif "recent_blockhash" in tx_dict:
                    recent_blockhash_str = tx_dict["recent_blockhash"]
                    if isinstance(recent_blockhash_str, str):
                        recent_blockhash = Hash.from_string(recent_blockhash_str)
                    else:
                        recent_blockhash = Hash.from_bytes(recent_blockhash_str)
                else:
                    raise ValueError("Solana transaction must include 'recentBlockhash' field")
                
                # Create transaction
                transaction_obj = Transaction.from_keypairs(
                    [keypair],
                    message,
                    recent_blockhash
                )
                
                # Serialize transaction
                signed_bytes = bytes(transaction_obj)
                signed_hex = signed_bytes.hex()
                
                return {
                    "transaction": signed_hex,
                    "signature": base58.b58encode(transaction_obj.signatures[0]).decode('utf-8'),
                }
            except ImportError:
                # Fallback: basic implementation without solders
                logger.warning("solders library not available, using basic Solana signing")
                raise NotImplementedError(
                    "Full Solana transaction signing requires 'solders' library. "
                    "Install it with: pip install solders"
                )
        except Exception as e:
            logger.error(f"Error signing Solana transaction: {e}")
            raise

    def sign_transaction(self, transaction: dict[str, Any], chain: str) -> dict[str, Any]:
        """
        Sign a transaction for the specified chain
        
        Args:
            transaction: Transaction object (format depends on chain)
            chain: Chain name ("ethereum", "base", "arbitrum", "bnb", "solana")
        
        Returns:
            Signed transaction object
        """
        chain_lower = chain.lower()
        
        if chain_lower in ["ethereum", "eth", "mainnet"]:
            return self.sign_ethereum_transaction(transaction)
        elif chain_lower in ["base"]:
            return self.sign_base_transaction(transaction)
        elif chain_lower in ["arbitrum", "arb"]:
            return self.sign_arbitrum_transaction(transaction)
        elif chain_lower in ["bnb", "bsc", "binance"]:
            return self.sign_bnb_transaction(transaction)
        elif chain_lower in ["solana", "sol"]:
            return self.sign_solana_transaction(transaction)
        else:
            raise ValueError(f"Unsupported chain: {chain}. Supported chains: ethereum, base, arbitrum, bnb, solana")


def sign_transaction_tool(transaction: dict[str, Any], chain: str, private_key: str) -> dict[str, Any]:
    """
    Tool function for signing transactions (to be called by agent)
    
    Args:
        transaction: Transaction object to sign
        chain: Chain name
        private_key: Private key for signing
    
    Returns:
        Signed transaction
    """
    signer = TransactionSigner(private_key)
    return signer.sign_transaction(transaction, chain)
