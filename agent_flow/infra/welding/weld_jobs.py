"""提交计算任务并等待结果。计算在服务端进行，一次查询失败不影响它。"""
from __future__ import annotations

import time

from infra.welding.weld_files import cache_extraction, cleanup_uploads, prepare_inputs
from infra.welding.weld_service import WeldServiceError


def run_job(service, endpoint, arguments, *, output=None, cancel=None):
    """上传输入并等待计算完成。output 是提取结果的保存目录，仿真不需要。"""
    if cancel is not None and cancel.is_set():
        raise WeldServiceError("Tool call cancelled")
    uploads, job = [], None
    completed = False
    cleanup_safe = True
    try:
        arguments = prepare_inputs(service, endpoint, arguments, uploads, cancel=cancel)
        cleanup_safe = False
        try:
            job = service.request("POST", endpoint, arguments)
        except WeldServiceError as exc:
            cleanup_safe = exc.status_code is not None and (400 <= exc.status_code < 500 or exc.status_code == 503)
            raise
        path = "/api/v1/jobs/" + job["job_id"]
        deadline = time.monotonic() + service.timeout
        while True:
            if cancel is not None and cancel.is_set():
                raise WeldServiceError("Tool call cancelled")
            if time.monotonic() >= deadline:
                raise WeldServiceError("Weld service job timed out")
            job = service.request("GET", path)
            if job["status"] == "succeeded":
                completed = True
                result = job["result"]
                if output is not None:
                    result = cache_extraction(service, job["job_id"], result, output)
                return result
            if job["status"] in {"failed", "cancelled"}:
                completed = True
                error = job.get("error") or {}
                raise WeldServiceError(error.get("message", "Job cancelled"))
            if cancel is not None:
                cancel.wait(.2)
            else:
                time.sleep(.2)
    finally:
        if job is not None and not completed:
            try:
                status = service.request("POST", path + "/cancel")
                cleanup_safe = status["status"] in {"succeeded", "cancelled"}
            except WeldServiceError:
                pass
        if completed or cleanup_safe:
            cleanup_uploads(service, uploads)
