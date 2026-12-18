import datetime
import email.utils
import logging
import time
import socket
import ipaddress
import urllib.parse
from urllib.parse import urlparse, urljoin
import httpx
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional, Tuple

from api.constants import (
    ALLOWED_PORTS,
    ALLOWED_SCHEMES,
    MAX_REDIRECTS,
    BLOCKED_IP_NETWORKS,
    SSRF_BLOCKED_HOSTNAMES,
    SSRF_BLOCKED_HOSTNAME_SUFFIXES,
)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 RESII-Career-Engine/1.0"

def is_safe_external_url(url: str) -> Tuple[bool, str]:
    """
    Validates that a URL is a legitimate, publicly routable external HTTP/HTTPS address.
    Defends against Server-Side Request Forgery (SSRF) targeting loopback, private networks,
    cloud instance metadata endpoints (169.254.169.254), non-standard ports, and IPv4-mapped IPv6.
    """
    if not url or not isinstance(url, str):
        return False, "URL is empty or invalid"

    try:
        parsed = urlparse(url.strip())
    except Exception as e:
        return False, f"Malformed URL: {e}"

    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        return False, f"Unsupported scheme: {parsed.scheme}. Only HTTP and HTTPS permitted."

    # Validate port restrictions (only ports 80 and 443 allowed)
    port = parsed.port
    if port is not None and port not in ALLOWED_PORTS:
        return False, f"Port {port} is not permitted. Only ports 80 and 443 are allowed."

    host = parsed.hostname
    if not host:
        return False, "URL contains no hostname"

    host_lower = host.lower().strip("[]")
    if (
        host_lower in SSRF_BLOCKED_HOSTNAMES
        or host_lower.endswith(SSRF_BLOCKED_HOSTNAME_SUFFIXES)
    ):
        return False, "Access to private or local network resources is strictly forbidden"

    # Resolve all DNS A and AAAA records for the hostname
    target_port = port or (443 if scheme == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(host_lower, target_port, proto=socket.IPPROTO_TCP)
        if not addr_info:
            return False, "Hostname did not resolve to any IP address"

        for entry in addr_info:
            ip_str = entry[4][0]
            ip_obj = ipaddress.ip_address(ip_str)

            # Check IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1)
            if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
                mapped_v4 = ip_obj.ipv4_mapped
                for net in BLOCKED_IP_NETWORKS:
                    if isinstance(net, ipaddress.IPv4Network) and mapped_v4 in net:
                        return False, f"Target host resolves to restricted IPv4-mapped address ({mapped_v4})"

            for net in BLOCKED_IP_NETWORKS:
                if ip_obj in net:
                    return False, f"Target host resolves to restricted IP range ({ip_str})"
    except socket.gaierror:
        # If DNS cannot be resolved, flag as unresolvable
        return False, "Hostname could not be resolved"
    except Exception as e:
        return False, f"DNS validation error: {str(e)[:80]}"

    return True, "Safe"


class BaseJobConnector(ABC):
    """Abstract base connector for external job boards and aggregators with per-hop SSRF validation."""

    def __init__(self, timeout: Optional[float] = None, max_retries: Optional[int] = None):
        from api.config import settings
        self.timeout = timeout if timeout is not None else settings.jobs.CONNECTOR_REQUEST_TIMEOUT_SECONDS
        self.max_retries = max_retries if max_retries is not None else settings.jobs.CONNECTOR_MAX_RETRIES
        self._logger = logging.getLogger("resii.jobs_connectors")
        self.reset_telemetry()

    def reset_telemetry(self) -> None:
        self.requests_made: int = 0
        self.rate_limit_responses: int = 0
        self.retry_count: int = 0
        self.errors: List[str] = []

    def get_telemetry(self) -> Dict[str, Any]:
        return {
            "requests_made": self.requests_made,
            "rate_limit_responses": self.rate_limit_responses,
            "retry_count": self.retry_count,
            "errors": list(self.errors),
            "error_count": len(self.errors),
        }

    def _execute_bounded_request(
        self,
        method: str,
        initial_url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None
    ) -> httpx.Response:
        """
        Executes an HTTP request with per-hop SSRF validation.
        Manual redirect handling ensures every 301, 302, 303, 307, 308 destination
        is validated against is_safe_external_url BEFORE the connection is made.
        Sensitive headers (Authorization, Cookie) are stripped on cross-origin redirects.
        """
        current_url = initial_url
        req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if headers:
            req_headers.update(headers)

        req_timeout = timeout or self.timeout

        for hop in range(MAX_REDIRECTS + 1):
            is_safe, reason = is_safe_external_url(current_url)
            if not is_safe:
                raise ValueError(f"SSRF Protection: Blocked request to {current_url}: {reason}")

            # Never follow redirects automatically — inspect each hop explicitly
            with httpx.Client(timeout=req_timeout, follow_redirects=False) as client:
                if method.upper() == "HEAD":
                    resp = client.head(current_url, headers=req_headers)
                elif method.upper() == "GET":
                    req_params = params if hop == 0 else None
                    resp = client.get(current_url, params=req_params, headers=req_headers)
                else:
                    resp = client.request(method, current_url, params=params if hop == 0 else None, headers=req_headers)

            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location")
                if not location:
                    return resp

                # Safely resolve relative redirects against current_url
                next_url = urllib.parse.urljoin(current_url, location)

                # Cross-origin credential stripping
                curr_parsed = urllib.parse.urlparse(current_url)
                next_parsed = urllib.parse.urlparse(next_url)
                if (curr_parsed.scheme, curr_parsed.netloc) != (next_parsed.scheme, next_parsed.netloc):
                    req_headers.pop("Authorization", None)
                    req_headers.pop("Cookie", None)

                current_url = next_url
                continue

            return resp

        raise ValueError(f"SSRF Protection: Exceeded maximum allowed redirects ({MAX_REDIRECTS}) for {initial_url}")

    def _parse_retry_after(self, raw_header: Optional[str], default_delay: float) -> float:
        """Parses numeric or HTTP-date Retry-After headers safely within bounded worker limits."""
        if not raw_header:
            return default_delay
        raw_s = raw_header.strip()
        try:
            return min(5.0, max(0.05, float(raw_s)))
        except ValueError:
            pass
        try:
            dt = email.utils.parsedate_to_datetime(raw_s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            delta = (dt - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
            return min(5.0, max(0.05, delta))
        except Exception:
            return default_delay

    def _safe_json(self, resp: httpx.Response, url: str = "") -> Any:
        """Decodes JSON response safely, recording structured error telemetry on malformed payloads."""
        try:
            return resp.json()
        except Exception as e:
            msg = f"Malformed JSON from {url or 'connector'}: {str(e)[:120]}"
            self.errors.append(msg)
            self._logger.warning(msg)
            raise ValueError(msg) from e

    def _safe_get(self, url: str, params: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> httpx.Response:
        """Executes HTTP GET with bounded retries, Retry-After support, SSRF validation, and exponential backoff."""
        last_exc = None
        for attempt in range(self.max_retries + 1):
            try:
                self.requests_made += 1
                resp = self._execute_bounded_request("GET", url, params=params, headers=headers)
                if resp.status_code == 429:
                    self.rate_limit_responses += 1
                    self._logger.warning(f"HTTP 429 rate-limit from {url} (attempt {attempt + 1}/{self.max_retries + 1})")
                if resp.status_code in (429, 500, 502, 503, 504):
                    if attempt < self.max_retries:
                        self.retry_count += 1
                        default_delay = min(4.0, 0.5 * (2 ** attempt))
                        retry_after = resp.headers.get("Retry-After") if hasattr(resp, "headers") and resp.headers else None
                        delay = self._parse_retry_after(retry_after, default_delay)
                        time.sleep(delay)
                        continue
                    self.errors.append(f"HTTP {resp.status_code} from {url}")
                elif resp.status_code >= 400 and resp.status_code != 404:
                    self.errors.append(f"HTTP {resp.status_code} from {url}")
                return resp
            except (httpx.TimeoutException, httpx.NetworkError, httpx.RequestError) as e:
                last_exc = e
                if attempt < self.max_retries:
                    self.retry_count += 1
                    time.sleep(min(4.0, 0.5 * (2 ** attempt)))
                    continue
                self.errors.append(f"{type(e).__name__}: {str(e)[:120]}")
            except ValueError as ve:
                # SSRF or validation error must fail immediately without retrying
                self.errors.append(f"Validation/SSRF: {str(ve)[:120]}")
                raise ve
        if last_exc:
            raise last_exc
        raise RuntimeError(f"Request failed for {url}")

    @abstractmethod
    def fetch_jobs(self, board_token: str, **kwargs) -> List[Dict[str, Any]]:
        """Fetches raw job listing payloads from external source."""
        pass

    @abstractmethod
    def normalize_job(self, raw: Dict[str, Any], company_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Normalizes raw external payload into RESII JobListing schema."""
        pass

    def verify_job_url(self, url: str) -> Tuple[bool, int, str]:
        """Performs a lightweight verification check on a job application URL with SSRF guards."""
        is_safe, reason = is_safe_external_url(url)
        if not is_safe:
            return False, 400, f"Blocked unsafe URL: {reason}"

        try:
            from api.config import settings
            resp = self._execute_bounded_request("HEAD", url, timeout=settings.jobs.CONNECTOR_HEAD_TIMEOUT_SECONDS)
            if resp.status_code in (404, 410):
                return False, resp.status_code, "Job posting removed or expired (HTTP 404/410)"
            elif resp.status_code < 400:
                return True, resp.status_code, "Verified active"
            else:
                return False, resp.status_code, f"Unexpected response status: {resp.status_code}"
        except ValueError as ve:
            return False, 400, f"Blocked unsafe redirect: {str(ve)[:120]}"
        except httpx.TimeoutException:
            return False, 408, "Verification request timed out"
        except Exception as e:
            return False, 0, f"Verification failed: {str(e)[:120]}"
