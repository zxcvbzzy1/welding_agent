"""焊接工具展示过的点云和仿真。"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import grpc

from application.welding.previews import WeldingPreviews
from gen.agentflow.v1 import welding_pb2 as pb
from gen.agentflow.v1 import welding_pb2_grpc
from rpc.transfer import send_file

Context = grpc.aio.ServicerContext


class WeldingServicer(welding_pb2_grpc.WeldingServiceServicer):
    def __init__(self, previews: WeldingPreviews):
        self._previews = previews

    async def DownloadPointCloud(self, request: pb.DownloadPointCloudRequest,
                                 context: Context) -> AsyncIterator[pb.DownloadPointCloudResponse]:
        name, path = await asyncio.to_thread(self._previews.point_cloud, request.point_cloud_id, request.owner_id)
        yield pb.DownloadPointCloudResponse(name=name)
        async for item in send_file(path):
            yield pb.DownloadPointCloudResponse(**item)

    async def DownloadRobotSimulation(self, request: pb.DownloadRobotSimulationRequest,
                                      context: Context) -> AsyncIterator[pb.DownloadRobotSimulationResponse]:
        name, path = await asyncio.to_thread(self._previews.simulation, request.simulation_id, request.owner_id)
        yield pb.DownloadRobotSimulationResponse(name=name)
        async for item in send_file(path):
            yield pb.DownloadRobotSimulationResponse(**item)
