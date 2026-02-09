"""Main CLI entry point for the AI Stock Trading Agent"""

import asyncio
import logging
import socket
import sys
from typing import Optional
from urllib.parse import urlparse

import httpx
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text

from .agent import TradingAgent
from .config import Config, config
from .mcp_client import MCPClient

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

console = Console()


def print_banner():
    """Print welcome banner"""
    banner = """
    ╔═══════════════════════════════════════════════════════════╗
    ║         AI Stock Trading Agent via MCP                    ║
    ║         Natural Language Stock Trading Interface           ║
    ╚═══════════════════════════════════════════════════════════╝
    """
    console.print(banner, style="bold cyan")


def print_tools_table(tools: list):
    """Print available tools in a formatted table"""
    table = Table(title="Available Trading Tools", show_header=True, header_style="bold magenta")
    table.add_column("Name", style="cyan", no_wrap=True)
    table.add_column("Description", style="white")

    for tool in tools:
        description = tool.description or "No description"
        # Truncate long descriptions
        if len(description) > 80:
            description = description[:77] + "..."
        table.add_row(tool.name, description)

    console.print(table)


def print_help():
    """Print help message"""
    help_text = """
    [bold cyan]Available Commands:[/bold cyan]
    
    [green]/quit[/green] or [green]/exit[/green]  - Exit the application
    [green]/help[/green]                         - Show this help message
    [green]/tools[/green]                        - List available trading tools
    [green]/model <name>[/green]                 - Change LLM model (e.g., /model openai/gpt-4o)
    [green]/reset[/green]                        - Reset conversation history
    [green]/clear[/green]                        - Clear screen
    
    [bold yellow]Example Queries:[/bold yellow]
    • "I want to buy 1 MSFT with 100 USDC"
    • "Show me my portfolio"
    • "What's the current price of AAPL?"
    """
    console.print(Panel(help_text, title="Help", border_style="blue"))


async def test_connection(url: str) -> tuple[bool, str]:
    """
    Test connection to MCP server
    
    Returns:
        Tuple of (success, message)
    """
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname
        port = parsed.port or 80
        
        # Test DNS resolution
        try:
            ip = socket.gethostbyname(hostname)
            dns_msg = f"DNS resolved: {hostname} -> {ip}"
        except socket.gaierror:
            return False, f"DNS resolution failed for {hostname}"
        
        # Test TCP connection
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(5)
            result = sock.connect_ex((hostname, port))
            sock.close()
            if result == 0:
                tcp_msg = f"TCP connection to {hostname}:{port} successful"
            else:
                return False, f"TCP connection to {hostname}:{port} failed (error code: {result})"
        except Exception as e:
            return False, f"TCP connection test failed: {e}"
        
        # Test HTTP connection
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(url)
                http_msg = f"HTTP GET returned status {response.status_code}"
                return True, f"{dns_msg}\n{tcp_msg}\n{http_msg}"
        except httpx.TimeoutException:
            return False, f"HTTP request timed out after 10 seconds"
        except Exception as e:
            return False, f"HTTP request failed: {e}"
            
    except Exception as e:
        return False, f"Connection test error: {e}"


