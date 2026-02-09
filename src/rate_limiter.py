"""Rate limiter for LLM API calls"""

import asyncio
import logging
import re
import time
from typing import Optional

logger = logging.getLogger(__name__)


class RateLimiter:
    """Rate limiter with automatic retry and backoff for LLM API calls"""

    def __init__(self, max_retries: int = 3, base_delay: float = 1.0):
        """
        Initialize rate limiter
        
        Args:
            max_retries: Maximum number of retries for rate-limited requests
            base_delay: Base delay in seconds for exponential backoff
        """
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.last_request_time: float = 0.0
        self.min_request_interval: float = 0.0  # Minimum time between requests

    def parse_retry_after(self, error_message: str) -> Optional[float]:
        """
        Parse retry-after time from error message
        
        Args:
            error_message: Error message from LLM API
            
        Returns:
            Seconds to wait, or None if not found
        """
        # Try to find "try again in X.XXXs" pattern
        patterns = [
            r"try again in ([\d.]+)s",
            r"retry after ([\d.]+)s",
            r"wait ([\d.]+)s",
            r"in ([\d.]+) seconds",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, error_message, re.IGNORECASE)
            if match:
                try:
                    return float(match.group(1))
                except ValueError:
                    continue
        
        return None

    async def wait_for_rate_limit(self, retry_after: Optional[float] = None, attempt: int = 0):
        """
        Wait for rate limit to reset
        
        Args:
            retry_after: Specific time to wait (from error message)
            attempt: Current retry attempt number
        """
        if retry_after:
            wait_time = retry_after
            logger.info(f"Rate limit reached. Waiting {wait_time:.2f} seconds (from API response)...")
        else:
            # Exponential backoff
            wait_time = self.base_delay * (2 ** attempt)
            logger.info(f"Rate limit reached. Waiting {wait_time:.2f} seconds (exponential backoff, attempt {attempt + 1})...")
        
        # Add a small buffer
        wait_time += 0.5
        
        await asyncio.sleep(wait_time)

    async def execute_with_retry(self, func, *args, **kwargs):
        """
        Execute a function with automatic retry on rate limit errors
        
        Args:
            func: Async function to execute
            *args: Positional arguments for func
            **kwargs: Keyword arguments for func
            
        Returns:
            Result from func
            
        Raises:
            Exception: If max retries exceeded or non-rate-limit error
        """
        last_error = None
        
        for attempt in range(self.max_retries + 1):
            try:
                # Ensure minimum interval between requests
                if self.min_request_interval > 0:
                    time_since_last = time.time() - self.last_request_time
                    if time_since_last < self.min_request_interval:
                        await asyncio.sleep(self.min_request_interval - time_since_last)
                
                self.last_request_time = time.time()
                
                # Execute the function
                result = await func(*args, **kwargs)
                
                # Success - reset any rate limit tracking
                return result
                
            except Exception as e:
                error_str = str(e)
                error_type = type(e).__name__
                
                # Check if it's a rate limit error
                is_rate_limit = (
                    "RateLimitError" in error_type or
                    "rate limit" in error_str.lower() or
                    "rate_limit" in error_str.lower() or
                    "429" in error_str or
                    "too many requests" in error_str.lower()
                )
                
                if is_rate_limit and attempt < self.max_retries:
                    # Parse retry-after time from error message
                    retry_after = self.parse_retry_after(error_str)
                    
                    # Log the rate limit error
                    logger.warning(
                        f"Rate limit error (attempt {attempt + 1}/{self.max_retries + 1}): {error_str[:200]}"
                    )
                    
                    # Wait before retrying
                    await self.wait_for_rate_limit(retry_after, attempt)
                    
                    last_error = e
                    continue
                else:
                    # Not a rate limit error, or max retries exceeded
                    raise
        
        # If we get here, all retries failed
        raise last_error or Exception("Max retries exceeded")

    def set_min_request_interval(self, seconds: float):
        """
        Set minimum time interval between requests
        
        Args:
            seconds: Minimum seconds between requests
        """
        self.min_request_interval = seconds
        logger.info(f"Set minimum request interval to {seconds:.2f} seconds")
