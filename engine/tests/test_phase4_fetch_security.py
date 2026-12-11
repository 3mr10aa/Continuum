import socket
import unittest
from unittest.mock import patch

import httpx

from continuum_mcp.exceptions import ExternalFetchError
from continuum_mcp.web.fetch import SafeWebFetcher


def answer(ip: str):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]


class PinnedFetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_dns_rebinding_second_answer_private_ip_blocked(self):
        calls = 0
        def resolve(*args, **kwargs):
            nonlocal calls
            calls += 1
            return answer("93.184.216.34") if calls == 1 else answer("127.0.0.1")

        async def transport(request):
            self.assertEqual(request.url.host, "93.184.216.34")
            self.assertEqual(request.headers["host"], "example.test")
            return httpx.Response(302, headers={"location": "/next"})

        fetcher = SafeWebFetcher()
        await fetcher._client.aclose()
        fetcher._client = httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=False)
        try:
            with patch("continuum_mcp.web.fetch.socket.getaddrinfo", side_effect=resolve):
                with self.assertRaises(ExternalFetchError):
                    await fetcher.fetch("https://example.test/start")
            self.assertEqual(calls, 2)
        finally:
            await fetcher.aclose()

    async def test_redirect_to_private_ip_blocked_after_revalidation(self):
        def resolve(host, *args, **kwargs):
            if host == "public.example":
                return answer("93.184.216.34")
            return answer("10.0.0.8")

        async def transport(request):
            return httpx.Response(302, headers={"location": "http://private.example/internal"})

        fetcher = SafeWebFetcher()
        await fetcher._client.aclose()
        fetcher._client = httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=False)
        try:
            with patch("continuum_mcp.web.fetch.socket.getaddrinfo", side_effect=resolve):
                with self.assertRaises(ExternalFetchError):
                    await fetcher.fetch("https://public.example/start")
        finally:
            await fetcher.aclose()

    async def test_fetch_pins_public_address_and_preserves_host_header(self):
        async def resolve(*args, **kwargs):
            return answer("93.184.216.34")

        async def transport(request):
            self.assertEqual(request.url.host, "93.184.216.34")
            self.assertEqual(request.headers["host"], "example.test")
            return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"safe")

        fetcher = SafeWebFetcher()
        await fetcher._client.aclose()
        fetcher._client = httpx.AsyncClient(transport=httpx.MockTransport(transport), follow_redirects=False)
        try:
            with patch("continuum_mcp.web.fetch.socket.getaddrinfo", return_value=answer("93.184.216.34")):
                result = await fetcher.fetch("https://example.test/path")
            self.assertEqual(result["text"], "safe")
        finally:
            await fetcher.aclose()
