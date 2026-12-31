"""焊接计算服务的 HTTP 接口，只使用标准库。"""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


class WeldServiceError(RuntimeError):
    def __init__(self, message, *, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class WeldService:
    def __init__(self, url: str, timeout: float):
        """timeout 是等待一次计算的最长秒数。"""
        self.url, self.timeout = url.rstrip("/"), timeout

    def open(self, method, path, *, data=None, headers=None):
        """普通请求和文件传输使用相同的错误说明。"""
        req = Request(self.url + path, data=data, method=method, headers=headers or {})
        try:
            return build_opener(ProxyHandler({})).open(req, timeout=30)
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:2000]
            raise WeldServiceError(f"Weld service HTTP {exc.code}: {detail}", status_code=exc.code) from exc
        except (URLError, TimeoutError) as exc:
            raise WeldServiceError(f"Cannot reach weld service at {self.url}: {exc}") from exc

    def request(self, method, path, payload=None):
        body = None if payload is None else json.dumps(payload, allow_nan=False).encode()
        with self.open(method, path, data=body, headers={"Content-Type": "application/json"}) as response:
            return None if response.status == 204 else json.load(response)
