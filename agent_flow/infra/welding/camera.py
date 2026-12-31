"""相机微服务的 HTTP 客户端，服务端代码在 camera_serve。"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

CONTROL_TIMEOUT_SECONDS = 15.0
CAPTURE_TIMEOUT_SECONDS = 120.0

FIXED_POINT_CLOUD_PAYLOAD = {
    "textured": True,
    "custom_reference_frame": False,
    "max_points": 0,
    "parameters": {
        "surface_smoothing": "Strong",
        "noise_removal": "Strong",
        "outlier_removal": "Strong",
        "edge_preservation": "Sharp",
    },
    "transformation": None,
}


class CameraToolError(RuntimeError):
    pass


class CameraHttpClient:
    """Small async client for the existing camera_serve HTTP API."""

    CAPTURE_ROUTES = {
        "2d": "/api/v1/captures/2d",
        "depth": "/api/v1/captures/depth",
        "point-cloud": "/api/v1/captures/point-cloud",
    }

    def __init__(
        self,
        base_url: str,
        preferred_serial_number: str = "",
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = self._normalize_base_url(base_url)
        self.preferred_serial_number = preferred_serial_number.strip()
        self._transport = transport

    async def capture(self, kind: str) -> dict[str, Any]:
        route = self.CAPTURE_ROUTES.get(kind)
        if route is None:
            raise CameraToolError(f"不支持的相机采集类型: {kind}")

        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=CONTROL_TIMEOUT_SECONDS,
            transport=self._transport,
        ) as client:
            await self._ensure_connected(client)
            response = await self._request(
                client,
                "POST",
                route,
                timeout=CAPTURE_TIMEOUT_SECONDS,
                json=FIXED_POINT_CLOUD_PAYLOAD if kind == "point-cloud" else None,
            )

        try:
            result = response.json()
        except ValueError as exc:
            raise CameraToolError("相机服务返回了无效的采集结果") from exc
        if not isinstance(result, dict):
            raise CameraToolError("相机服务返回了无效的采集结果")

        files = result.get("files")
        if not isinstance(files, dict):
            files = {}
        result["files"] = files
        result["file_urls"] = {
            file_type: self.file_url(str(relative_path))
            for file_type, relative_path in files.items()
            if relative_path
        }
        return result

    async def _ensure_connected(self, client: httpx.AsyncClient) -> dict[str, Any]:
        current = await self._current_camera(client)
        if current is not None:
            return current

        response = await self._request(client, "GET", "/api/v1/cameras")
        try:
            cameras = response.json()
        except ValueError as exc:
            raise CameraToolError("相机服务返回了无效的设备列表") from exc
        if not isinstance(cameras, list) or not cameras:
            raise CameraToolError("未发现可连接的相机")

        selected: dict[str, Any] | None = None
        if self.preferred_serial_number:
            selected = next(
                (
                    camera
                    for camera in cameras
                    if isinstance(camera, dict)
                    and str(camera.get("serial_number", ""))
                    == self.preferred_serial_number
                ),
                None,
            )
            if selected is None:
                raise CameraToolError(
                    f"未发现指定相机: {self.preferred_serial_number}"
                )
        else:
            selected = next(
                (camera for camera in cameras if isinstance(camera, dict)), None
            )
            if selected is None:
                raise CameraToolError("相机服务返回了无效的设备列表")

        serial_number = str(selected.get("serial_number", "")).strip()
        if not serial_number:
            raise CameraToolError("相机设备缺少序列号")
        connected = await self._request(
            client,
            "POST",
            "/api/v1/cameras/connect",
            timeout=CAPTURE_TIMEOUT_SECONDS,
            json={"serial_number": serial_number},
        )
        try:
            result = connected.json()
        except ValueError as exc:
            raise CameraToolError("相机服务返回了无效的连接结果") from exc
        if not isinstance(result, dict):
            raise CameraToolError("相机服务返回了无效的连接结果")
        return result

    async def _current_camera(
        self, client: httpx.AsyncClient
    ) -> dict[str, Any] | None:
        try:
            response = await client.get("/api/v1/cameras/current")
        except httpx.TimeoutException as exc:
            raise CameraToolError("相机服务响应超时") from exc
        except httpx.RequestError as exc:
            raise CameraToolError(f"无法连接相机服务: {exc}") from exc
        if response.status_code == 409:
            return None
        self._raise_for_status(response)
        try:
            result = response.json()
        except ValueError as exc:
            raise CameraToolError("相机服务返回了无效的当前设备信息") from exc
        if not isinstance(result, dict):
            raise CameraToolError("相机服务返回了无效的当前设备信息")
        return result

    async def _request(
        self,
        client: httpx.AsyncClient,
        method: str,
        path: str,
        *,
        timeout: float = CONTROL_TIMEOUT_SECONDS,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        try:
            request_kwargs: dict[str, Any] = {"timeout": timeout}
            if json is not None:
                request_kwargs["json"] = json
            response = await client.request(
                method,
                path,
                **request_kwargs,
            )
        except httpx.TimeoutException as exc:
            raise CameraToolError("相机服务响应超时") from exc
        except httpx.RequestError as exc:
            raise CameraToolError(f"无法连接相机服务: {exc}") from exc
        self._raise_for_status(response)
        return response

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.is_success:
            return
        detail = ""
        try:
            payload = response.json()
            if isinstance(payload, dict):
                raw_detail = payload.get("detail")
                if isinstance(raw_detail, str):
                    detail = raw_detail
                elif isinstance(raw_detail, list):
                    detail = "；".join(
                        str(item.get("msg", ""))
                        for item in raw_detail
                        if isinstance(item, dict) and item.get("msg")
                    )
        except ValueError:
            detail = ""
        raise CameraToolError(
            detail or f"相机服务请求失败（HTTP {response.status_code}）"
        )

    def file_url(self, relative_path: str) -> str:
        encoded_path = "/".join(
            quote(part, safe="")
            for part in str(relative_path).split("/")
            if part
        )
        return f"{self.base_url}/api/v1/files/{encoded_path}"

    @staticmethod
    def _normalize_base_url(value: str) -> str:
        raw = str(value or "").strip()
        parsed = urlsplit(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise CameraToolError("相机微服务地址必须是有效的 HTTP 或 HTTPS URL")
        if parsed.username or parsed.password:
            raise CameraToolError("相机微服务地址不能包含用户名或密码")
        path = parsed.path.rstrip("/")
        return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))
