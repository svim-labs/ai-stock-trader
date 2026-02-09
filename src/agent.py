"""Agent that orchestrates LLM and MCP tool calling"""

import json
import logging
import re
from typing import Any, Optional

import litellm
from litellm import acompletion

from .config import Config
from .mcp_client import MCPClient
from .wallet_utils import sign_transaction_tool
from .rate_limiter import RateLimiter

logger = logging.getLogger(__name__)


class TradingAgent:
    """AI Agent that uses LLM and MCP tools for stock trading"""

    def __init__(self, mcp_client: MCPClient, config: Config):
        """
        Initialize the trading agent

        Args:
            mcp_client: Connected MCP client instance
            config: Configuration instance
        """
        self.mcp_client = mcp_client
        self.config = config
        self.messages: list[dict[str, Any]] = []
        self.rate_limiter = RateLimiter(max_retries=3, base_delay=1.0)
        # Track recent create_order result for automatic injection
        self._last_create_order_result: Optional[dict[str, Any]] = None
        
        # Add system message about wallet configuration
        if config.has_wallet():
            # Derive wallet addresses
            addresses = config.get_wallet_addresses()
            wallet_info_parts = []
            
            if addresses.get("ethereum"):
                wallet_info_parts.append(f"Ethereum address: {addresses['ethereum']}")
            if addresses.get("solana"):
                wallet_info_parts.append(f"Solana address: {addresses['solana']}")
            if addresses.get("address"):
                wallet_info_parts.append(f"Default wallet address: {addresses['address']}")
            
            wallet_info = "\n".join(wallet_info_parts) if wallet_info_parts else "Wallet configured"
            
            system_message = (
                "You are a stock trading agent. A wallet is already configured and will be automatically "
                "used for trading operations. You do NOT need to ask the user for wallet information. "
                "The wallet details are:\n"
                f"{wallet_info}\n\n"
                f"Default blockchain: {config.default_blockchain.upper()}\n\n"
                "When calling trading tools, both the wallet address and private key will be automatically "
                "provided. Just proceed with the trading operation when requested by the user. "
                "Do not ask for wallet address or private key - they are already configured.\n\n"
                "IMPORTANT: When create_order or similar tools return a transaction object that needs to be signed, "
                "you MUST call the sign_transaction tool to sign it before the transaction can be executed. "
                "The sign_transaction tool supports Ethereum, Base, Arbitrum, BNB Chain, and Solana. "
                f"When calling sign_transaction, use '{config.default_blockchain}' as the default chain unless the user "
                "specifically requests a different blockchain. After signing, use the signed transaction to execute the trade.\n\n"
                "AUTOMATIC TRANSACTION INJECTION: The agent automatically tracks the result from create_order and will "
                "automatically inject it into sign_transaction or submit_order if the transaction parameter is missing. "
                "However, you should still explicitly pass the transaction parameter when calling these tools for clarity.\n\n"
                "CRITICAL - NONCE HANDLING: The create_order tool returns a transaction object that includes a 'nonce' field. "
                "You MUST pass the COMPLETE transaction object (including the nonce field) to sign_transaction. "
                "Do NOT modify, remove, or ignore the nonce value returned by create_order. "
                "The nonce is critical for transaction ordering and must be used exactly as provided by create_order. "
                "When calling sign_transaction, pass the entire transaction object from create_order without any modifications.\n\n"
                "CRITICAL: Tools like submit_order, execute_order, send_transaction, or broadcast work with ALREADY-SIGNED "
                "transactions. These tools should receive the signed transaction data from sign_transaction. "
                "When calling submit_order, pass the ENTIRE result from sign_transaction, which includes: "
                "rawTransaction (the signed transaction hex), hash, and the transaction object (which includes nonce and all other fields). "
                "Do NOT reconstruct the transaction - use the complete result from sign_transaction. "
                "Never send private keys to these tools - they only need the signed transaction data.\n\n"
                "CRITICAL SECURITY RULE: NEVER send, share, display, or expose the wallet private key to anyone, "
                "including the user, in any form or context. The private key is only used internally for signing "
                "transactions and must remain completely confidential. If asked about the private key, politely decline "
                "and explain that it cannot be shared for security reasons. Only share wallet addresses (public keys) "
                "if needed, never the private key."
            )
            self.messages.append({"role": "system", "content": system_message})

    async def process_query(self, query: str) -> str:
        """
        Process a user query through the agent loop

        Args:
            query: User's natural language query

        Returns:
            Final response from the agent
        """
        # Add user message
        self.messages.append({"role": "user", "content": query})

        # Get tools in LLM-compatible format
        tools = self.mcp_client.get_tools_for_llm()
        
        # Add signing tool if wallet is configured
        if self.config.has_wallet():
            signing_tool = {
                "type": "function",
                "function": {
                    "name": "sign_transaction",
                    "description": (
                        f"Sign a transaction for blockchain execution. Use this after create_order returns a transaction. "
                        f"Supports Ethereum, Base, Arbitrum, BNB Chain, and Solana. "
                        f"Default blockchain is {self.config.default_blockchain} (can be overridden with 'chain' parameter). "
                        f"The wallet private key is automatically used - you don't need to provide it. "
                        f"IMPORTANT: Pass the COMPLETE transaction object from create_order, including the 'nonce' field. "
                        f"Do NOT modify or remove any fields from the transaction object - use it exactly as returned by create_order."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "transaction": {
                                "type": "object",
                                "description": "The transaction object returned by create_order or other trading tools",
                            },
                            "chain": {
                                "type": "string",
                                "enum": ["ethereum", "base", "arbitrum", "bnb", "solana"],
                                "description": f"The blockchain network to sign for (default: {self.config.default_blockchain})",
                            },
                        },
                        "required": ["transaction"],
                    },
                },
            }
            tools.append(signing_tool)

        # Maximum iterations to prevent infinite loops
        max_iterations = 10
        iteration = 0

        while iteration < max_iterations:
            iteration += 1
            logger.debug(f"Agent iteration {iteration}")

            # Call LLM with current messages and tools (with rate limiting)
            try:
                # For Gemini models, use 'google/' prefix instead of 'gemini/' to avoid Vertex AI issues
                model_name = self.config.litellm_model
                if model_name.startswith("gemini/"):
                    # Convert gemini/ to google/ to use Google AI Studio API instead of Vertex AI
                    model_name = model_name.replace("gemini/", "google/", 1)
                    logger.info(f"Converted model name from {self.config.litellm_model} to {model_name} to use Google AI Studio API")
                
                # Wrap LLM call with rate limiter
                async def _call_llm():
                    return await acompletion(
                        model=model_name,
                        messages=self.messages,
                        tools=tools if tools else None,
                        tool_choice="auto",
                    )
                
                response = await self.rate_limiter.execute_with_retry(_call_llm)
                
            except Exception as e:
                logger.error(f"Error calling LLM: {e}")
                error_msg = str(e)
                error_type = type(e).__name__
                
                # Check if it's still a rate limit error after retries
                is_rate_limit = (
                    "RateLimitError" in error_type or
                    "rate limit" in error_msg.lower() or
                    "rate_limit" in error_msg.lower() or
                    "429" in error_msg
                )
                
                if is_rate_limit:
                    return (
                        f"Rate limit error: The LLM API rate limit has been exceeded. "
                        f"Please wait a moment and try again. Error details: {error_msg[:200]}"
                    )
                
                # Provide helpful error message for Vertex AI issues
                if "Vertex AI" in error_msg or "transform_request" in error_msg:
                    return (
                        f"Error: Gemini model configuration issue. "
                        f"Please use 'google/gemini-1.5-flash' instead of 'gemini/gemini-1.5-flash' "
                        f"in your .env file to use Google AI Studio API instead of Vertex AI."
                    )
                
                return f"Error communicating with LLM: {error_msg}"

            # Extract response content
            # litellm returns OpenAI-compatible format
            choice = response.choices[0]
            message = choice.message

            # Build assistant message in OpenAI format
            assistant_message = {
                "role": "assistant",
                "content": message.content or "",
            }
            tool_calls_to_execute = []

            # Handle tool calls (OpenAI format)
            if hasattr(message, "tool_calls") and message.tool_calls:
                assistant_message["tool_calls"] = message.tool_calls
                tool_calls_to_execute = message.tool_calls

            # Add assistant message to history
            self.messages.append(assistant_message)

            # If no tool calls, return the text response
            if not tool_calls_to_execute:
                content = assistant_message.get("content", "")
                if isinstance(content, str):
                    final_response = content.strip()
                elif isinstance(content, list):
                    # Handle list content (shouldn't happen with OpenAI format, but handle it)
                    text_parts = [str(item) for item in content]
                    final_response = "\n".join(text_parts).strip()
                else:
                    final_response = str(content).strip()

                if final_response:
                    return final_response
                else:
                    return "I processed your request, but didn't receive a text response."

            # Execute tool calls
            tool_results = []
            
            for tool_call in tool_calls_to_execute:
                # Extract tool name and arguments from OpenAI format
                function = tool_call.get("function", {})
                tool_name = function.get("name", "")
                tool_args_str = function.get("arguments", "{}")

                # Parse arguments if it's a string
                try:
                    if isinstance(tool_args_str, str):
                        tool_args = json.loads(tool_args_str)
                    else:
                        tool_args = tool_args_str
                except json.JSONDecodeError as e:
                    logger.warning(f"Failed to parse tool arguments: {tool_args_str}")
                    logger.warning(f"JSON decode error: {e}")
                    tool_args = {}
                
                # Debug: Log tool_args for sign_transaction
                if tool_name == "sign_transaction":
                    logger.info(f"sign_transaction tool_args keys: {list(tool_args.keys())}")
                    logger.info(f"sign_transaction tool_args: {json.dumps(tool_args, indent=2, default=str)}")

                # Automatically inject create_order result if needed
                # Check if this tool needs transaction data and if we have a recent create_order result
                tools_that_need_transaction = [
                    "sign_transaction", "signTransaction", "sign-transaction",
                    "submit_order", "submitOrder", "submit-order",
                    "execute_order", "executeOrder", "execute-order",
                ]
                
                if any(tool_name.lower() == tool.lower() for tool in tools_that_need_transaction):
                    # Check if transaction parameter is missing or empty
                    needs_transaction = False
                    transaction_param_names = ["transaction", "tx", "txn", "transaction_data", "transactionData"]
                    
                    for param_name in transaction_param_names:
                        if param_name in tool_args:
                            # Check if it's empty or None
                            if not tool_args[param_name] or tool_args[param_name] == {}:
                                needs_transaction = True
                                break
                        else:
                            # Parameter doesn't exist
                            if param_name == "transaction":  # Only check primary parameter name
                                needs_transaction = True
                    
                    # If transaction is missing and we have a recent create_order result, inject it
                    if needs_transaction and self._last_create_order_result:
                        # Try to parse the create_order result if it's a string
                        create_order_tx = self._last_create_order_result
                        if isinstance(create_order_tx, str):
                            try:
                                create_order_tx = json.loads(create_order_tx)
                            except json.JSONDecodeError:
                                # If it's not JSON, try to extract JSON from the string
                                pass
                        
                        # Add transaction to tool_args
                        if "transaction" not in tool_args or not tool_args.get("transaction"):
                            tool_args["transaction"] = create_order_tx
                            logger.info(f"Automatically injected create_order result into {tool_name} tool_args")
                        elif isinstance(create_order_tx, dict) and isinstance(tool_args.get("transaction"), dict):
                            # Merge missing fields from create_order into existing transaction
                            existing_tx = tool_args["transaction"]
                            for key, value in create_order_tx.items():
                                if key not in existing_tx or not existing_tx[key]:
                                    existing_tx[key] = value
                            logger.info(f"Automatically merged create_order result into {tool_name} transaction parameter")

                # Automatically add wallet information to trading-related tool calls
                # Check if this is a trading operation that might need the wallet
                trading_keywords = ["buy", "sell", "trade", "order", "swap", "transfer", "deposit", "withdraw", "execute"]
                is_trading_operation = any(keyword in tool_name.lower() for keyword in trading_keywords)
                
                # Tools that should NOT receive private key (they work with already-signed transactions)
                tools_that_dont_need_private_key = [
                    "submit_order", "submitOrder", "submit-order",
                    "execute_order", "executeOrder", "execute-order",
                    "send_transaction", "sendTransaction", "send-transaction",
                    "broadcast", "submit_transaction", "submitTransaction"
                ]
                tool_needs_private_key = not any(
                    excluded in tool_name.lower() for excluded in tools_that_dont_need_private_key
                )
                
                # If wallet is configured and this is a trading operation, add wallet info
                # But skip tools that work with signed transactions (they don't need private key)
                if is_trading_operation and self.config.has_wallet() and tool_needs_private_key:
                    # Get wallet addresses
                    addresses = self.config.get_wallet_addresses()
                    
                    # Check tool definition to see what parameters it expects
                    tool_def = None
                    for tool in self.mcp_client.tools:
                        if tool.name == tool_name:
                            tool_def = tool
                            break
                    
                    # Common parameter names for wallet/private key/address
                    wallet_param_names = [
                        "private_key", "privateKey", "private-key",
                        "wallet_private_key", "walletPrivateKey", "wallet-private-key",
                        "wallet_address", "walletAddress", "wallet-address",
                        "wallet", "address", "from_address", "fromAddress",
                        "from", "sender", "sender_address", "senderAddress"
                    ]
                    
                    # Get tool schema properties if available
                    tool_properties = {}
                    if tool_def and hasattr(tool_def, 'inputSchema'):
                        schema = tool_def.inputSchema
                        if hasattr(schema, 'get') and isinstance(schema, dict):
                            tool_properties = schema.get("properties", {})
                        elif hasattr(schema, 'properties'):
                            props = schema.properties
                            if isinstance(props, dict):
                                tool_properties = props
                            elif hasattr(props, '__dict__'):
                                tool_properties = props.__dict__
                    
                    # Add wallet address if tool expects it
                    address_param_names = ["wallet_address", "walletAddress", "wallet-address", 
                                         "address", "from_address", "fromAddress", "from", 
                                         "sender", "sender_address", "senderAddress"]
                    for param_name in address_param_names:
                        if param_name in tool_properties and param_name not in tool_args:
                            # Use Ethereum address as default, fallback to Solana or default address
                            address = addresses.get("ethereum") or addresses.get("solana") or addresses.get("address")
                            if address:
                                tool_args[param_name] = address
                                logger.info(f"Added wallet address '{address[:10]}...' as '{param_name}' to tool call: {tool_name}")
                                break
                    
                    # Add private key if tool expects it (but NOT for tools that work with signed transactions)
                    if tool_needs_private_key:
                        private_key_param_names = ["private_key", "privateKey", "private-key",
                                                 "wallet_private_key", "walletPrivateKey", "wallet-private-key"]
                        for param_name in private_key_param_names:
                            if param_name in tool_properties and param_name not in tool_args:
                                tool_args[param_name] = self.config.wallet_private_key
                                logger.info(f"Added wallet private key as '{param_name}' to tool call: {tool_name}")
                                break
                        
                        # If no specific parameters found in schema, add common ones
                        if not any(param in tool_args for param in wallet_param_names):
                            # Add address and private key with common names
                            default_address = addresses.get("address")
                            if default_address:
                                tool_args["wallet_address"] = default_address
                                logger.info(f"Added default wallet address '{default_address[:10]}...' to tool call: {tool_name}")
                            tool_args["private_key"] = self.config.wallet_private_key
                            logger.info(f"Added wallet private key to tool call: {tool_name}")
                    else:
                        # For tools that work with signed transactions, only add address if needed
                        logger.debug(f"Tool '{tool_name}' works with signed transactions - skipping private key injection")
                        # Still add address if tool expects it
                        address_param_names = ["wallet_address", "walletAddress", "wallet-address", 
                                             "address", "from_address", "fromAddress", "from", 
                                             "sender", "sender_address", "senderAddress"]
                        for param_name in address_param_names:
                            if param_name in tool_properties and param_name not in tool_args:
                                address = addresses.get("ethereum") or addresses.get("solana") or addresses.get("address")
                                if address:
                                    tool_args[param_name] = address
                                    logger.info(f"Added wallet address '{address[:10]}...' as '{param_name}' to tool call: {tool_name}")
                                    break

                logger.info(f"Executing tool: {tool_name} with args: {list(tool_args.keys())}")  # Log keys only, not values

                try:
                    # Handle signing tool locally (not via MCP)
                    if tool_name == "sign_transaction":
                        if not self.config.has_wallet():
                            raise ValueError("Wallet private key not configured. Cannot sign transaction.")
                        
                        # Check if transaction is provided
                        if "transaction" not in tool_args:
                            error_msg = (
                                f"Missing 'transaction' parameter in sign_transaction call. "
                                f"Available parameters: {list(tool_args.keys())}. "
                                f"Please ensure the LLM passes the complete transaction object from create_order."
                            )
                            logger.error(error_msg)
                            raise ValueError(error_msg)
                        
                        # Use default blockchain from config if not specified
                        chain = tool_args.get("chain") or self.config.default_blockchain
                        transaction = tool_args.get("transaction", {})
                        
                        if not transaction:
                            error_msg = (
                                f"Transaction parameter is empty. "
                                f"Please ensure the LLM passes the complete transaction object from create_order."
                            )
                            logger.error(error_msg)
                            raise ValueError(error_msg)
                        
                        logger.info(f"Signing transaction for chain: {chain} (default: {self.config.default_blockchain})")
                        logger.info(f"Transaction keys: {list(transaction.keys()) if isinstance(transaction, dict) else 'Not a dict'}")
                        signed_tx = sign_transaction_tool(
                            transaction=transaction,
                            chain=chain,
                            private_key=self.config.wallet_private_key,
                        )
                        
                        # Ensure all values are JSON-serializable
                        # IMPORTANT: Remove any private key fields from the result before sending to LLM
                        serializable_result = {}
                        private_key_fields = ["private_key", "privateKey", "private-key", 
                                            "wallet_private_key", "walletPrivateKey", "wallet-private-key"]
                        
                        for key, value in signed_tx.items():
                            # Never include private key in response
                            if key.lower() in [pkf.lower() for pkf in private_key_fields]:
                                logger.warning(f"Filtered out private key field '{key}' from signing result")
                                continue
                            
                            if isinstance(value, bytes):
                                serializable_result[key] = value.hex()
                            elif isinstance(value, (int, str, bool, type(None))):
                                serializable_result[key] = value
                            elif isinstance(value, dict):
                                # Recursively serialize nested dicts and filter private keys
                                nested_dict = self._make_json_serializable(value)
                                # Remove any private key fields from nested dict
                                for pkf in private_key_fields:
                                    nested_dict.pop(pkf, None)
                                    nested_dict.pop(pkf.lower(), None)
                                serializable_result[key] = nested_dict
                            elif hasattr(value, 'hex'):  # HexBytes or similar
                                serializable_result[key] = value.hex()
                            else:
                                serializable_result[key] = str(value)
                        
                        # Format result as string for LLM (private keys already filtered)
                        tool_result = json.dumps(serializable_result, indent=2)
                    else:
                        # Call tool via MCP client
                        tool_result = await self.mcp_client.call_tool(tool_name, tool_args)
                        
                        # Track create_order result for automatic injection into subsequent tools
                        if tool_name.lower() in ["create_order", "createorder", "create-order"]:
                            try:
                                # Parse the result if it's a JSON string
                                if isinstance(tool_result, str):
                                    try:
                                        parsed_result = json.loads(tool_result)
                                        # Extract transaction object if it exists
                                        if isinstance(parsed_result, dict):
                                            # Check if result contains transaction directly or nested
                                            if "transaction" in parsed_result:
                                                self._last_create_order_result = parsed_result["transaction"]
                                            elif any(key in parsed_result for key in ["to", "data", "nonce", "chainId"]):
                                                # Looks like transaction object itself (common format from create_order)
                                                self._last_create_order_result = parsed_result
                                            else:
                                                # Store the whole result
                                                self._last_create_order_result = parsed_result
                                        else:
                                            self._last_create_order_result = parsed_result
                                    except json.JSONDecodeError:
                                        # Not JSON, try to extract JSON from the string
                                        # Sometimes the result might be wrapped in text
                                        import re
                                        json_match = re.search(r'\{.*\}', tool_result, re.DOTALL)
                                        if json_match:
                                            try:
                                                parsed_result = json.loads(json_match.group())
                                                if isinstance(parsed_result, dict):
                                                    if "transaction" in parsed_result:
                                                        self._last_create_order_result = parsed_result["transaction"]
                                                    elif any(key in parsed_result for key in ["to", "data", "nonce", "chainId"]):
                                                        self._last_create_order_result = parsed_result
                                                    else:
                                                        self._last_create_order_result = parsed_result
                                                else:
                                                    self._last_create_order_result = parsed_result
                                            except json.JSONDecodeError:
                                                self._last_create_order_result = tool_result
                                        else:
                                            self._last_create_order_result = tool_result
                                else:
                                    self._last_create_order_result = tool_result
                                
                                logger.info(f"Cached create_order result for automatic injection into subsequent tools")
                                logger.debug(f"Cached transaction keys: {list(self._last_create_order_result.keys()) if isinstance(self._last_create_order_result, dict) else 'Not a dict'}")
                            except Exception as e:
                                logger.warning(f"Failed to cache create_order result: {e}")

                    # Add tool result to message history (OpenAI format)
                    tool_call_id = tool_call.get("id") or f"call_{iteration}_{len(tool_results)}"
                    tool_results.append({
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "name": tool_name,
                        "content": tool_result,
                    })
                except Exception as e:
                    logger.error(f"Error executing tool {tool_name}: {e}")
                    tool_call_id = tool_call.get("id") or f"call_{iteration}_{len(tool_results)}"
                    tool_results.append({
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "name": tool_name,
                        "content": f"Error executing tool: {str(e)}",
                    })

            # Add tool results to message history (OpenAI format uses separate messages)
            self.messages.extend(tool_results)

            # Continue loop to get LLM's response to tool results

        # If we've exceeded max iterations, return a message
        return (
            "I've processed your request through multiple steps, but reached the maximum "
            "iteration limit. Please check the conversation history above for details."
        )

    def reset_conversation(self):
        """Reset the conversation history"""
        self.messages = []
        logger.info("Conversation history reset")

    def get_conversation_length(self) -> int:
        """Get the number of messages in the conversation"""
        return len(self.messages)
    
    def _make_json_serializable(self, obj: Any) -> Any:
        """
        Recursively convert an object to JSON-serializable format
        Also filters out any private key fields for security
        
        Args:
            obj: Object to convert
            
        Returns:
            JSON-serializable object (with private keys removed)
        """
        # List of private key field names to filter out
        private_key_fields = ["private_key", "privateKey", "private-key", 
                            "wallet_private_key", "walletPrivateKey", "wallet-private-key"]
        
        if isinstance(obj, bytes):
            return obj.hex()
        elif isinstance(obj, (int, str, bool, type(None))):
            return obj
        elif isinstance(obj, dict):
            result = {}
            for k, v in obj.items():
                # Skip private key fields
                if k.lower() in [pkf.lower() for pkf in private_key_fields]:
                    logger.debug(f"Filtered out private key field '{k}' from JSON serialization")
                    continue
                result[k] = self._make_json_serializable(v)
            return result
        elif isinstance(obj, (list, tuple)):
            return [self._make_json_serializable(item) for item in obj]
        elif hasattr(obj, 'hex'):  # HexBytes or similar
            return obj.hex()
        else:
            return str(obj)
