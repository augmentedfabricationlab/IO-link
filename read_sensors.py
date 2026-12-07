"""Read an ifm AL1352 IO-Link master (IoT Core, HTTP/JSON):
   port 1: Trafag FPI 8237 pressure transmitter (0...6 bar g)
   port 2: ifm LDH292 humidity/temperature sensor
"""
import time
import requests

MASTER_IP = "192.168.0.100"
PRESSURE_PORT = 1
HUMIDITY_PORT = 2
INTERVAL_S = 1.0

STATUS = {0: "OK", 1: "maintenance", 2: "out of spec", 3: "function check", 4: "failure"}


def read_pdin(ip: str, port: int) -> bytes:
    """Return the raw process-data-in bytes of one IO-Link port."""
    r = requests.post(
        f"http://{ip}",
        json={"code": "request", "cid": 1,
              "adr": f"/iolinkmaster/port[{port}]/iolinkdevice/pdin/getdata"},
        timeout=2,
    )
    r.raise_for_status()
    msg = r.json()
    if msg.get("code") != 200:
        raise RuntimeError(f"IoT Core error {msg.get('code')} on port {port}")
    return bytes.fromhex(msg["data"]["value"])


def field(raw: bytes, bit_offset: int, bit_len: int, signed: bool = True) -> int:
    """Extract a field using IO-Link bit offsets (offset 0 = LSB of the last byte)."""
    value = (int.from_bytes(raw, "big") >> bit_offset) & ((1 << bit_len) - 1)
    if signed and value & (1 << (bit_len - 1)):
        value -= 1 << bit_len
    return value


def decode_ldh292(raw: bytes) -> dict:
    # 64 bit: humidity @ bit 48 (int16, x0.1 %RH), temperature @ bit 16 (int16, x0.1 deg C)
    return {
        "humidity_pct": field(raw, 48, 16) * 0.1,
        "temperature_c": field(raw, 16, 16) * 0.1,
    }


def _decode_trafag_dword(dw: bytes):
    """One 32-bit block: value int16 @16, scale int8 @8, status @4..7, SSC bits 0..1."""
    value = field(dw, 16, 16)
    scale = field(dw, 8, 8)
    status = field(dw, 4, 4, signed=False)
    ssc1, ssc2 = bool(dw[3] & 0x01), bool(dw[3] & 0x02)
    out_of_range = value in (-32760, 32760)
    return value * 10.0 ** scale, status, (ssc1, ssc2), out_of_range


def decode_fpi8237(raw: bytes) -> dict:
    # 64 bit = Double Word 0 (pressure, Pa) + Double Word 1 (temperature, deg C)
    p_pa, p_status, p_ssc, p_oor = _decode_trafag_dword(raw[0:4])
    t_c, _, _, t_oor = _decode_trafag_dword(raw[4:8])
    return {
        "pressure_bar": p_pa / 1e5,
        "temperature_c": t_c,
        "status": STATUS.get(p_status, p_status),
        "switch_outputs": p_ssc,
        "out_of_range": p_oor or t_oor,
    }


if __name__ == "__main__":
    while True:
        line = []
        try:
            raw = read_pdin(MASTER_IP, PRESSURE_PORT)
            p = decode_fpi8237(raw)
            line.append(f"P: {p['pressure_bar']:.3f} bar  {p['temperature_c']:.1f} °C  [{p['status']}]"
                        + ("  OUT OF RANGE" if p["out_of_range"] else "")
                        + f"  (raw {raw.hex().upper()})")
        except Exception as e:
            line.append(f"P: read failed ({e})")
        try:
            h = decode_ldh292(read_pdin(MASTER_IP, HUMIDITY_PORT))
            line.append(f"RH: {h['humidity_pct']:.1f} %  {h['temperature_c']:.1f} °C")
        except Exception as e:
            line.append(f"RH: read failed ({e})")
        print("   |   ".join(line))
        time.sleep(INTERVAL_S)
