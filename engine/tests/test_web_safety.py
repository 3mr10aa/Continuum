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
