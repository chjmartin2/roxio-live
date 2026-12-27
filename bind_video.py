"""Select the in-box Microsoft WinUSB model for one Roxio video child only.

Default is a dry run. Use 64-bit Python -I and --install under Windows UAC.
"""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import subprocess
import sys
import winreg

ID = r"USB\VID_1B80&PID_E302&MI_00"
GUID = "{E89ADFC6-52D8-40DF-84F2-C9F41AA9FB3C}"
api = c.WinDLL("setupapi", use_last_error=True)
newdev = c.WinDLL("newdev", use_last_error=True)
api.SetupDiCreateDeviceInfoList.restype = w.HANDLE
ref = c.byref


class Device(c.Structure):
    _fields_ = [("size", w.DWORD), ("guid", c.c_byte * 16), ("node", w.DWORD),
                ("reserved", c.c_size_t)]


class Params(c.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("extra", w.DWORD),
                ("callbacks", c.c_void_p * 5), ("reserved", w.DWORD), ("path", w.WCHAR * 260)]


class Driver(c.Structure):
    _fields_ = [("size", w.DWORD), ("kind", w.DWORD), ("reserved", c.c_size_t),
                ("description", w.WCHAR * 256), ("manufacturer", w.WCHAR * 256),
                ("provider", w.WCHAR * 256), ("date", w.FILETIME), ("version", c.c_uint64)]


class Details(c.Structure):
    _fields_ = [("size", w.DWORD), ("date", w.FILETIME), ("offset", w.DWORD),
                ("length", w.DWORD), ("reserved", c.c_size_t), ("section", w.WCHAR * 256),
                ("inf", w.WCHAR * 260), ("description", w.WCHAR * 256), ("id", w.WCHAR * 1)]


def ensure(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def windows_dir():
    buf = c.create_unicode_buffer(260)
    if not 0 < c.windll.kernel32.GetSystemWindowsDirectoryW(buf, len(buf)) < len(buf):
        raise RuntimeError("Windows directory unavailable")
    return Path(buf.value)


def video_instance():
    # Keep the elevated helper standalone so it works with python -I.
    cfg = c.windll.cfgmgr32
    size = w.ULONG()
    flags = 0x100  # CM_GETIDLIST_FILTER_PRESENT
    if cfg.CM_Get_Device_ID_List_SizeW(ref(size), None, flags):
        raise RuntimeError("Cannot count connected devices")
    ids = c.create_unicode_buffer(size.value)
    if cfg.CM_Get_Device_ID_ListW(None, ids, size, flags):
        raise RuntimeError("Cannot enumerate connected devices")
    matches = [s for s in ids[:].split("\0") if s.upper().startswith(ID + "\\")]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one connected {ID} video interface, found {len(matches)}")
    return matches[0]


def select_driver(handle, device, instance):
    inf = windows_dir() / "INF" / "winusb.inf"
    params = Params(c.sizeof(Params))
    ensure(api.SetupDiGetDeviceInstallParamsW(handle, None, ref(params)))
    params.flags |= 0x10000  # DI_ENUMSINGLEINF
    params.extra |= 0x800  # DI_FLAGSEX_ALLOWEXCLUDEDDRVS
    params.path = str(inf)
    ensure(api.SetupDiSetDeviceInstallParamsW(handle, None, ref(params)))
    ensure(api.SetupDiBuildDriverInfoList(handle, None, 1))  # SPDIT_CLASSDRIVER
    ensure(api.SetupDiOpenDeviceInfoW(handle, instance, None, 2, ref(device)))
    for index in range(32):
        driver = Driver(c.sizeof(Driver))
        if not api.SetupDiEnumDriverInfoW(handle, ref(device), 1, index, ref(driver)):
            if c.get_last_error() == 259:
                break
            ensure(False)
        buf = c.create_string_buffer(8192)
        detail = Details.from_buffer(buf)
        detail.size = c.sizeof(Details)
        ensure(api.SetupDiGetDriverInfoDetailW(handle, ref(device), ref(driver),
                                               buf, len(buf), None))
        model = c.wstring_at(c.addressof(buf) + Details.id.offset)
        print(driver.description, driver.provider, detail.inf, detail.section, model)
        if (model.upper() == r"USB\MS_COMP_WINUSB" and detail.section.upper() == "WINUSB"
                and Path(detail.inf) == inf and driver.provider == "Microsoft"):
            return driver
    raise RuntimeError("No in-box Microsoft WinUSB model found")


def current(path):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
        if ID not in winreg.QueryValueEx(key, "HardwareID")[0]:
            raise RuntimeError("Video hardware ID mismatch")
        try:
            return winreg.QueryValueEx(key, "Service")[0].lower()
        except FileNotFoundError:
            return ""


def publish(instance, path):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path + r"\Device Parameters",
                        0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as params:
        for name in ("DeviceInterfaceGUIDs", "DeviceInterfaceGUID"):
            try:
                value = winreg.QueryValueEx(params, name)[0]
            except FileNotFoundError:
                continue
            if value:
                return
        winreg.SetValueEx(params, "DeviceInterfaceGUIDs", 0, winreg.REG_MULTI_SZ, [GUID])
    subprocess.run([windows_dir() / "System32" / "pnputil.exe", "/restart-device",
                    instance], check=True)


def main(install):
    if c.sizeof(w.HANDLE) != 8:
        raise RuntimeError("Use 64-bit Python")
    if install and not c.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Administrator rights required")
    instance = video_instance()
    path = "SYSTEM\\CurrentControlSet\\Enum\\" + instance
    existing = current(path)
    print(ID, existing or "unbound")
    if existing not in ("", "winusb"):
        raise RuntimeError("Refusing to replace another driver")
    handle = w.HANDLE(api.SetupDiCreateDeviceInfoList(None, None))
    if handle.value == w.HANDLE(-1).value:
        ensure(False)
    try:
        device = Device(c.sizeof(Device))
        driver = select_driver(handle, device, instance)
        status, problem = w.ULONG(), w.ULONG()
        if c.windll.cfgmgr32.CM_Get_DevNode_Status(ref(status), ref(problem), device.node, 0):
            raise RuntimeError("Device no longer present")
        print("Problem code", problem.value)
        if not install:
            return
        if not existing:
            if problem.value != 28 or current(path) or video_instance() != instance:
                raise RuntimeError("Expected missing driver")
            reboot = w.BOOL()
            ensure(newdev.DiInstallDevice(None, handle, ref(device), ref(driver), 0, ref(reboot)))
            if reboot.value:
                sys.exit(3010)
        if current(path) != "winusb" or video_instance() != instance:
            raise RuntimeError("WinUSB service not active")
        publish(instance, path)
    finally:
        api.SetupDiDestroyDeviceInfoList(handle)


if __name__ == "__main__":
    try:
        main(sys.argv[1:] == ["--install"])
    except RuntimeError as error:
        sys.exit(str(error))
    except OSError as error:
        print(error, file=sys.stderr)
        sys.exit(error.winerror or 1)
