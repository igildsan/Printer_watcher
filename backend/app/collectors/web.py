import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html import unescape

import httpx
from scrapling.parser import Selector

from app.collectors.network import normalize_address


@dataclass
class Collected:
    source: str
    model: str | None = None
    serial_number: str | None = None
    operational_status: str = "unknown"
    components: dict[str, str] = field(default_factory=dict)
    supplies: list[dict] = field(default_factory=list)
    alerts: list[dict] = field(default_factory=list)
    observed_sections: list[str] = field(default_factory=list)
    # Optional fields follow the positional arguments used by older adapters.
    activity: str | None = None
    panel_user: str | None = None


def _selector_text(document: str | bytes) -> str:
    page = Selector(document)
    values = page.css("body *::text").getall() or page.css("body::text").getall()
    return " ".join(value.strip() for value in values if value.strip())


def _classify_status(text: str) -> str:
    value = text.casefold()
    if any(
        word in value
        for word in (
            "error",
            "jam",
            "paper out",
            "paper exhausted",
            "fejl",
            "papir opbrugt",
            "life end",
        )
    ):
        return "error"
    if any(
        word in value
        for word in (
            "near empty",
            "low toner",
            "warning status",
            "nær tom",
            "snart tom",
        )
    ):
        return "warning"
    if any(word in value for word in ("sleep", "energy saver", "dvale", "energispare")):
        return "sleeping"
    if any(word in value for word in ("ready", "status ok", "klar")) or re.search(
        r"\bok\b", value
    ):
        return "ready"
    return "unknown"


def _classify_activity(text: str) -> str | None:
    value = text.casefold()
    if re.search(r"\b(?:printing|print(?:ing)? in progress|udskriver)\b", value):
        return "printing"
    if any(word in value for word in ("sleep", "energy saver", "dvale", "energispare")):
        return "sleeping"
    if re.search(r"\b(?:warming up|warmup|initializing|opvarmer)\b", value):
        return "warming_up"
    if re.search(r"\bidle\b", value):
        return "idle"
    return None


def _percent(match: re.Match[str]) -> int:
    return max(0, min(100, int(match.group(1))))


async def _get(
    client: httpx.AsyncClient, address: str, path: str, *, https: bool = False
) -> httpx.Response:
    host = normalize_address(address)
    scheme = "https" if https else "http"
    response = await client.get(f"{scheme}://{host}{path}", follow_redirects=False)
    if len(response.content) > 2 * 1024 * 1024:
        raise ValueError("Printer response exceeded the 2 MiB limit")
    return response


async def collect_hp(
    address: str, client: httpx.AsyncClient | None = None
) -> Collected:
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=5, follow_redirects=False)
    assert client is not None
    try:
        response = await _get(client, address, "/hp/device/supply_status.htm")
        if response.status_code >= 400 or "<html" not in response.text.casefold():
            response = await _get(client, address, "/")
        text = unescape(_selector_text(response.content))
        model_match = re.search(r"HP\s+(?:Color\s+)?LaserJet\s+P2055dn\b", text, re.I)
        supplies = []
        patterns = (
            (
                r"(?:Black|Sort)\s+(?:Toner|Cartridge|patron)\*?.{0,120}?(\d{1,3})\s*%",
                "black",
                "toner",
            ),
            (
                r"(\d{1,3})\s*%.{0,120}?(?:Black|Sort)\s+(?:Toner|Cartridge|patron)",
                "black",
                "toner",
            ),
        )
        for pattern, color, kind in patterns:
            match = re.search(pattern, text, re.I | re.S)
            if match:
                supplies.append(
                    {
                        "key": f"{kind}:{color}",
                        "name": "Black toner",
                        "kind": kind,
                        "color": color,
                        "percent": _percent(match),
                        "state": "ok",
                        "part_number": None,
                        "serial_number": None,
                    }
                )
                break
        status = _classify_status(text)
        if status == "unknown":
            status_response = await _get(client, address, "/")
            if status_response.status_code < 400:
                status_text = unescape(_selector_text(status_response.content))
                text = f"{text} {status_text}"
                status = _classify_status(status_text)
        return Collected(
            "hp_p2055_web",
            model_match.group(0).strip() if model_match else "HP LaserJet P2055dn",
            operational_status=status,
            activity=_classify_activity(text),
            components={"printer": status},
            supplies=supplies,
            alerts=_alerts_from_text(text),
            observed_sections=["identity", "status", "activity", "supplies", "alerts"],
        )
    finally:
        if own_client:
            await client.aclose()


