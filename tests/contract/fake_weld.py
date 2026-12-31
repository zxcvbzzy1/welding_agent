"""契约测试用的假焊接计算服务，只用标准库。

只模拟轨迹仿真：上传轨迹、提交任务、查询任务、读取结果。不做运动学计算，返回固定的关节序列。
"""
from __future__ import annotations

import argparse
import json
import re
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STAGES = ("APPROACH", "WELDING", "WELDING", "WELDING", "RETRACT")


def seam() -> dict:
    points = [{
        "pose": [350.0 + 20 * i, 100.0, 300.0 if 0 < i < len(STAGES) - 1 else 330.0, 180.0, 0.0, 0.0],
        "joints": [0.15 * i, -1.2 + 0.05 * i, 1.4, -1.7, -1.57, 0.1 * i], "status": "reachable", "reason": "",
        "stage": stage, "time_s": float(i), "minimum_duration_s": 0.2,
    } for i, stage in enumerate(STAGES)]
    return {"id": "L1", "reason": "", "start": points[1]["pose"][:3], "end": points[-2]["pose"][:3], "points": points,
            "segments": [{"start": 0, "end": len(points) - 1, "duration_s": len(points) - 1.0}]}


def simulation(identity: str) -> dict:
    return {"schema_version": 1, "simulation_id": identity, "robot": "fairino5_v6", "joint_units": "radian",
            "joint_names": [f"j{i}" for i in range(1, 7)], "tcp_offset_pose": [0, 0, 200, 0, 0, 0], "tcp_calibrated": False,
            "speed_mm_s": 20, "seams": [seam()], "summary": {"seam_count": 1, "playable_seam_count": 1}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def _json(self, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/api/v1/files":
            identity = uuid.uuid4().hex
            return self._json({"file_id": identity, "file_path": f"/fake/{identity}.json"})
        # 任务编号就是仿真编号，不需要保存状态
        return self._json({"job_id": uuid.uuid4().hex, "status": "running"})

    def do_GET(self):
        identity = self.path.rpartition("/")[2]
        if re.fullmatch(r"/api/v1/simulations/[a-f0-9]{32}", self.path):
            return self._json(simulation(identity))
        return self._json({"job_id": identity, "status": "succeeded", "result": {"simulation_id": identity}})

    def do_DELETE(self):
        self.send_response(204)
        self.end_headers()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=18081)
    ThreadingHTTPServer(("127.0.0.1", parser.parse_args().port), Handler).serve_forever()
