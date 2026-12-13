import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

# Commands are fixed in this file. No user input is ever passed to a shell.
TIMEOUT_SECONDS = 8


def run_read_only(command: list[str]) -> dict[str, Any]:
    """Run one fixed, read-only command without a shell."""
    executable = command[0]
    if not shutil.which(executable):
        return {"available": False, "error": f"{executable} is not installed"}
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
            shell=False,
        )
        if completed.returncode != 0:
            message = (completed.stderr or completed.stdout or "Command failed").strip()
            return {"available": False, "error": message[:500]}
        return {"available": True, "stdout": completed.stdout}
    except subprocess.TimeoutExpired:
        return {"available": False, "error": f"{executable} timed out"}
    except OSError as exc:
        return {"available": False, "error": str(exc)}


def read_text(path: str) -> str | None:
    try:
        return Path(path).read_text(errors="replace").strip()
    except (OSError, PermissionError):
        return None


def get_cpu_info() -> dict[str, Any]:
    result = run_read_only(["lscpu", "-J"])
    if not result["available"]:
        return {"available": False, "error": result["error"]}
    try:
        rows = json.loads(result["stdout"]).get("lscpu", [])
        values = {row.get("field", "").rstrip(":"): row.get("data") for row in rows}
        return {
            "available": True,
            "model": values.get("Model name"),
            "architecture": values.get("Architecture"),
            "physical_cores": values.get("Core(s) per socket"),
            "sockets": values.get("Socket(s)"),
            "threads": values.get("CPU(s)"),
            "threads_per_core": values.get("Thread(s) per core"),
            "max_mhz": values.get("CPU max MHz"),
            "vendor": values.get("Vendor ID"),
        }
    except (ValueError, TypeError):
        return {"available": False, "error": "Could not parse lscpu output"}


def get_memory_info() -> dict[str, Any]:
    mem = {}
    for line in (read_text("/proc/meminfo") or "").splitlines():
        match = re.match(r"^(\w+):\s+(\d+)\s+kB", line)
        if match:
            mem[match.group(1)] = int(match.group(2)) * 1024

    free_result = run_read_only(["free", "-b"])
    free_summary = None
    if free_result["available"]:
        for line in free_result["stdout"].splitlines():
            if line.startswith("Mem:"):
                parts = line.split()
                if len(parts) >= 7:
                    free_summary = {
                        "total_bytes": int(parts[1]),
                        "used_bytes": int(parts[2]),
                        "free_bytes": int(parts[3]),
                        "available_bytes": int(parts[6]),
                    }
                break

    return {
        "available": bool(mem or free_summary),
        "installed_or_visible_total_bytes": mem.get("MemTotal"),
        "available_to_programs_bytes": mem.get("MemAvailable"),
        "swap_total_bytes": mem.get("SwapTotal"),
        "swap_free_bytes": mem.get("SwapFree"),
        "free_command_summary": free_summary,
        "note": "OS-visible memory is reported here. Physical DIMM slot details require firmware/SMBIOS data.",
    }


def get_storage_info() -> dict[str, Any]:
    result = run_read_only([
        "lsblk", "-J", "-b", "-o",
        "NAME,SIZE,TYPE,ROTA,TRAN,MODEL,FSTYPE,MOUNTPOINTS"
    ])
    if not result["available"]:
        return {"available": False, "error": result["error"]}
    try:
        raw = json.loads(result["stdout"])
        devices = []

        def visit(items):
            for item in items:
                if item.get("type") == "disk":
                    transport = item.get("tran")
                    if transport:
                        kind = transport.upper()
                    elif item.get("name", "").startswith("nvme"):
                        kind = "NVMe"
                    elif item.get("rota") == 1:
                        kind = "Likely SATA/HDD (rotational)"
                    elif item.get("rota") == 0:
                        kind = "SSD (transport not reported)"
                    else:
                        kind = "Unknown"
                    devices.append({
                        "name": item.get("name"),
                        "model": item.get("model"),
                        "size_bytes": item.get("size"),
                        "transport": transport,
                        "type_hint": kind,
                        "rotational": item.get("rota"),
                        "filesystems": item.get("fstype"),
                        "mountpoints": item.get("mountpoints"),
                    })
                visit(item.get("children") or [])

        visit(raw.get("blockdevices", []))
        return {"available": True, "devices": devices}
    except (ValueError, TypeError):
        return {"available": False, "error": "Could not parse lsblk output"}


def get_gpu_info() -> dict[str, Any]:
    result = run_read_only(["lspci", "-nn"])
    if not result["available"]:
        return {"available": False, "error": result["error"]}
    graphics = [
        line.strip()
        for line in result["stdout"].splitlines()
        if re.search(r"VGA compatible controller|3D controller|Display controller", line, re.I)
    ]
    return {"available": True, "graphics_devices": graphics}


def get_motherboard_memory_info() -> dict[str, Any]:
    # dmidecode is optional and may require elevated privileges.
    baseboard = run_read_only(["dmidecode", "--type", "baseboard"])
    memory = run_read_only(["dmidecode", "--type", "memory"])

    board_lines = []
    if baseboard["available"]:
        for line in baseboard["stdout"].splitlines():
            if any(key in line for key in ("Manufacturer:", "Product Name:", "Version:")):
                board_lines.append(line.strip())

    devices = []
    max_capacity = []
    if memory["available"]:
        blocks = re.split(r"\n\s*Memory Device\n", memory["stdout"])
        for block in blocks[1:]:
            item = {}
            for line in block.splitlines():
                if ":" not in line:
                    continue
                key, value = line.strip().split(":", 1)
                if key in ("Size", "Locator", "Bank Locator", "Type", "Speed", "Configured Memory Speed", "Manufacturer", "Part Number"):
                    item[key] = value.strip()
            if item:
                devices.append(item)

        for line in memory["stdout"].splitlines():
            if "Maximum Capacity:" in line:
                max_capacity.append(line.split("Maximum Capacity:", 1)[1].strip())

    if not memory["available"] and not baseboard["available"]:
        return {
            "available": False,
            "error": "dmidecode data is unavailable. It may be missing or require administrator privileges.",
            "slots": None,
            "maximum_capacity": None,
        }

    detected_slots = len(devices) if devices else None
    populated = sum(
        1 for item in devices
        if item.get("Size") and item.get("Size", "").lower() != "no module installed"
    )
    return {
        "available": True,
        "motherboard": board_lines or None,
        "detected_memory_devices": detected_slots,
        "populated_memory_devices": populated if devices else None,
        "empty_memory_devices": (detected_slots - populated) if devices else None,
        "maximum_capacity": max_capacity or None,
        "memory_devices": devices or None,
        "permission_note": (
            None if memory["available"]
            else "DIMM details could not be read. Install dmidecode and check permissions."
        ),
    }


def get_all_hardware() -> dict[str, Any]:
    return {
        "cpu": get_cpu_info(),
        "memory": get_memory_info(),
        "storage": get_storage_info(),
        "gpu": get_gpu_info(),
        "motherboard_memory": get_motherboard_memory_info(),
    }
