from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Optional as _Optional

DESCRIPTOR: _descriptor.FileDescriptor

class DownloadPointCloudRequest(_message.Message):
    __slots__ = ("owner_id", "point_cloud_id")
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    POINT_CLOUD_ID_FIELD_NUMBER: _ClassVar[int]
    owner_id: str
    point_cloud_id: str
    def __init__(self, owner_id: _Optional[str] = ..., point_cloud_id: _Optional[str] = ...) -> None: ...

class DownloadPointCloudResponse(_message.Message):
    __slots__ = ("name", "chunk", "sha256")
    NAME_FIELD_NUMBER: _ClassVar[int]
    CHUNK_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    name: str
    chunk: bytes
    sha256: str
    def __init__(self, name: _Optional[str] = ..., chunk: _Optional[bytes] = ..., sha256: _Optional[str] = ...) -> None: ...

class DownloadRobotSimulationRequest(_message.Message):
    __slots__ = ("owner_id", "simulation_id")
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    SIMULATION_ID_FIELD_NUMBER: _ClassVar[int]
    owner_id: str
    simulation_id: str
    def __init__(self, owner_id: _Optional[str] = ..., simulation_id: _Optional[str] = ...) -> None: ...

class DownloadRobotSimulationResponse(_message.Message):
    __slots__ = ("name", "chunk", "sha256")
    NAME_FIELD_NUMBER: _ClassVar[int]
    CHUNK_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    name: str
    chunk: bytes
    sha256: str
    def __init__(self, name: _Optional[str] = ..., chunk: _Optional[bytes] = ..., sha256: _Optional[str] = ...) -> None: ...
