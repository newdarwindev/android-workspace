#!/usr/bin/env python3
"""A CONNECT-only relay. No TLS termination, filesystem bridge or host network."""
import argparse
import asyncio
from contextlib import suppress
import ipaddress
import os
import re
import socket

SOCKET = "/run/aw-egress/github.sock"
EXACT = {"github.com", "api.github.com", "codeload.github.com", "uploads.github.com",
         "objects.githubusercontent.com", "objects-origin.githubusercontent.com",
         "github-releases.githubusercontent.com", "release-assets.githubusercontent.com",
         "pkg.actions.githubusercontent.com", "results-receiver.actions.githubusercontent.com",
         "actions.githubusercontent.com", "github-cloud.githubusercontent.com",
         "raw.githubusercontent.com", "ghcr.io", "pkg-containers.githubusercontent.com"}
SUFFIXES = (".actions.githubusercontent.com", ".actions.github.com", ".blob.core.windows.net")


def allowed(host):
    return (len(host) <= 253 and bool(re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", host))
            and (host in EXACT or any(host.endswith(suffix) for suffix in SUFFIXES)))


async def copy(reader, writer):
    while block := await reader.read(65536):
        writer.write(block)
        await writer.drain()


async def bridge(a, b):
    tasks = {asyncio.create_task(copy(a[0], b[1])), asyncio.create_task(copy(b[0], a[1]))}
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def connect(host):
    if not allowed(host):
        raise ValueError("Destination not allowed")
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, family=socket.AF_INET,
                                                        type=socket.SOCK_STREAM)
    for _, _, _, _, addr in infos:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            continue
        with suppress(OSError, TimeoutError):
            return await asyncio.wait_for(asyncio.open_connection(str(ip), 443), 20)
    raise ConnectionError("No permitted route")


async def serve(reader, writer, *, relay=False):
    peer = None
    try:
        if relay:
            header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=30)
            line = header.split(b"\r\n", 1)[0].decode("ascii")
            match = re.fullmatch(r"CONNECT ([A-Za-z0-9.-]+):443 HTTP/1\.[01]", line)
            if not match:
                raise ValueError("Expected a TLS tunnel")
            peer = await connect(match.group(1).lower())
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
        else:
            peer = await asyncio.open_unix_connection(SOCKET)
        await bridge((reader, writer), peer)
    except (ConnectionError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
            OSError, UnicodeError, ValueError, TimeoutError):
        if peer is None:
            with suppress(OSError):
                writer.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                await writer.drain()
    finally:
        if peer:
            peer[1].close()
        writer.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--relay", action="store_true")
    mode = parser.parse_args()
    if mode.relay:
        server = await asyncio.start_unix_server(lambda a, b: serve(a, b, relay=True),
                                                SOCKET, limit=16384)
        os.chmod(SOCKET, 0o600)
    else:
        server = await asyncio.start_server(serve, "127.0.0.1", 3128)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
