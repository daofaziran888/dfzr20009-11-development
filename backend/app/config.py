"""运行配置：端口、跨域、运行环境。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    app_name: str = "非遗工坊传承平台"
    env: str = "local"
    port: int = 8000
    allowed_origins: list[str] = field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ]
    )
    page_size_default: int = 20
    page_size_max: int = 200
    # 每个考位同时只允许一张在途签单占用（“场上只有一席”）。
    assessment_seat_capacity: int = 1
    # 联合考评需要一个实操签和一个平时签才算完整。
    joint_parts: tuple[str, ...] = ("实操分", "平时分")


settings = Settings()