async def collect_bizhub_4422(
    address: str, client: httpx.AsyncClient | None = None
) -> Collected:
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=5, follow_redirects=False)
    assert client is not None
    try:
        response = await _get(client, address, "/webglue/rawcontent?c=Status")
        data = response.json()
        nodes = data.get("nodes", {})
        supply_data = nodes.get("supplies", {})
        supplies = []
        for name, raw in supply_data.items():
            if not isinstance(raw, dict):
                continue
            kind_id = raw.get("type")
            kind = (
                "toner"
                if kind_id == 2
                else "drum"
                if kind_id in (3, 4)
                else "maintenance"
                if kind_id == 5
                else "other"
            )
            percent = (
                raw.get("percentFull")
                if raw.get("hasValidLevel") and raw.get("dataValid")
                else None
            )
            supplies.append(
                {
                    "key": str(raw.get("npaId", name)),
                    "name": name,
                    "kind": kind,
                    "color": _color_name(raw.get("color")),
                    "percent": percent,
                    "state": str(raw.get("currentStatus", "unknown")).casefold(),
                    "part_number": raw.get("partNumber", "").strip() or None,
                    "serial_number": raw.get("serialNumber") or None,
                }
            )
        alerts = []
        status = nodes.get("status", {})
        for key, value in status.items() if isinstance(status, dict) else []:
            if isinstance(value, dict) and value.get("status") not in (
                None,
                0,
                "OK",
                "clear",
            ):
                alerts.append(
                    {
                        "key": f"device:{key}:{value.get('status')}",
                        "severity": "error",
                        "message": str(value.get("statusText") or value.get("status"))[
                            :500
                        ],
                    }
                )
        return Collected(
            "km_bizhub_4422_web",
            model="Konica Minolta bizhub 4422",
            serial_number=nodes.get("serialNumber"),
            operational_status="error" if alerts else "ready",
            activity=_classify_activity(str(data)),
            components={"printer": "error" if alerts else "ready"},
            supplies=supplies,
            alerts=alerts,
            observed_sections=["identity", "status", "activity", "supplies", "alerts"],
        )
    finally:
        if own_client:
            await client.aclose()


async def collect_bizhub_758(
    address: str, client: httpx.AsyncClient | None = None
) -> Collected:
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(10, connect=3),
            follow_redirects=False,
            headers={"User-Agent": "Mozilla/5.0 PrinterWatcher/1.0"},
        )
    assert client is not None
    try:
        # The public status document reads guest session cookies initialized by the device's landing page.
        host = normalize_address(address)
        await client.get(f"http://{host}/wcd/index.html", follow_redirects=False)
        await client.get(f"http://{host}/wcd/init.js", follow_redirects=False)
        for name, value in {
            "usr": "",
            "param": "",
            "pf": "Win32",
            "selno": "En",
            "lang": "En",
            "vm": "Html",
            "uatype": "NN",
            "bv": "Chrome/130.0",
            "favmode": "false",
            "abbrCheckCookieFlg": "false",
        }.items():
            client.cookies.set(name, value, domain=host, path="/")
        response = await _get(client, address, "/wcd/system_device.xml")
        root = ET.fromstring(response.content)
        flattened = " ".join((item.text or "").strip() for item in root.iter())
        model = (
            "Konica Minolta bizhub 758"
            if "bizhub 758" in flattened.casefold()
            else None
        )
        supplies = []
        # The XML contains an ordered vendor data block. Extract only known supply labels and levels.
        label_aliases = {
            "toner (black)": ("toner:black", "Black toner", "toner", "black"),
            "toner (cyan)": ("toner:cyan", "Cyan toner", "toner", "cyan"),
            "toner (magenta)": ("toner:magenta", "Magenta toner", "toner", "magenta"),
            "toner (yellow)": ("toner:yellow", "Yellow toner", "toner", "yellow"),
        }
        tokens = flattened.split()
        lowered = [token.casefold() for token in tokens]
        for label, (key, name, kind, color) in label_aliases.items():
            parts = label.split()
            for index in range(len(tokens)):
                if " ".join(lowered[index : index + len(parts)]) == label:
                    next_tokens = tokens[index + len(parts) : index + len(parts) + 5]
                    number = next(
                        (
                            int(item)
                            for item in next_tokens
                            if item.isdigit() and 0 <= int(item) <= 100
                        ),
                        None,
                    )
                    if number is not None:
                        supplies.append(
                            {
                                "key": key,
                                "name": name,
                                "kind": kind,
                                "color": color,
                                "percent": number,
                                "state": "ok",
                                "part_number": None,
                                "serial_number": None,
                            }
                        )
                    break
        return Collected(
            "km_bizhub_758_web",
            model=model or "Konica Minolta bizhub 758",
            operational_status="ready",
            activity=_classify_activity(flattened),
            components={"printer": "ready"},
            supplies=supplies,
            observed_sections=["identity", "status", "activity", "supplies"],
        )
    except (ET.ParseError, ValueError) as exc:
        raise ValueError(f"Could not parse bizhub 758 guest status: {exc}") from exc
    finally:
        if own_client:
            await client.aclose()


