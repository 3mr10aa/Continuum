import asyncio
import json
import unittest
import httpx
from continuum_mcp.aps.auth import AsyncAPSAuthClient

class AsyncAPSTests(unittest.IsolatedAsyncioTestCase):
    async def test_token_cache_and_status_never_exposes_token(self):
        calls=0
        async def handler(request):
            nonlocal calls
            calls+=1
            return httpx.Response(200,json={"access_token":"fake-token-for-tests-only","token_type":"Bearer","expires_in":3600,"scope":"data:read"})
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client=AsyncAPSAuthClient("id","secret",http_client=http)
        tokens=await asyncio.gather(*[client.get_token() for _ in range(10)])
        self.assertEqual(set(tokens),{"fake-token-for-tests-only"})
        self.assertEqual(calls,1)
        self.assertNotIn("fake-token-for-tests-only",json.dumps(client.status()))
        self.assertNotIn("fake-token-for-tests-only",repr(client._token))
        await http.aclose()

    async def test_retries_429_then_success(self):
        calls=0
        async def handler(request):
            nonlocal calls
            calls+=1
            if calls==1:return httpx.Response(429,headers={"Retry-After":"0"})
            return httpx.Response(200,json={"access_token":"fake-token-for-tests-only","token_type":"Bearer","expires_in":3600,"scope":"data:read"})
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client=AsyncAPSAuthClient("id","secret",http_client=http,retries=1)
        self.assertEqual(await client.get_token(),"fake-token-for-tests-only")
        self.assertEqual(calls,2)
        await http.aclose()

    async def test_401_is_not_retried(self):
        calls=0
        async def handler(request):
            nonlocal calls
            calls+=1
            return httpx.Response(401,json={"error":"invalid_client"})
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client=AsyncAPSAuthClient("id","secret",http_client=http,retries=3)
        with self.assertRaises(Exception): await client.get_token()
        self.assertEqual(calls,1)
        await http.aclose()

if __name__=="__main__":unittest.main()
