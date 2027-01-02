"""Explain safe offline-testing setup for Windows, macOS and Linux.

This module exposes a single pure, standard-library-only helper::

    platform_steps(os_name) -> list[str]

``os_name`` is a short, case-insensitive tag: ``'windows'``, ``'macos'`` (or
``'osx'``) or ``'linux'``.  Any other value -- including ``None``, a number,
or an unknown tag -- falls back to a generic, platform-neutral guide.

The returned list is an ordered sequence of short, plain-text sentences that
walk a beginner through:

1. working only inside the freshly extracted folder, on a machine you control;
2. opening a terminal *inside* that folder;
3. checking -- without assuming anything is installed -- that Python 3.11 or
   newer and a Docker that runs *Linux* containers are available *before* the
   network is cut;
4. noting the CPU architecture and its limits;
5. turning the network off and back on again with the operating system's own
   graphical controls (no privileged commands, no scripted network changes);
6. confirming the machine is really offline;
7. staying away from a remote session and the NOMAD host while testing.

Every string is fixed and human-written.  The function performs no I/O,
executes nothing, downloads nothing, links nowhere, and never interpolates
caller text into any command.
"""


def _normalize(os_name):
    """Map a loose ``os_name`` tag to one of the known keys.

    Unknown, empty, ``None`` or non-string values map to ``'generic'`` so the
    helper always returns a usable guide rather than raising.
    """
    if isinstance(os_name, str):
        token = os_name.strip().lower().replace(' ', '').replace('-', '').replace('_', '')
        if token in ('windows', 'win'):
            return 'windows'
        if token in ('macos', 'mac', 'osx', 'darwin'):
            return 'macos'
        if token == 'linux':
            return 'linux'
    return 'generic'


# Common sentences that apply to every platform.
_PREAMBLE = (
    "Work only inside the folder you just extracted, on a machine you control locally; keep the whole folder and its files private.",
    "Do not disconnect a remote (SSH or browser) session, and do not run this on the NOMAD host: cutting its network also drops your only way in.",
)

_POSTSCRIPT = (
    "When you are done, turn the network back on with the same menu or setting you used to turn it off, and confirm the network icon shows connected again before you do anything else.",
)

_TERMINAL = {
    'windows': "Open a terminal inside the extracted folder: in File Explorer click the address bar, type `cmd`, and press Enter (on Windows 11 you can also right-click inside the folder and choose 'Open in Terminal').",
    'macos': "Open a terminal inside the extracted folder: in Finder right-click the folder and choose 'New Terminal Tab at Folder', or open Terminal, type cd followed by a space, drag the folder into the window and press Return.",
    'linux': "Open a terminal inside the extracted folder: in your file manager right-click inside the folder and choose 'Open in Terminal', or start a terminal and change into the folder.",
    'generic': "Open a terminal inside the extracted folder using your file manager's 'Open in Terminal' option, or start a terminal and change into the folder.",
}

_PYTHON = {
    'windows': "Check for Python 3.11 or newer with `py --version`. On Windows `py` is the reliable launcher, while `python3` is not guaranteed, so do not rely on it. If `py` is not recognized, Python is not installed for this shell: note it and move on; do not install anything yet.",
    'macos': "Check for Python 3.11 or newer with `python3 --version`. On macOS `python` is not guaranteed, so `python3` is the reliable name. If `python3` is not recognized, Python is not installed for this shell: note it and move on; do not install anything yet.",
    'linux': "Check for Python 3.11 or newer with `python3 --version`. On Linux `python3` is the reliable name and `python` is not guaranteed. If `python3` is not recognized, Python is not installed for this shell: note it and move on; do not install anything yet.",
    'generic': "Check for Python 3.11 or newer using the Python command available on your system (often `python3`, or `py` on Windows). If the command is not recognized, Python is not installed for this shell: note it and move on; do not install anything yet.",
}
_DOCKER = {
    'windows': "Check Docker with `docker version` and `docker info`; you need a client and a running server. If you use Docker Desktop, open its tray icon and confirm 'Use Docker with Linux containers' is selected -- the offline build needs Linux containers, not Windows containers.",
    'macos': "Check Docker with `docker version` and `docker info`; you need a client and a running server that runs Linux containers (Docker Desktop for Mac or the engine). Confirm in the menu-bar Docker icon that it is running and not set to Windows containers.",
    'linux': "Check Docker with `docker version` and `docker info`; you need a client and a running server configured for Linux containers, the usual default on Linux. If `docker info` is not allowed for your user, note that and check with your administrator instead of using elevated commands.",
    'generic': "Check Docker with `docker version` and `docker info`; you need a client and a running server configured for Linux containers. If the commands are not recognized or not allowed, note that and check with whoever manages the machine instead of using elevated commands.",
}

