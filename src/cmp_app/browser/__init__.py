"""Chrome/Chromium process management, CDP extension control, and window embedding."""

from .cdp_client import CdpClient, CdpError
from .discovery import BrowserBinaryInfo, detect_browsers, download_chrome_for_testing
from .process_manager import BrowserProcessManager, ProfileRuntimeState, ProfileStatus

__all__ = [
    "BrowserBinaryInfo",
    "BrowserProcessManager",
    "CdpClient",
    "CdpError",
    "ProfileRuntimeState",
    "ProfileStatus",
    "detect_browsers",
    "download_chrome_for_testing",
]
