#!/usr/bin/env python3
# @record_fixtures.py
# ---------------------------------------------------------------------------
# Imports
# ---------------------------------------------------------------------------

# Std library
import argparse
import json
import logging
import os
import re
import shutil
import sys
import urllib.request
import xmlrpc.client
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logger = logging.getLogger("record_fixtures")

# One device or channel description as XML-RPC returns it
type Device = dict[str, Any]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Interface:
    """Class for one XML-RPC interface of the CCU."""

    name: str
    port: int
    path: str


@dataclass(frozen=True)
class Shapes:
    """Class for the byte patterns that find serials and RF addresses."""

    bidcos_serial: re.Pattern[bytes] = re.compile(rb"[A-Z]{2}Q\d{7}")
    hmip_serial: re.Pattern[bytes] = re.compile(
        rb"(?<![0-9A-Za-z])[0-9A-F]{14}(?![0-9A-Za-z])",
    )
    not_a_serial: re.Pattern[str] = re.compile(
        r"BidCoS-RF|BidCoS-Wir|HmIP-RCV-1|INT\d{7}",
    )
    rf_address: re.Pattern[bytes] = re.compile(
        rb"(<name>RF_ADDRESS</name>\s*<value>\s*<i4>)(\d+)(</i4>)",
    )
    fakes: dict[str, bytes] = field(
        default_factory=lambda: {
            r"[A-Z]{3}\d{7}": b"FIX%07d",
            r"[0-9A-F]{14}": b"FEED%010d",
        },
    )


# ---------------------------------------------------------------------------
# Functions
# ---------------------------------------------------------------------------


