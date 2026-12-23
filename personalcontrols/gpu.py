from dataclasses import dataclass

from personalcontrols.runner import Run

QUERY = [
    "nvidia-smi",
    "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
    "--format=csv,noheader,nounits",
]


@dataclass(frozen=True)
class GpuInfo:
    util_percent: int
    temp_c: int
    vram_used_mib: int
    vram_total_mib: int


def read_gpu(run: Run) -> GpuInfo | None:
    """The first card's reading; None when there is no card or any of its values is missing."""
    result = run(QUERY, 5)
    if result.returncode != 0:
        return None
    first_card = result.stdout.partition("\n")[0]
    try:
        # Some drivers print the temperature with decimals.
        util, temp, used, total = (round(float(field)) for field in first_card.split(","))
    except (ValueError, OverflowError):  # "[N/A]", another number of fields, or "inf"
        return None
    return GpuInfo(util, temp, used, total)