_ARCH = {
    'windows': "Note the CPU with `echo %PROCESSOR_ARCHITECTURE%`. `AMD64` is x86_64 and `ARM64` is ARM; on ARM Windows, Docker Desktop may need emulation and some Linux containers or images may be unavailable, while on x86_64 they are usually fine.",
    'macos': "Note the CPU with `uname -m`: `arm64` is Apple Silicon and `x86_64` is Intel. On Apple Silicon, Docker Desktop runs Linux containers in a VM; most images work, but some x86-only tools may be slow or unsupported.",
    'linux': "Note the CPU with `uname -m` (for example `x86_64` or `aarch64`) and make sure the toolchain images you need exist for that architecture; a mismatched-architecture image will fail to start.",
    'generic': "Check the CPU architecture (often `uname -m` on Unix-like systems) and make sure the toolchain images you need exist for that architecture; a mismatch will fail to start.",
}

_NET_OFF = {
    'windows': (
        "Turn off Wi-Fi: Settings > Network & internet > Wi-Fi, and flip the 'Wi-Fi' switch to Off; restore it by flipping the same switch back On.",
        "Wired: Settings > Network & internet > Ethernet, and disable that connection; restore it the same way in reverse.",
        "Tethering or a virtual/VM adapter: Settings > Network & internet > Advanced network settings, disable just that adapter and re-enable it later.",
    ),
    'macos': (
        "Turn off Wi-Fi: click the Wi-Fi icon in the menu bar and choose 'Turn Wi-Fi Off'; restore it with 'Turn Wi-Fi On'.",
        "Wired: System Settings > Network, select the Ethernet interface and make the service inactive; re-activate it later.",
        "Tethering or a virtual (VM) interface: disable just that interface in System Settings > Network and re-enable it afterwards.",
    ),
    'linux': (
        "Turn off Wi-Fi: use your desktop's network applet (for example GNOME or KDE) to toggle Wi-Fi off; toggle it back on to restore.",
        "Wired: use the network applet or System Settings to deactivate the wired connection; re-activate it later.",
        "Tethering or a virtual (VM) adapter: disable just that adapter from the applet or the VM's settings, not the whole host, and re-enable it afterwards.",
    ),
    'generic': (
        "Turn off Wi-Fi, Ethernet, tethering, or a virtual/VM adapter using your system's own network applet or settings, with reversible GUI controls, and re-enable it afterwards.",
    ),
}

_CONFIRM = dict.fromkeys(('windows', 'macos', 'linux', 'generic'),
    "Check network settings for all adapters, including Ethernet and mobile connections. "
    "Confirm they are disconnected before the offline test. A failed ping alone cannot prove this.")


def platform_steps(os_name):
    """Return an ordered list of short, plain-text offline-setup steps.

    ``os_name`` selects the guide: ``'windows'``, ``'macos'`` (or ``'osx'``)
    or ``'linux'``; anything else falls back to ``'generic'``.  All four
    variants are exercised inline here, and every returned string is fixed,
    human-written text -- the function performs no I/O, runs nothing, and does
    not assume any particular tool is installed.
    """
    key = _normalize(os_name)
    steps = list(_PREAMBLE)
    steps.append(_TERMINAL[key])
    steps.append(_PYTHON[key])
    steps.append(_DOCKER[key])
    steps.append(_ARCH[key])
    steps.extend(_NET_OFF[key])
    steps.append(_CONFIRM[key])
    steps.extend(_POSTSCRIPT)
    return steps
