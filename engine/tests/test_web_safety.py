import unittest
from continuum_mcp.web.fetch import SafeWebFetcher
from continuum_mcp.exceptions import ExternalFetchError

class WebSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_localhost_blocked_before_request(self):
        fetcher=SafeWebFetcher()
        try:
            with self.assertRaises(ExternalFetchError): await fetcher.fetch("http://127.0.0.1/admin")
        finally: await fetcher.aclose()
    async def test_non_http_scheme_blocked(self):
        fetcher=SafeWebFetcher()
        try:
            with self.assertRaises(ExternalFetchError): await fetcher.fetch("file:///etc/passwd")
        finally: await fetcher.aclose()

    async def test_credentials_in_the_url_are_blocked(self):
        fetcher=SafeWebFetcher()
        try:
            with self.assertRaises(ExternalFetchError):
                await fetcher.fetch("https://user:pass@example.com/page")
        finally: await fetcher.aclose()

    async def test_ipv6_loopback_is_blocked(self):
        fetcher=SafeWebFetcher()
        try:
            with self.assertRaises(ExternalFetchError): await fetcher.fetch("http://[::1]/admin")
        finally: await fetcher.aclose()

    async def test_a_dot_local_name_is_blocked_before_it_resolves(self):
        fetcher=SafeWebFetcher()
        try:
            with self.assertRaises(ExternalFetchError): await fetcher.fetch("http://printer.local/")
        finally: await fetcher.aclose()

    async def test_the_proxy_environment_does_not_decide_where_the_request_goes(self):
        """HTTP_PROXY would send the request to a proxy that resolves the name itself.

        The validated, pinned address would then be a Host header to that proxy - the whole
        SSRF policy undone by an environment variable. httpx reads those variables unless it is
        told not to.
        """
        import os
        os.environ["HTTP_PROXY"] = "http://127.0.0.1:9"
        os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"
        fetcher=SafeWebFetcher()
        try:
            self.assertFalse(fetcher._client.trust_env,
                             "the fetch client reads the proxy environment")
        finally:
            await fetcher.aclose()
            os.environ.pop("HTTP_PROXY", None)
            os.environ.pop("HTTPS_PROXY", None)

if __name__=="__main__":unittest.main()

class WebFetchBoundsTests(unittest.IsolatedAsyncioTestCase):
    async def test_oversized_stream_is_rejected(self):
        import httpx
        fetcher=SafeWebFetcher(max_bytes=8)
        async def handler(request):
            return httpx.Response(200,headers={"content-type":"text/plain"},stream=httpx.ByteStream(b"1234567890"))
        await fetcher._client.aclose()
        fetcher._client=httpx.AsyncClient(transport=httpx.MockTransport(handler),follow_redirects=False)
        try:
            # Mock transport body is still consumed through the same streaming cap.
            with self.assertRaises(ExternalFetchError): await fetcher.fetch("https://8.8.8.8/file.txt")
        finally: await fetcher.aclose()
