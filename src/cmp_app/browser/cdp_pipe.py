"""Cross-platform launcher for Chrome with --remote-debugging-pipe (fd 3 input, fd 4 output).

- On POSIX (Linux/Ubuntu): maps OS pipe descriptors directly to child fd 3 and fd 4 via dup2.
- On Windows: populates STARTUPINFO.cbReserved2 / lpReserved2 UCRT fd inheritance table via
  Win32 CreateProcessW so Chromium's _get_osfhandle(3) and _get_osfhandle(4) receive the pipes.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from typing import BinaryIO


@dataclass
class PipeLaunchedProcess:
    pid: int
    write_stream: BinaryIO
    read_stream: BinaryIO
    popen: subprocess.Popen[bytes] | None = None
    _win_process_handle: int = 0

    def poll(self) -> int | None:
        if self.popen is not None:
            return self.popen.poll()
        if sys.platform == "win32" and self._win_process_handle:
            import ctypes

            exit_code = ctypes.c_ulong(0)
            ok = ctypes.windll.kernel32.GetExitCodeProcess(
                self._win_process_handle, ctypes.byref(exit_code)
            )
            if ok and exit_code.value == 259:  # STILL_ACTIVE
                return None
            return int(exit_code.value)
        return 0

    def terminate(self) -> None:
        if self.popen is not None:
            try:
                self.popen.terminate()
            except Exception:
                pass
        elif sys.platform == "win32" and self._win_process_handle:
            import ctypes

            try:
                ctypes.windll.kernel32.TerminateProcess(self._win_process_handle, 0)
            except Exception:
                pass

    def kill(self) -> None:
        if self.popen is not None:
            try:
                self.popen.kill()
            except Exception:
                pass
        else:
            self.terminate()

    def close_handles(self) -> None:
        for stream in (self.write_stream, self.read_stream):
            try:
                stream.close()
            except Exception:
                pass
        if sys.platform == "win32" and self._win_process_handle:
            import ctypes

            try:
                ctypes.windll.kernel32.CloseHandle(self._win_process_handle)
            except Exception:
                pass
            self._win_process_handle = 0


def launch_chrome_with_cdp_pipe(
    cmd: list[str], env: dict[str, str] | None = None, *, start_hidden: bool = False
) -> PipeLaunchedProcess:
    """Launch Chrome process with fd 3 (CDP in) and fd 4 (CDP out) pipes attached."""
    if sys.platform == "win32":
        return _launch_windows_pipe(cmd, env=env, start_hidden=start_hidden)
    return _launch_posix_pipe(cmd, env=env)


def _launch_posix_pipe(
    cmd: list[str], env: dict[str, str] | None = None
) -> PipeLaunchedProcess:
    chrome_in_r, host_to_chrome_w = os.pipe()
    host_from_chrome_r, chrome_out_w = os.pipe()

    def _setup_child_fds() -> None:
        r_fd = chrome_in_r
        w_fd = chrome_out_w
        if w_fd == 3:
            w_fd = os.dup(w_fd)
        if r_fd != 3:
            os.dup2(r_fd, 3)
        if w_fd != 4:
            os.dup2(w_fd, 4)
        os.set_inheritable(3, True)
        os.set_inheritable(4, True)

        # Close all other inherited descriptors >= 5 cleanly
        open_fds: list[int] = []
        try:
            for entry in os.listdir("/proc/self/fd"):
                try:
                    fd_num = int(entry)
                    if fd_num >= 5:
                        open_fds.append(fd_num)
                except ValueError:
                    pass
        except OSError:
            os.closerange(5, 4096)
            return
        for fd_num in open_fds:
            try:
                os.close(fd_num)
            except OSError:
                pass

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            preexec_fn=_setup_child_fds,
            close_fds=False,
        )
    except Exception:
        for fd in (chrome_in_r, host_to_chrome_w, host_from_chrome_r, chrome_out_w):
            try:
                os.close(fd)
            except OSError:
                pass
        raise

    os.close(chrome_in_r)
    os.close(chrome_out_w)

    write_stream = os.fdopen(host_to_chrome_w, "wb", buffering=0)
    read_stream = os.fdopen(host_from_chrome_r, "rb", buffering=0)
    return PipeLaunchedProcess(
        pid=proc.pid,
        write_stream=write_stream,
        read_stream=read_stream,
        popen=proc,
    )


def _launch_windows_pipe(
    cmd: list[str], env: dict[str, str] | None = None, *, start_hidden: bool = False
) -> PipeLaunchedProcess:
    """Windows CreateProcessW launcher passing Win32 pipe handles as CRT fd 3 and fd 4."""
    import ctypes
    import msvcrt
    import struct
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    HANDLE_FLAG_INHERIT = 0x00000001
    FOPEN = 0x01
    FPIPE = 0x08
    STARTF_USESHOWWINDOW = 0x00000001
    SW_SHOWNOACTIVATE = 4
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    ptr_size = ctypes.sizeof(ctypes.c_void_p)
    ptr_fmt = "<Q" if ptr_size == 8 else "<I"

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", wintypes.LPVOID),
            ("bInheritHandle", wintypes.BOOL),
        ]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)

    chrome_in_r = wintypes.HANDLE()
    host_to_chrome_w = wintypes.HANDLE()
    host_from_chrome_r = wintypes.HANDLE()
    chrome_out_w = wintypes.HANDLE()

    if not kernel32.CreatePipe(
        ctypes.byref(chrome_in_r), ctypes.byref(host_to_chrome_w), ctypes.byref(sa), 0
    ):
        raise OSError(ctypes.get_last_error(), "CreatePipe (CDP input) failed")

    if not kernel32.CreatePipe(
        ctypes.byref(host_from_chrome_r), ctypes.byref(chrome_out_w), ctypes.byref(sa), 0
    ):
        kernel32.CloseHandle(chrome_in_r)
        kernel32.CloseHandle(host_to_chrome_w)
        raise OSError(ctypes.get_last_error(), "CreatePipe (CDP output) failed")

    # Ensure parent ends are NOT inherited by Chrome
    kernel32.SetHandleInformation(host_to_chrome_w, HANDLE_FLAG_INHERIT, 0)
    kernel32.SetHandleInformation(host_from_chrome_r, HANDLE_FLAG_INHERIT, 0)

    # Build UCRT lpReserved2 table for 5 descriptors (0, 1, 2 unused; 3=chrome_in_r, 4=chrome_out_w)
    num_fds = 5
    flags = bytes([0, 0, 0, FOPEN | FPIPE, FOPEN | FPIPE])
    inv_u = (1 << (ptr_size * 8)) - 1
    handles_blob = b"".join(
        struct.pack(ptr_fmt, h)
        for h in [
            inv_u,
            inv_u,
            inv_u,
            int(chrome_in_r.value or 0),
            int(chrome_out_w.value or 0),
        ]
    )
    reserved_bytes = struct.pack("<I", num_fds) + flags + handles_blob
    reserved_buf = (ctypes.c_ubyte * len(reserved_bytes)).from_buffer_copy(reserved_bytes)

    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(STARTUPINFOW)
    si.cbReserved2 = len(reserved_bytes)
    si.lpReserved2 = reserved_buf
    if start_hidden:
        si.dwFlags = STARTF_USESHOWWINDOW
        si.wShowWindow = SW_SHOWNOACTIVATE

    pi = PROCESS_INFORMATION()
    cmdline = subprocess.list2cmdline(cmd)
    cmdline_buf = ctypes.create_unicode_buffer(cmdline)

    env_block = None
    creation_flags = 0
    if env is not None:
        CREATE_UNICODE_ENVIRONMENT = 0x00000400
        creation_flags |= CREATE_UNICODE_ENVIRONMENT
        joined = "\x00".join(f"{k}={v}" for k, v in env.items()) + "\x00\x00"
        env_block = ctypes.create_unicode_buffer(joined)

    ok = kernel32.CreateProcessW(
        None,
        cmdline_buf,
        None,
        None,
        True,  # bInheritHandles
        creation_flags,
        env_block,
        None,
        ctypes.byref(si),
        ctypes.byref(pi),
    )

    # Child has inherited its pipe ends; close parent copies of child ends
    kernel32.CloseHandle(chrome_in_r)
    kernel32.CloseHandle(chrome_out_w)

    if not ok:
        err = ctypes.get_last_error()
        kernel32.CloseHandle(host_to_chrome_w)
        kernel32.CloseHandle(host_from_chrome_r)
        raise OSError(err, f"CreateProcessW failed launching Chrome (error {err})")

    kernel32.CloseHandle(pi.hThread)

    w_fd = msvcrt.open_osfhandle(int(host_to_chrome_w.value), 0)
    r_fd = msvcrt.open_osfhandle(int(host_from_chrome_r.value), os.O_RDONLY)
    write_stream = os.fdopen(w_fd, "wb", buffering=0)
    read_stream = os.fdopen(r_fd, "rb", buffering=0)

    return PipeLaunchedProcess(
        pid=int(pi.dwProcessId),
        write_stream=write_stream,
        read_stream=read_stream,
        popen=None,
        _win_process_handle=int(pi.hProcess),
    )
