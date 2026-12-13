"""Run Windows pytest on a private desktop without switching the user's input desktop."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

import win32api
import win32con
import win32event
import win32job
import win32process
import win32service

_KEY = "AUTOAPPLY_TEST_DESKTOP"
_PREFIX = "AutoApplyTests-"


def _name(handle):
    return win32service.GetUserObjectInformation(handle, win32con.UOI_NAME)


def check_desktop(expected):
    actual = _name(win32service.GetThreadDesktop(win32api.GetCurrentThreadId()))
    active = _name(win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS))
    if not expected.startswith(_PREFIX) or actual != expected or actual.casefold() == active.casefold():
        raise RuntimeError("Test desktop isolation failed. Refusing to run on the interactive desktop.")
    return actual


def _child(output, args):
    # Parent owns the desktop and displays the log. Do not inherit any GUI handles.
    with open(output, "ab", buffering=0) as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        sys.stdout = open(1, "w", encoding="utf-8", errors="replace", buffering=1, closefd=False)
        sys.stderr = open(2, "w", encoding="utf-8", errors="replace", buffering=1, closefd=False)
        expected = os.environ[_KEY]
        check_desktop(expected)
        subprocess.run([sys.executable, __file__, "--probe"], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        print(f"Verified isolated Windows test desktop for pytest and child processes ({expected}).")
        import pytest

        return pytest.main(args)


def isolate(args):
    if _KEY in os.environ:
        check_desktop(os.environ[_KEY])
        return None  # Already on the verified desktop. Let pytest run normally.

    # subprocess.STARTUPINFO.copy() drops dynamically added lpDesktop attributes.
    # Use the Win32 structure directly. A hidden console alone does not isolate GUI children.
    name = _PREFIX + uuid.uuid4().hex
    station = _name(win32service.GetProcessWindowStation())
    desktop = win32service.CreateDesktop(name, 0, win32con.GENERIC_ALL, None)
    startup = win32process.STARTUPINFO()
    startup.lpDesktop = station + "\\" + name
    startup.dwFlags = win32con.STARTF_USESHOWWINDOW
    startup.wShowWindow = win32con.SW_HIDE
    job = win32job.CreateJobObject(None, "")
    limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
    try:
        with tempfile.TemporaryDirectory(prefix="autoapply-test-") as directory:
            output = Path(directory, "pytest.log")
            output.touch()
            command = subprocess.list2cmdline([sys.executable, __file__, str(output), *args])
            process, thread, _, _ = win32process.CreateProcess(
                sys.executable, command, None, None, False,
                win32con.CREATE_NO_WINDOW | win32con.CREATE_SUSPENDED,
                {**os.environ, _KEY: name}, None, startup)
            try:
                win32job.AssignProcessToJobObject(job, process)
                win32process.ResumeThread(thread)
            except BaseException:
                win32process.TerminateProcess(process, 1)
                raise
            with output.open("rb") as stream:
                while True:
                    done = win32event.WaitForSingleObject(process, 200) == win32event.WAIT_OBJECT_0
                    data = stream.read()
                    if data:
                        sys.stdout.buffer.write(data)
                        sys.stdout.buffer.flush()
                    if done:
                        return win32process.GetExitCodeProcess(process)
    finally:
        job.Close()
        desktop.CloseDesktop()


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        check_desktop(os.environ[_KEY])
    else:
        raise SystemExit(_child(sys.argv[1], sys.argv[2:]))
