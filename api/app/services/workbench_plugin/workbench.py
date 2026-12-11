"""Layout Workbench: the script KiCad runs for the toolbar button.

The first click opens the panel. A later click brings the running panel forward.
"""
from __future__ import annotations

import getpass
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

IDENTIFIER = "com.sevensigma.workbench"
PORT_FILE = Path(tempfile.gettempdir()) / f"kicad-workbench-{getpass.getuser()}.port"
LOG_FILE = Path(tempfile.gettempdir()) / f"kicad-workbench-{getpass.getuser()}.log"


def log_to_file() -> None:
    """Send stdout and stderr to LOG_FILE, also the output of wx and of the C++ code.

    KiCad 10.0.8 starts the plugin with pipes for stdout and stderr. A closed panel hung in a
    write to such a pipe and did not end (2026-12-10). A file never blocks. Each panel start
    empties the file.
    """
    fd = os.open(str(LOG_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    for std in (1, 2):
        os.dup2(fd, std)
    os.close(fd)
    sys.stdout = os.fdopen(1, "w", buffering=1)
    sys.stderr = os.fdopen(2, "w", buffering=1)


def notify_running() -> bool:
    """Ask a running panel to come forward. True when one answered."""
    try:
        port = int(PORT_FILE.read_text().strip())
    except (OSError, ValueError):
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0) as conn:
            conn.sendall(b"show\n")
            return conn.recv(8).startswith(b"ok")
    except OSError:
        return False  # a stale file from a panel that crashed


def listen(wanted: threading.Event) -> socket.socket:
    """Accept "show" from later clicks. Only sets a flag: wx is not thread-safe,
    so a timer in the wx loop reads the flag."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    PORT_FILE.write_text(str(server.getsockname()[1]))

    def loop() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return  # closed on exit
            with conn:
                try:
                    if conn.recv(8).startswith(b"show"):
                        conn.sendall(b"ok\n")
                        wanted.set()
                except OSError:
                    pass

    threading.Thread(target=loop, daemon=True).start()
    return server


def main() -> int:
    if notify_running():
        return 0
    log_to_file()

    import wx
    from kipy import KiCad
    from gloss_kipy import KiCadGone, Session
    from gloss_panel import Panel, Settings, report_error

    app = wx.App(False)
    try:
        kicad = KiCad()
        session = Session(kicad)
    except KiCadGone as e:
        report_error("Layout Workbench",
                     "The Layout Workbench cannot reach the PCB editor.\n\n"
                     f"{e}\n\n"
                     "Open the board in the PCB editor. If it is open, check that "
                     "Preferences > Plugins > Enable KiCad API is on.")
        return 1

    try:
        settings_path = Path(kicad.get_plugin_settings_path(IDENTIFIER)) / "settings.json"
    except Exception:
        settings_path = None

    panel = Panel(session, Settings(settings_path))

    wanted = threading.Event()
    server = listen(wanted)

    def check_wanted(_event=None) -> None:
        if wanted.is_set():
            wanted.clear()
            panel.show()

    timer = wx.Timer(panel)
    panel.Bind(wx.EVT_TIMER, check_wanted, timer)
    timer.Start(250)
    panel.show()
    port = server.getsockname()[1]
    try:
        app.MainLoop()
    finally:
        server.close()
        try:
            if PORT_FILE.read_text().strip() == str(port):
                PORT_FILE.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
