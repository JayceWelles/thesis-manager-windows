"""Backend server launcher enforcing 127.0.0.1 loopback binding and clear port-conflict diagnostics."""

from __future__ import annotations

import errno
import socket
import sys

import uvicorn

from app.core.config import get_settings


def _check_port_available(host: str, port: int) -> None:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                print(
                    f"\n[启动失败] 端口 {host}:{port} 已被其他程序占用！\n"
                    f"解决方法：\n"
                    f"  1. 关闭占用 {port} 端口的程序；或\n"
                    f"  2. 在项目根目录 .env 文件中修改 THESIS_PORT=<其他可用端口>（例如 8766）后重试。\n",
                    file=sys.stderr,
                )
                sys.exit(1)
            raise


def main() -> None:
    try:
        settings = get_settings()
    except Exception as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        sys.exit(1)

    _check_port_available(settings.host, settings.port)
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
