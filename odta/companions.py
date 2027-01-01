"""Opens the marked INDmoney chart and Zone desk beside the agent, each as its own program.

They share nothing with the agent but the files in ~/.odta/signals. So if one of them fails or is
closed, the agent goes on. They also stay open after the agent's day is over.
"""

import logging
import os
import subprocess
import sys
from pathlib import Path

from odta.models.config import CompanionsConfig

logger = logging.getLogger("odta")

CHART, ZONE_DESK = "odta.monitor.indmoney_chart", "odta.zones.server"
SHOW_MINIMIZED = 7  # Windows: in the taskbar, and the agent's window stays in front


def start(config: CompanionsConfig) -> dict[str, subprocess.Popen]:
    """Never raises: the agent trades without them too."""
    running = {}
    if config.zone_desk:
        _say_where()  # first, because it creates the PIN that the program then reads
        # The chart's window shows Zone desk as a tab. Without the chart it opens in the browser
        running["Zone desk"] = _open(ZONE_DESK, *(["--no-browser"] if config.chart else []))
    if config.chart:
        running["The INDmoney chart"] = _open(CHART)
    for name, program in running.items():
        print(f"{name}: {'starting in its own window' if program else 'could not start'}")
    return {name: program for name, program in running.items() if program}


def warn_about_stopped(programs: dict[str, subprocess.Popen]) -> None:
    for name, program in programs.items():
        if program.poll() is not None:
            logger.warning(
                "%s has stopped. It may be open already. If not, double-click %s to see why. "
                "The agent goes on.", name, "zones.bat" if name == "Zone desk" else "chart.bat")


def _say_where() -> None:
    try:
        from odta.zones.server import PORT, Door, wifi_address

        print(f"Zone desk on this laptop: http://localhost:{PORT}")
        if address := wifi_address():
            print(f"On your phone, on the same Wi-Fi: http://{address}:{PORT}   PIN: {Door().pin}")
    except Exception as e:  # noqa: BLE001  only a hint
        logger.warning("The address of Zone desk is not known: %s", e)


def _open(module: str, *arguments: str) -> subprocess.Popen | None:
    options = {"cwd": Path(__file__).parents[1]}
    if os.name == "nt":
        window = subprocess.STARTUPINFO()
        window.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        window.wShowWindow = SHOW_MINIMIZED
        options |= {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": window}
    else:
        options |= {"start_new_session": True, "stdin": subprocess.DEVNULL}
    try:
        return subprocess.Popen([sys.executable, "-m", module, *arguments], **options)
    except Exception as e:  # noqa: BLE001  nothing here may stop the agent
        logger.warning("%s did not start: %s", module, e)
        return None
