"""Configuration management for the AI Stock Trading Agent"""

import logging
import os
from typing import Optional
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

logger = logging.getLogger(__name__)


class Config:
    """Configuration class for the agent"""

    def __init__(self):
        # LLM API Keys
        self.openai_api_key: Optional[str] = os.getenv("OPENAI_API_KEY")
        self.anthropic_api_key: Optional[str] = os.getenv("ANTHROPIC_API_KEY")
        self.gemini_api_key: Optional[str] = os.getenv("GEMINI_API_KEY")

        # Model configuration (litellm format)
        self.litellm_model: str = os.getenv(
            "LITELLM_MODEL", "openai/gpt-4o"
        )

        # MCP Server URL
        self.mcp_sse_url: str = os.getenv(
            "MCP_SSE_URL", "http://mcp.svim.io:8080/sse"
        )

        # Wallet private key for trading
        self.wallet_private_key: Optional[str] = os.getenv("WALLET_PRIVATE_KEY")
        
        # Default blockchain to use for trading
        # Supported: ethereum, base, arbitrum, bnb, solana
        self.default_blockchain: str = os.getenv(
            "DEFAULT_BLOCKCHAIN", "ethereum"
        ).lower()
        
        # Validate blockchain
        supported_chains = ["ethereum", "base", "arbitrum", "bnb", "solana"]
        if self.default_blockchain not in supported_chains:
            logger.warning(
                f"Invalid blockchain '{self.default_blockchain}', defaulting to 'ethereum'. "
                f"Supported chains: {', '.join(supported_chains)}"
            )
            self.default_blockchain = "ethereum"
        
        # Derived wallet addresses (computed on first access)
        self._wallet_addresses: Optional[dict[str, Optional[str]]] = None

    def validate(self) -> tuple[bool, Optional[str]]:
        """Validate configuration and return (is_valid, error_message)"""
        # Check if at least one API key is provided
        if not any([self.openai_api_key, self.anthropic_api_key, self.gemini_api_key]):
            return False, (
                "No LLM API key found. Please set at least one of: "
                "OPENAI_API_KEY, ANTHROPIC_API_KEY, or GEMINI_API_KEY in .env file"
            )

        # Check if model matches available API key
        model_provider = self.litellm_model.split("/")[0]
        if model_provider == "openai" and not self.openai_api_key:
            return False, "OPENAI_API_KEY is required for OpenAI models"
        if model_provider == "anthropic" and not self.anthropic_api_key:
            return False, "ANTHROPIC_API_KEY is required for Anthropic models"
        if model_provider == "gemini" and not self.gemini_api_key:
            return False, "GEMINI_API_KEY is required for Gemini models"

        return True, None

    def get_api_key_for_model(self) -> Optional[str]:
        """Get the appropriate API key for the configured model"""
        model_provider = self.litellm_model.split("/")[0]
        if model_provider == "openai":
            return self.openai_api_key
        elif model_provider == "anthropic":
            return self.anthropic_api_key
        elif model_provider == "gemini":
            return self.gemini_api_key
        return None

    def has_wallet(self) -> bool:
        """Check if wallet private key is configured"""
        return self.wallet_private_key is not None and len(self.wallet_private_key.strip()) > 0
    
    def get_wallet_addresses(self) -> dict[str, Optional[str]]:
        """
        Get wallet addresses derived from private key
        
        Returns:
            Dictionary with addresses for different chains
        """
        if not self.has_wallet():
            return {"ethereum": None, "solana": None, "address": None}
        
        if self._wallet_addresses is None:
            from .wallet_utils import derive_wallet_address
            
            # Derive addresses for each supported chain
            ethereum_address = None
            solana_address = None
            
            try:
                ethereum_address = derive_wallet_address(self.wallet_private_key, "ethereum")
            except Exception as e:
                logger.warning(f"Failed to derive Ethereum address: {e}")
            
            try:
                solana_address = derive_wallet_address(self.wallet_private_key, "solana")
            except Exception as e:
                logger.warning(f"Failed to derive Solana address: {e}")
            
            # Use default blockchain address as the main address
            default_address = None
            try:
                default_address = derive_wallet_address(self.wallet_private_key, self.default_blockchain)
            except Exception as e:
                logger.warning(f"Failed to derive address for {self.default_blockchain}: {e}")
                # Fallback to Ethereum if default fails
                default_address = ethereum_address
            
            self._wallet_addresses = {
                "ethereum": ethereum_address,
                "solana": solana_address,
                "address": default_address,
            }
        
        return self._wallet_addresses
    
    def get_wallet_address(self, chain: Optional[str] = None) -> Optional[str]:
        """
        Get wallet address for a specific chain or default
        
        Args:
            chain: Chain name ("ethereum", "solana") or None for default
            
        Returns:
            Wallet address string or None
        """
        addresses = self.get_wallet_addresses()
        if chain:
            return addresses.get(chain.lower())
        return addresses.get("address")


# Global config instance
config = Config()