async def main():
    """Main entry point"""
    print_banner()

    # Validate configuration
    is_valid, error_msg = config.validate()
    if not is_valid:
        console.print(f"[bold red]Configuration Error:[/bold red] {error_msg}")
        console.print("\nPlease check your .env file and ensure at least one API key is set.")
        sys.exit(1)

    console.print(f"[green]✓[/green] Using model: [cyan]{config.litellm_model}[/cyan]")
    console.print(f"[green]✓[/green] MCP Server: [cyan]{config.mcp_sse_url}[/cyan]")
    console.print(f"[green]✓[/green] Default blockchain: [cyan]{config.default_blockchain.upper()}[/cyan]")
    if config.has_wallet():
        # Derive and display wallet addresses
        addresses = config.get_wallet_addresses()
        console.print(f"[green]✓[/green] Wallet configured")
        if addresses.get("ethereum"):
            console.print(f"  Ethereum address: [cyan]{addresses['ethereum']}[/cyan]")
        if addresses.get("solana"):
            console.print(f"  Solana address: [cyan]{addresses['solana']}[/cyan]")
        if not addresses.get("ethereum") and not addresses.get("solana"):
            console.print(f"  [yellow]⚠[/yellow] Could not derive wallet address from private key")
    else:
        console.print(f"[yellow]⚠[/yellow] No wallet configured - trading operations may require manual key input")
    console.print()

    # Connect to MCP server
    mcp_client = MCPClient(config.mcp_sse_url)
    try:
        console.print(f"[yellow]Connecting to MCP server at [cyan]{config.mcp_sse_url}[/cyan]...[/yellow]")
        console.print("[dim]This may take a few seconds...[/dim]")
        # Use longer timeouts for initial connection
        tools = await mcp_client.connect(timeout=30.0, sse_read_timeout=300.0)
        console.print(f"[green]✓[/green] Connected successfully! Found [cyan]{len(tools)}[/cyan] tools.\n")

        if tools:
            print_tools_table(tools)
            console.print()

    except Exception as e:
        error_msg = str(e)
        console.print(f"[bold red]Failed to connect to MCP server[/bold red]")
        console.print(f"[red]Error:[/red] {error_msg}\n")
        
        # Run connection diagnostics
        console.print("[yellow]Running connection diagnostics...[/yellow]")
        success, diag_msg = await test_connection(config.mcp_sse_url)
        if success:
            console.print(f"[green]✓[/green] {diag_msg}")
        else:
            console.print(f"[red]✗[/red] {diag_msg}")
        console.print()
        
        # Provide helpful diagnostics
        if "nodename nor servname provided" in error_msg or "not known" in error_msg:
            console.print("[yellow]Diagnosis:[/yellow] DNS resolution failed - cannot resolve hostname")
            console.print(f"[yellow]Troubleshooting:[/yellow]")
            console.print(f"  1. Check if the URL is correct: [cyan]{config.mcp_sse_url}[/cyan]")
            console.print(f"  2. Verify the MCP server is accessible from your network")
            console.print(f"  3. Try accessing the URL in a browser or with curl:")
            console.print(f"     [dim]curl {config.mcp_sse_url}[/dim]")
            console.print(f"  4. If using a custom server, ensure DNS is configured correctly")
            console.print(f"  5. If the server requires VPN or special network access, ensure you're connected")
            console.print(f"  6. Try using the IP address instead of hostname if DNS is the issue:")
            console.print(f"     [dim]MCP_SSE_URL=http://<IP_ADDRESS>:8080/sse[/dim]")
            console.print(f"  7. Check your DNS settings or try using a different DNS server (e.g., 8.8.8.8)")
        elif "Connection refused" in error_msg or "refused" in error_msg.lower():
            console.print("[yellow]Diagnosis:[/yellow] Connection refused - server may be down or port blocked")
            console.print(f"[yellow]Troubleshooting:[/yellow]")
            console.print(f"  1. Verify the MCP server is running")
            console.print(f"  2. Check if port 8080 is accessible")
            console.print(f"  3. Ensure firewall/network allows connections")
        elif "timeout" in error_msg.lower():
            console.print("[yellow]Diagnosis:[/yellow] Connection timeout - server not responding")
            console.print(f"[yellow]Troubleshooting:[/yellow]")
            console.print(f"  1. Check network connectivity")
            console.print(f"  2. Verify the server is running and accessible")
        
        logger.exception("Connection error")
        console.print(f"\n[yellow]You can update the MCP server URL in your .env file:[/yellow]")
        console.print(f"[dim]MCP_SSE_URL=http://your-server:port/sse[/dim]\n")
        sys.exit(1)

    # Create agent
    agent = TradingAgent(mcp_client, config)

    # Print help
    print_help()
    console.print("\n[bold green]Ready![/bold green] Type your query or use /help for commands.\n")

    # Main chat loop
    while True:
        try:
            # Get user input
            user_input = Prompt.ask("[bold cyan]You[/bold cyan]").strip()

            if not user_input:
                continue

            # Handle commands
            if user_input.lower() in ["/quit", "/exit", "quit", "exit"]:
                console.print("\n[yellow]Goodbye![/yellow]")
                break

            elif user_input.lower() == "/help":
                print_help()
                continue

            elif user_input.lower() == "/tools":
                print_tools_table(tools)
                continue

            elif user_input.lower().startswith("/model"):
                parts = user_input.split(maxsplit=1)
                if len(parts) < 2:
                    console.print("[red]Usage: /model <model_name>[/red]")
                    console.print(f"Current model: [cyan]{config.litellm_model}[/cyan]")
                else:
                    new_model = parts[1]
                    # Validate model has API key
                    model_provider = new_model.split("/")[0]
                    if model_provider == "openai" and not config.openai_api_key:
                        console.print("[red]OPENAI_API_KEY is required for OpenAI models[/red]")
                    elif model_provider == "anthropic" and not config.anthropic_api_key:
                        console.print("[red]ANTHROPIC_API_KEY is required for Anthropic models[/red]")
                    elif model_provider == "gemini" and not config.gemini_api_key:
                        console.print("[red]GEMINI_API_KEY is required for Gemini models[/red]")
                    else:
                        config.litellm_model = new_model
                        console.print(f"[green]✓[/green] Model changed to: [cyan]{new_model}[/cyan]")
                continue

            elif user_input.lower() == "/reset":
                agent.reset_conversation()
                console.print("[green]✓[/green] Conversation history reset")
                continue

            elif user_input.lower() == "/clear":
                console.clear()
                print_banner()
                continue

            # Process query
            console.print("\n[yellow]Processing...[/yellow]\n")

            try:
                response = await agent.process_query(user_input)

                # Display response with markdown rendering
                console.print(Panel(
                    Markdown(response),
                    title="[bold green]Agent[/bold green]",
                    border_style="green",
                ))
                console.print()

            except KeyboardInterrupt:
                console.print("\n[yellow]Interrupted by user[/yellow]")
                continue
            except Exception as e:
                console.print(f"[bold red]Error:[/bold red] {e}")
                logger.exception("Error processing query")
                console.print()

        except KeyboardInterrupt:
            console.print("\n[yellow]Goodbye![/yellow]")
            break
        except EOFError:
            console.print("\n[yellow]Goodbye![/yellow]")
            break

    # Cleanup
    try:
        await mcp_client.close()
    except Exception as e:
        logger.error(f"Error closing MCP client: {e}")


if __name__ == "__main__":
    asyncio.run(main())
