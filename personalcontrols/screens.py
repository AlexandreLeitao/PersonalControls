import json

from personalcontrols.runner import Run


def main_screen(run: Run) -> str:
    """The name of the screen that is the main one in KDE, or "" when it cannot tell. Never raises."""
    result = run(["kscreen-doctor", "-j"], 2)
    if result.returncode != 0:
        return ""
    try:
        reading = json.loads(result.stdout)
    except (ValueError, RecursionError):  # deep nesting exhausts the parser
        return ""
    outputs = reading.get("outputs") if isinstance(reading, dict) else None
    for output in outputs if isinstance(outputs, list) else ():
        match output:
            case {"name": str(name), "connected": True, "enabled": True, "priority": int(priority)}:
                if priority == 1 and priority is not True:
                    return name
    return ""
