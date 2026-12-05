"""Mute the Windows audio sessions of one disposable game process."""

from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import time
import uuid


HRESULT = ct.c_long
COM_POINTER = ct.c_void_p
COM_OUT = ct.POINTER(COM_POINTER)
DEVICE_ENUMERATOR = "bcde0395-e52f-467c-8e3d-c4579291692e"
DEVICE_ENUMERATOR_INTERFACE = "a95664d2-9614-4f35-a746-de8db63617e6"
SESSION_MANAGER = "77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f"
SESSION_CONTROL = "bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"
SIMPLE_VOLUME = "87ce5498-68d6-44e5-9215-6da47ef883d8"


def guid(value):
    return (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le)


def method(pointer, slot, result, *parameters):
    vtable = ct.cast(pointer, ct.POINTER(ct.POINTER(COM_POINTER))).contents
    return ct.WINFUNCTYPE(result, COM_POINTER, *parameters)(vtable[slot])


@contextmanager
def interface(pointer):
    try:
        yield pointer
    finally:
        method(pointer, 2, wt.ULONG)(pointer)


def checked(result):
    if result < 0:
        raise OSError(f"Core Audio HRESULT 0x{result & 0xFFFFFFFF:08X}")


def get_interface(pointer, slot, parameters=(), arguments=()):
    result = COM_POINTER()
    checked(method(pointer, slot, HRESULT, *parameters, COM_OUT)(pointer, *arguments, ct.byref(result)))
    return interface(result)


def mute_sessions(enumerator, process_id):
    muted = False
    # Active output endpoints. Select sessions by PID, never by application name.
    with get_interface(enumerator, 3, (ct.c_int, wt.DWORD), (0, 1)) as devices:
        device_count = wt.UINT()
        checked(method(devices, 3, HRESULT, ct.POINTER(wt.UINT))(devices, ct.byref(device_count)))
        for device_index in range(device_count.value):
            with get_interface(devices, 4, (wt.UINT,), (device_index,)) as device:
                with get_interface(device, 3, (ct.c_void_p, wt.DWORD, ct.c_void_p),
                                   (ct.byref(guid(SESSION_MANAGER)), 23, None)) as manager:
                    with get_interface(manager, 5) as sessions:
                        muted = mute_process_sessions(sessions, process_id) or muted
    return muted


def mute_process_sessions(sessions, process_id):
    count = ct.c_int()
    checked(method(sessions, 3, HRESULT, ct.POINTER(ct.c_int))(sessions, ct.byref(count)))
    muted = False
    for index in range(count.value):
        with get_interface(sessions, 4, (ct.c_int,), (index,)) as session:
            with get_interface(session, 0, (ct.c_void_p,), (ct.byref(guid(SESSION_CONTROL)),)) as control:
                pid = wt.DWORD()
                result = method(control, 14, HRESULT, ct.POINTER(wt.DWORD))(control, ct.byref(pid))
                if result != 0 or pid.value != process_id:
                    continue
            with get_interface(session, 0, (ct.c_void_p,), (ct.byref(guid(SIMPLE_VOLUME)),)) as volume:
                is_muted = wt.BOOL()
                checked(method(volume, 6, HRESULT, ct.POINTER(wt.BOOL))(volume, ct.byref(is_muted)))
                if not is_muted.value:
                    checked(method(volume, 5, HRESULT, wt.BOOL, ct.c_void_p)(volume, True, None))
                    checked(method(volume, 6, HRESULT, ct.POINTER(wt.BOOL))(volume, ct.byref(is_muted)))
                muted = bool(is_muted.value) or muted
    return muted


def keep_muted(process, report):
    ole = ct.windll.ole32
    try:
        checked(ole.CoInitializeEx(None, 0))
        try:
            enumerator = COM_POINTER()
            checked(ole.CoCreateInstance(ct.byref(guid(DEVICE_ENUMERATOR)), None, 23,
                                         ct.byref(guid(DEVICE_ENUMERATOR_INTERFACE)), ct.byref(enumerator)))
            reported = False
            with interface(enumerator):
                while process.poll() is None:
                    muted = mute_sessions(enumerator, process.pid)
                    if muted and not reported:
                        report(f"PID {process.pid}: Windows confirmed test audio is muted")
                        reported = True
                    time.sleep(2 if muted else 0.15)
        finally:
            ole.CoUninitialize()
    except OSError as error:
        report(f"PID {process.pid}: Windows audio session check ended ({error})")