def post(
    url: str,
    body: bytes,
    content_type: str,
) -> bytes:
    """
    Send one POST request and return the raw response body.

    :param url: The endpoint.
    :param body: The request body.
    :param content_type: The request content type.
    :return: The response body, byte for byte.
    """
    request = urllib.request.Request(
        url=url,
        data=body,
        headers={"Content-Type": content_type},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def call_xml_rpc(
    url: str,
    method: str,
    *params: str,
) -> bytes:
    """Call one XML-RPC method and return the raw response."""
    return post(
        url=url,
        body=xmlrpc.client.dumps(params, methodname=method).encode(),
        content_type="text/xml",
    )


def call_json_rpc(
    url: str,
    method: str,
    params: dict[str, str],
) -> bytes:
    """
    Call one JSON-RPC method and return the raw response.

    :param url: The JSON-RPC endpoint.
    :param method: The method name.
    :param params: The method parameters.
    :return: The response body, byte for byte.
    :raises RuntimeError: The response carries an error.
    """
    request = {"jsonrpc": "1.1", "id": 1, "method": method, "params": params}
    body = post(
        url=url,
        body=json.dumps(request).encode(),
        content_type="application/json",
    )
    error = json.loads(body.decode("latin-1")).get("error")
    if error is not None:
        raise RuntimeError(f"{method} failed: {error}")
    return body


def record_interface(
    host: str,
    interface: Interface,
) -> tuple[dict[Path, bytes], list[Device]]:
    """
    Record listDevices and one set of paramset descriptions per device type.

    :param host: The CCU host name or address.
    :param interface: The interface to record.
    :return: The raw bodies by relative path, and the parsed device list.
    """
    url = f"http://{host}:{interface.port}{interface.path}"
    directory = Path(interface.name)
    listing = call_xml_rpc(url, "listDevices")
    ((response,), _) = xmlrpc.client.loads(listing)
    assert isinstance(response, list)
    devices: list[Device] = response
    bodies = {directory / "listDevices.xml": listing}

    # Pick the lowest address per device type, then the lowest index per
    # channel type of that device.
    representatives: dict[str, Device] = {}
    for device in sorted(devices, key=lambda device: device["ADDRESS"]):
        if not device["PARENT"]:
            representatives.setdefault(device["TYPE"], device)
    for device_type, device in representatives.items():
        targets = {"device": device}
        channels = [
            channel for channel in devices if channel["PARENT"] == device["ADDRESS"]
        ]
        for channel in sorted(channels, key=lambda channel: channel["INDEX"]):
            targets.setdefault(channel["TYPE"], channel)
        type_directory = re.sub(r"[^A-Za-z0-9._-]", "_", device_type)
        for target_type, target in targets.items():
            for key in target["PARAMSETS"]:
                name = re.sub(r"[^A-Za-z0-9._-]", "_", f"{target_type}.{key}.xml")
                path = directory / "getParamsetDescription" / type_directory / name
                if path in bodies:
                    raise ValueError(f"two recordings map to {path}")
                bodies[path] = call_xml_rpc(
                    url,
                    "getParamsetDescription",
                    target["ADDRESS"],
                    key,
                )
    logger.info(
        "%s: %d devices, %d types, %d files",
        interface.name,
        sum(not device["PARENT"] for device in devices),
        len(representatives),
        len(bodies),
    )
    return bodies, devices


def record_device_details(
    host: str,
    port: int,
    user: str,
    password: str,
) -> bytes:
    """
    Log in over JSON-RPC, fetch Device.listAllDetail, and always log out.

    :param host: The CCU host name or address.
    :param port: The port of the CCU web server.
    :param user: The CCU user.
    :param password: The password of that user.
    :return: The raw Device.listAllDetail response.
    """
    url = f"http://{host}:{port}/api/homematic.cgi"
    login = call_json_rpc(
        url=url,
        method="Session.login",
        params={"username": user, "password": password},
    )
    session_id = json.loads(login)["result"]
    if not session_id:
        raise RuntimeError("Session.login returned no session, check the credentials")
    session = {"_session_id_": session_id}
    try:
        return call_json_rpc(
            url=url,
            method="Device.listAllDetail",
            params=session,
        )
    finally:
        call_json_rpc(url=url, method="Session.logout", params=session)


def build_replacements(
    devices: list[Device],
    bodies: list[bytes],
    shapes: Shapes,
) -> dict[bytes, bytes]:
    """
    Map every serial in the recording to a fake of the same length and class.

    :param devices: The parsed device lists of all interfaces.
    :param bodies: All raw bodies.
    :param shapes: The serial patterns.
    :return: The fake for each original token.
    :raises ValueError: A token has a shape without a fake class.
    """
    tokens: set[bytes] = set()
    for device in devices:
        address = str(device["ADDRESS"])
        if ":" not in address and not shapes.not_a_serial.fullmatch(address):
            tokens.add(address.encode("latin-1"))
        if device.get("INTERFACE"):
            tokens.add(str(device["INTERFACE"]).encode("latin-1"))
    for body in bodies:
        tokens.update(shapes.bidcos_serial.findall(body))
        tokens.update(shapes.hmip_serial.findall(body))

    replacements: dict[bytes, bytes] = {}
    for shape, fake in shapes.fakes.items():
        matching = sorted(
            token for token in tokens if re.fullmatch(shape, token.decode("latin-1"))
        )
        for number, token in enumerate(matching, start=1):
            replacements[token] = fake % number
    unknown = tokens - replacements.keys()
    if unknown:
        raise ValueError(f"{len(unknown)} tokens have no fake class")
    return replacements


def scrub_bodies(
    bodies: dict[Path, bytes],
    replacements: dict[bytes, bytes],
    shapes: Shapes,
) -> dict[Path, bytes]:
    """
    Replace serials and RF addresses in every body, then prove none survived.

    :param bodies: The raw bodies by relative path.
    :param replacements: The fake for each serial.
    :param shapes: The RF address pattern.
    :return: The scrubbed bodies by relative path.
    :raises RuntimeError: An original serial or RF address survived.
    """
    rf_addresses = sorted(
        {
            int(match[1])
            for body in bodies.values()
            for match in shapes.rf_address.findall(body)
        }
        - {0},
    )
    rf_counter = {address: number for number, address in enumerate(rf_addresses, 1)}
    rf_counter[0] = 0
    tokens = re.compile(
        b"|".join(re.escape(token) for token in sorted(replacements, key=len)[::-1]),
    )
    scrubbed = {}
    for path, body in bodies.items():
        body = tokens.sub(lambda match: replacements[match[0]], body)
        body = shapes.rf_address.sub(
            lambda match: b"%s%d%s" % (match[1], rf_counter[int(match[2])], match[3]),
            body,
        )
        scrubbed[path] = body

    survivors = [
        path
        for path, body in scrubbed.items()
        if any(token in body for token in replacements)
    ]
    if survivors:
        raise RuntimeError(f"original serials survived in {len(survivors)} files")
    logger.info(
        "scrubbed %d BidCos serials, %d HmIP serials, %d RF addresses",
        sum(fake.startswith(b"FIX") for fake in replacements.values()),
        sum(fake.startswith(b"FEED") for fake in replacements.values()),
        len(rf_addresses),
    )
    return scrubbed


def check_fixtures(
    directory: Path,
    shapes: Shapes,
) -> list[str]:
    """
    Find serials and RF addresses outside the fake space in a fixture tree.

    :param directory: The fixture tree.
    :param shapes: The serial and RF address patterns.
    :return: One line per problem, empty when the tree is clean.
    """
    if not directory.is_dir():
        return [f"{directory}: no such directory"]
    problems = []
    rf_addresses: dict[int, Path] = {}
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        body = path.read_bytes()
        hmip_serials = [
            serial
            for serial in shapes.hmip_serial.findall(body)
            if not serial.startswith(b"FEED")
        ]
        if shapes.bidcos_serial.search(body) or hmip_serials:
            problems.append(f"{path}: serial outside the fake space")
        for match in shapes.rf_address.findall(body):
            rf_addresses[int(match[1])] = path
    highest = len(rf_addresses.keys() - {0})
    problems.extend(
        f"{path}: RF_ADDRESS {address} outside 0..{highest}"
        for address, path in rf_addresses.items()
        if address > highest
    )
    return problems


def replace_tree(
    directory: Path,
    files: dict[Path, bytes],
    keep: list[str],
    shapes: Shapes,
) -> None:
    """
    Write the files to a staging tree, check it, and swap it into place.

    :param directory: The fixture tree to replace.
    :param files: The scrubbed bodies by relative path.
    :param keep: Names of files in the old tree to carry over.
    :param shapes: The patterns for the check.
    :raises RuntimeError: The staging tree fails the check.
    """
    staging = directory.with_name(f".{directory.name}.new")
    retired = directory.with_name(f".{directory.name}.old")
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(retired, ignore_errors=True)
    for path, body in files.items():
        (staging / path).parent.mkdir(parents=True, exist_ok=True)
        (staging / path).write_bytes(body)
    for name in keep:
        if (directory / name).is_file():
            shutil.copy2(directory / name, staging / name)

    problems = check_fixtures(directory=staging, shapes=shapes)
    if problems:
        raise RuntimeError("\n".join(problems))
    if directory.exists():
        directory.rename(retired)
    staging.rename(directory)
    shutil.rmtree(retired, ignore_errors=True)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    """
    Record raw CCU responses into a fixture tree with all serials scrubbed.

    Reads CCU_HOST, and optionally CCU_USER, CCU_PASSWORD and CCU_JSON_PORT.
    Without credentials it records XML-RPC only and keeps the existing
    Device.listAllDetail.json. With --check it only checks the tree, offline.

    :return: The process exit status.
    """
    logging.basicConfig(level=logging.INFO, format="record_fixtures: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "fixtures" / "ccu3",
    )
    parser.add_argument("--check", action="store_true")
    arguments = parser.parse_args()
    shapes = Shapes()
    details_name = "Device.listAllDetail.json"

    # Check the committed tree without network access.
    if arguments.check:
        problems = check_fixtures(directory=arguments.out, shapes=shapes)
        for problem in problems:
            logger.error(problem)
        return 1 if problems else 0

    # Read the configuration.
    host = os.environ.get("CCU_HOST")
    user = os.environ.get("CCU_USER")
    password = os.environ.get("CCU_PASSWORD")
    if not host:
        raise ValueError("set CCU_HOST")
    if bool(user) != bool(password):
        raise ValueError("set both CCU_USER and CCU_PASSWORD, or neither")
    interfaces = [
        Interface(name="BidCos-Wired", port=2000, path="/"),
        Interface(name="BidCos-RF", port=2001, path="/"),
        Interface(name="HmIP-RF", port=2010, path="/"),
        Interface(name="VirtualDevices", port=9292, path="/groups"),
    ]

    # Record every interface over XML-RPC.
    bodies: dict[Path, bytes] = {}
    devices: list[Device] = []
    for interface in interfaces:
        interface_bodies, interface_devices = record_interface(
            host=host,
            interface=interface,
        )
        bodies.update(interface_bodies)
        devices.extend(interface_devices)

    # Record the JSON-RPC device details when credentials are set.
    keep = []
    if user and password:
        bodies[Path(details_name)] = record_device_details(
            host=host,
            port=int(os.environ.get("CCU_JSON_PORT", "80")),
            user=user,
            password=password,
        )
    else:
        logger.warning(
            "no CCU_USER and CCU_PASSWORD: recording XML-RPC only, "
            "keeping the existing %s",
            details_name,
        )
        keep.append(details_name)

    # Scrub in memory, then write, check and swap the tree.
    replacements = build_replacements(
        devices=devices,
        bodies=list(bodies.values()),
        shapes=shapes,
    )
    files = scrub_bodies(bodies=bodies, replacements=replacements, shapes=shapes)
    replace_tree(directory=arguments.out, files=files, keep=keep, shapes=shapes)
    logger.info("wrote %d files to %s, check passed", len(files), arguments.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
