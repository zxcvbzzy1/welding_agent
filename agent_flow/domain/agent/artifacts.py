"""产物的引用。智能体把引用写在回答里，im_server 保存回答时换成产物卡片。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

_REFERENCE = re.compile(r"`?\{\{\s*artifact:[^{}]*\}\}`?")
_LABELS = {"image": "图片", "diff": "Diff", "document": "文档", "web": "网页", "deploy": "部署",
           "point_cloud": "点云", "robot_simulation": "机械臂仿真"}


@dataclass(frozen=True)
class CreatedArtifact:
    """智能体在这一轮任务里创建的一个产物。"""

    ref: str
    kind: str
    title: str

    @property
    def reference(self) -> str:
        return f"{{{{artifact:{self.ref}}}}}"


def artifact_list(items: Iterable[CreatedArtifact]) -> str:
    """交给其他智能体的清单，没有产物时为空。"""
    lines = [f"- {item.reference} {_LABELS.get(item.kind, item.kind)}「{item.title}」" for item in items]
    return "\n".join(["创建的产物：", *lines]) if lines else ""


def without_references(text: str) -> str:
    """引用只在当前任务里有效，长期保存的内容要去掉。"""
    return _REFERENCE.sub("", text)
