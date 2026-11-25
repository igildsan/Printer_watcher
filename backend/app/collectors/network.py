import ipaddress

from app.config import get_settings


def normalize_address(value: str) -> str:
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError as exc:
        raise ValueError("Use an IPv4 address in a configured printer network") from exc
    if not isinstance(address, ipaddress.IPv4Address):
        raise ValueError("Use an IPv4 address in a configured printer network")

    networks = [
        ipaddress.ip_network(network.strip(), strict=False)
        for network in get_settings().allowed_networks.split(",")
        if network.strip()
    ]
    if not any(network.version == 4 and address in network for network in networks):
        raise ValueError("Address is outside configured printer networks")
    if (
        address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
    ):
        raise ValueError(
            "Address cannot be a loopback, link-local, multicast, or unspecified host"
        )
    return str(address)
