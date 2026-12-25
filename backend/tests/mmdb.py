"""Writes tiny MaxMind DB files, so tests need neither the network nor a binary.

Only what the city database uses: strings, maps, arrays and unsigned integers, in a tree
of 24-bit records (https://maxmind.github.io/MaxMind-DB/).
"""

import ipaddress
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_STRING, _UINT16, _UINT32, _MAP, _UINT64, _ARRAY = 2, 5, 6, 7, 9, 11
_LAST_SHORT_TYPE = 7
_SEPARATOR = b"\0" * 16
_METADATA = b"\xab\xcd\xefMaxMind.com"
_V4_PREFIX = 96


def _control(kind: int, size: int) -> bytes:
    assert size < 29, "longer values need extra size bytes"
    if kind > _LAST_SHORT_TYPE:
        return bytes([size, kind - _LAST_SHORT_TYPE])
    return bytes([kind << 5 | size])


def _encode(value: Any) -> bytes:
    if isinstance(value, str):
        kind, body, size = _STRING, value.encode(), len(value.encode())
    elif isinstance(value, tuple):  # (type, number): readers insist on each field's type
        kind, number = value
        body = number.to_bytes((number.bit_length() + 7) // 8)
        size = len(body)
    elif isinstance(value, list):
        kind, size, body = _ARRAY, len(value), b"".join(_encode(item) for item in value)
    else:
        kind, size = _MAP, len(value)
        body = b"".join(_encode(k) + _encode(v) for k, v in value.items())
    return _control(kind, size) + body


def place(city: str | None, country: str | None) -> dict[str, Any]:
    named = {"city": city, "country": country}
    return {key: {"names": {"en": name}} for key, name in named.items() if name is not None}


def write_mmdb(
    path: Path, networks: Mapping[str, Any], database_type: str = "DBIP-City-Lite"
) -> None:
    nodes: list[list[int | bytes | None]] = [[None, None]]
    for network, record in networks.items():
        net = ipaddress.ip_network(network)
        v4 = net.version == 4
        bits = f"{int(net.network_address):0128b}"[: net.prefixlen + (_V4_PREFIX if v4 else 0)]
        node = 0
        for bit in bits[:-1]:
            step = nodes[node][int(bit)]
            if step is None:
                nodes.append([None, None])
                step = nodes[node][int(bit)] = len(nodes) - 1
            assert isinstance(step, int), "networks must not overlap"
            node = step
        nodes[node][int(bits[-1])] = _encode(record)

    data = b""
    tree = b""
    for pair in nodes:
        for target in pair:
            if target is None:
                pointer = len(nodes)
            elif isinstance(target, int):
                pointer = target
            else:
                pointer = len(nodes) + len(_SEPARATOR) + len(data)
                data += target
            tree += pointer.to_bytes(3)
    metadata = {
        "node_count": (_UINT32, len(nodes)),
        "record_size": (_UINT16, 24),
        "ip_version": (_UINT16, 6),
        "database_type": database_type,
        "binary_format_major_version": (_UINT16, 2),
        "binary_format_minor_version": (_UINT16, 0),
        "languages": ["en"],
        "description": {},
        "build_epoch": (_UINT64, 1),
    }
    path.write_bytes(tree + _SEPARATOR + data + _METADATA + _encode(metadata))
