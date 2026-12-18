from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

from ..exceptions import ExternalFetchError


class SafeWebFetcher:
    """Bounded public-page fetcher that pins each request to its validated DNS answer."""

    def __init__(self, timeout: float = 10, max_bytes: int = 5_000_000, max_redirects: int = 3):
        self.timeout, self.max_bytes, self.max_redirects = timeout, max_bytes, max_redirects
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            # trust_env=True (httpx's default) reads HTTP_PROXY/HTTPS_PROXY and sends the request
            # there: the validated, pinned address is then a Host header to a proxy that resolves
            # the name itself, which is the whole SSRF policy undone by an environment variable.
            trust_env=False,
            headers={"User-Agent": "CONTINUUM-MCP/1.0 (safe-fetch)"},
        )

    @staticmethod
    async def _resolve_public_ip(url: str) -> tuple[str, str, int]:
        try:
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                raise ExternalFetchError("Only public HTTP(S) URLs without embedded credentials are allowed.")
            host = parsed.hostname.rstrip(".").lower()
            if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
                raise ExternalFetchError("Local and private network destinations are blocked.")
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            answers = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
        except ExternalFetchError:
            raise
        except (OSError, ValueError):
            raise ExternalFetchError("URL host or port could not be resolved.") from None
        if not answers:
            raise ExternalFetchError("URL host did not resolve to an address.")
        # Reject the hostname if any returned answer is unsafe; pin one validated address below.
        addresses: list[str] = []
        for item in answers:
            try:
                address = ipaddress.ip_address(item[4][0].split("%", 1)[0])
            except ValueError:
                raise ExternalFetchError("URL host returned an invalid IP address.") from None
            if not address.is_global:
                raise ExternalFetchError("Local and private network destinations are blocked.")
            addresses.append(str(address))
        return host, addresses[0], port

    @staticmethod
    def _pinned_request_url(url: str, ip: str) -> tuple[httpx.URL, str, str]:
        parsed = urlparse(url)
        original_host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        authority = original_host
        if parsed.port is not None:
            authority = f"[{original_host}]" if ":" in original_host else original_host
            authority += f":{port}"
        ip_host = f"[{ip}]" if ":" in ip else ip
        pinned = httpx.URL(url).copy_with(host=ip_host)
        return pinned, authority, original_host

    async def fetch(self, url: str) -> dict:
        current = url
        for hop in range(self.max_redirects + 1):
            host, address, _port = await self._resolve_public_ip(current)
            pinned_url, authority, sni = self._pinned_request_url(current, address)
            try:
                request = self._client.build_request(
                    "GET", pinned_url, headers={"Host": authority},
                    extensions={"sni_hostname": sni},
                )
                response = await self._client.send(request, stream=True)
                try:
                    status, headers = response.status_code, response.headers
                    final_url = current
                    if status in {301, 302, 303, 307, 308}:
                        location = headers.get("location")
                        if hop >= self.max_redirects:
                            raise ExternalFetchError("Too many redirects.")
                        if not location:
                            raise ExternalFetchError("Redirect did not include a destination.")
                        current = urljoin(current, location)
                        continue
                    if status >= 400:
                        raise ExternalFetchError(f"External page returned HTTP {status}.")
                    content_type = headers.get("content-type", " ").split(";", 1)[0].lower()
                    if content_type not in {"text/html", "text/plain", "application/xhtml+xml", "text/markdown", "application/json"}:
                        raise ExternalFetchError("Only HTML, plain text, Markdown, and JSON pages can be fetched.")
                    declared = headers.get("content-length")
                    if declared:
                        try:
                            if int(declared) > self.max_bytes:
                                raise ExternalFetchError("External page exceeds the response-size limit.")
                        except ValueError:
                            pass
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > self.max_bytes:
                            raise ExternalFetchError("External page exceeds the response-size limit.")
                    raw = bytes(body).decode(response.encoding or "utf-8", errors="replace")
                finally:
                    await response.aclose()
            except ExternalFetchError:
                raise
            except httpx.HTTPError:
                raise ExternalFetchError("External page request failed or timed out.") from None
            if content_type in {"text/html", "application/xhtml+xml"}:
                try:
                    from bs4 import BeautifulSoup
                    soup = BeautifulSoup(raw, "html.parser")
                    for tag in soup(["script", "style", "noscript", "iframe", "form"]):
                        tag.decompose()
                    title = soup.title.get_text(" ", strip=True) if soup.title else final_url
                    text = "\n".join(x.strip() for x in soup.get_text("\n").splitlines() if x.strip())
                except ImportError:
                    import html
                    import re
                    title = final_url
                    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())
            else:
                title, text = final_url, raw
            return {"url": final_url, "title": title, "text": text[:self.max_bytes],
                    "content_type": content_type, "status_code": status}
        raise ExternalFetchError("Unable to fetch URL safely.")

    async def aclose(self) -> None:
        await self._client.aclose()