_RICOH_LOGIN_LABEL = r"(?:Logget\s+på|Logged\s+in(?:\s+as)?)\s*:"
_RICOH_LOGIN_NOTICE = re.compile(
    rf"{_RICOH_LOGIN_LABEL}\s*\[([^\[\]\r\n]{{1,255}})\]", re.I
)


def _ricoh_panel_user(page: Selector) -> tuple[bool, str | None]:
    summary = page.css("#machine")
    if not summary or not summary[0].css('dt a[href*="getStatus.cgi#linkSystem"]'):
        return False, None

    users = set()
    for section in summary[0].css("dl"):
        if not section.css('dt a[href*="getStatus.cgi#linkStateMsg"]'):
            continue
        for item in section.css("dd"):
            message = item.get_all_text(separator=" ", strip=True)
            if not re.match(_RICOH_LOGIN_LABEL, message, re.I):
                continue
            match = _RICOH_LOGIN_NOTICE.fullmatch(message)
            if not match or not match[1].strip():
                return False, None
            users.add(match[1].strip())
    if len(users) > 1:
        return False, None
    return True, next(iter(users), None)


async def collect_ricoh_im_c4510(
    address: str, client: httpx.AsyncClient | None = None
) -> Collected:
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=5, follow_redirects=False)
    assert client is not None
    try:
        path = "/web/guest/da/websys/webArch/topPage.cgi"
        response = await _get(client, address, path)
        response.raise_for_status()
        page = Selector(response.content)
        user_observed, panel_user = _ricoh_panel_user(page)
        text = _RICOH_LOGIN_NOTICE.sub("", unescape(_selector_text(response.content)))
        components = {}
        component_labels = (
            "System",
            "Toner",
            "Resttonerbeholder",
            "Kassette",
            "Modtagebakke",
            "Printer",
            "Copier",
            "Scanner",
            "Fax",
        )
        states = r"OK|Ready|Klar|Papir opbrugt|Paper exhausted|Error|Fejl|Near Empty|Low toner"
        for label in component_labels:
            match = re.search(
                rf"\b{re.escape(label)}\s+(?:Status\s+)?({states})\b", text, re.I
            )
            if match:
                components[label.casefold()] = _classify_status(match.group(1))
        statuses = set(components.values())
        status = (
            "error"
            if "error" in statuses
            else "warning"
            if "warning" in statuses
            else "ready"
            if statuses or re.search(r"\bStatus\s+OK\b", text, re.I)
            else _classify_status(text)
        )
        alerts = _alerts_from_text(text)
        # Ricoh guest summary does not include numeric toner levels; SNMP supplements supplies when available.
        sections = ["identity", "status", "activity", "alerts"]
        if user_observed:
            sections.append("panel_user")
        return Collected(
            "ricoh_im_c4510_web",
            model="Ricoh IM C4510",
            operational_status=status,
            activity=_classify_activity(text),
            components=components or {"printer": status},
            alerts=alerts,
            observed_sections=sections,
            panel_user=panel_user,
        )
    finally:
        if own_client:
            await client.aclose()


def _alerts_from_text(text: str) -> list[dict]:
    normalized = re.sub(r"\s+", " ", text)
    alerts = []
    for pattern, message in (
        (r"Paper (?:out|exhausted)|Papir opbrugt", "Paper tray is empty"),
        (r"(?:Toner|Cartridge).{0,30}(?:empty|exhausted|tom)", "Toner is empty"),
        (
            r"(?:Paper|Papir|Tray|Kassette).{0,30}(?:jam(?:med)?|stop|error|fejl)",
            "Paper or tray error",
        ),
    ):
        if re.search(pattern, normalized, re.I):
            alerts.append(
                {
                    "key": f"web:{message.casefold().replace(' ', '-')}",
                    "severity": "error",
                    "message": message,
                }
            )
    return alerts


def _color_name(value: object) -> str | None:
    color = str(value or "").casefold()
    return color if color in {"black", "cyan", "magenta", "yellow"} else None


async def collect_web(
    address: str, adapter: str | None, client: httpx.AsyncClient | None = None
) -> Collected:
    host = normalize_address(address)
    if adapter is None:
        async with httpx.AsyncClient(timeout=3, follow_redirects=False) as probe:
            response = await probe.get(f"http://{host}/", follow_redirects=False)
        title = Selector(response.text).css("title::text").get() or ""
        title = unescape(title).casefold()
        adapter = (
            "hp_p2055"
            if "hp" in title and "laserjet" in title
            else "km_4422"
            if "bizhub 4422" in title
            else "ricoh_im_c4510"
            if "web image monitor" in title
            else "km_758"
            if "bizhub 758" in title
            else None
        )
    collectors = {
        "hp_p2055": collect_hp,
        "km_4422": collect_bizhub_4422,
        "km_758": collect_bizhub_758,
        "ricoh_im_c4510": collect_ricoh_im_c4510,
    }
    if adapter not in collectors:
        raise ValueError("No verified web adapter for this printer model")
    return await collectors[adapter](host, client)
