from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class HostInfo:
    cpu_percent: float
    ram_used_bytes: int
    ram_total_bytes: int


def read_host() -> HostInfo:
    """Blocks for 0.1 s, so keep it off the interface thread."""
    # With interval=None psutil compares with the previous call on the same thread, and a
    # worker thread may not have one.
    cpu_percent = psutil.cpu_percent(interval=0.1)
    memory = psutil.virtual_memory()
    return HostInfo(cpu_percent, memory.total - memory.available, memory.total)
