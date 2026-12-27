"""Read the Roxio configuration via its parent USB hub. No driver changes."""
import argparse
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import struct
import sys
import winreg
from uuid import UUID

TARGET = "USB\\VID_1B80&PID_E302\\"
VIDEO = "USB\\VID_1B80&PID_E302&MI_00\\"
HUB_GUID = UUID("f18a0e88-c30c-11d0-8815-00a0c906bed8").bytes_le
cfg = c.WinDLL("cfgmgr32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.restype = w.HANDLE
kernel.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID,
                               w.DWORD, w.DWORD, w.HANDLE)
kernel.DeviceIoControl.argtypes = (w.HANDLE, w.DWORD, w.LPVOID, w.DWORD,
                                   w.LPVOID, w.DWORD, w.LPDWORD, w.LPVOID)
kernel.CloseHandle.argtypes = (w.HANDLE,)


def check(code, operation):
    if code:
        raise OSError(f"{operation} failed (CONFIGRET 0x{code:02x})")


def present_ids(prefix):
    size = w.ULONG()
    flags = 0x100  # CM_GETIDLIST_FILTER_PRESENT
    check(cfg.CM_Get_Device_ID_List_SizeW(c.byref(size), None, flags), "Count devices")
    ids = c.create_unicode_buffer(size.value)
    check(cfg.CM_Get_Device_ID_ListW(None, ids, size, flags), "List devices")
    for instance in ids[:].split("\0"):
        if instance.upper().startswith(prefix):
            yield instance


def interface_paths(instance, guid):
    size = w.ULONG()
    check(cfg.CM_Get_Device_Interface_List_SizeW(
        c.byref(size), guid, instance, 0), "Count interface paths")
    paths = c.create_unicode_buffer(size.value)
    check(cfg.CM_Get_Device_Interface_ListW(
        guid, instance, paths, size, 0), "List interface paths")
    return [p for p in paths[:].split("\0") if p]


def target_ports():
    for instance in present_ids(TARGET):
        node, parent, port, length = w.ULONG(), w.ULONG(), w.ULONG(), w.ULONG(4)
        check(cfg.CM_Locate_DevNodeW(c.byref(node), instance, 0), "Locate device")
        check(cfg.CM_Get_DevNode_Registry_PropertyW(
            node, 0x1D, None, c.byref(port), c.byref(length), 0), "Get port")
        check(cfg.CM_Get_Parent(c.byref(parent), node, 0), "Locate hub")
        hub = c.create_unicode_buffer(200)
        check(cfg.CM_Get_Device_IDW(parent, hub, len(hub), 0), "Name hub")
        paths = interface_paths(hub.value, HUB_GUID)
        if not paths:
            raise OSError("Parent hub has no active interface")
        yield paths[0], port.value


def query(handle, function, request, capacity):
    # usbioctl.h: FILE_DEVICE_USB, METHOD_BUFFERED, FILE_ANY_ACCESS.
    ioctl = (0x22 << 16) | (function << 2)
    buffer = c.create_string_buffer(request, capacity)
    count = w.DWORD()
    if not kernel.DeviceIoControl(handle, ioctl, buffer, capacity, buffer,
                                  capacity, c.byref(count), None):
        raise c.WinError(c.get_last_error())
    return buffer.raw[:count.value]


def read_config(path, port):
    handle = kernel.CreateFileW(path, 0, 3, None, 3, 0, None)
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        info = query(handle, 274, struct.pack("<I", port), 4096)
        if len(info) < 35 or struct.unpack_from("<HH", info, 12) != (0x1B80, 0xE302):
            raise OSError("Device changed or hub returned incomplete information")

        def descriptor(size):
            request = struct.pack("<IBBHHH", port, 0x80, 6, 0x0200, 0, size)
            data = query(handle, 260, request, 12 + size)[12:]
            if len(data) != size or data[:2] != b"\x09\x02":
                raise OSError("Incomplete configuration descriptor")
            return data

        header = descriptor(9)
        config = descriptor(int.from_bytes(header[2:4], "little"))
        return info[23], config
    finally:
        kernel.CloseHandle(handle)


def endpoints(config):
    pos = 0
    interface = None
    while pos < len(config):
        length = config[pos]
        if length < 2 or pos + length > len(config):
            raise ValueError(f"Invalid USB descriptor at byte {pos}")
        desc = config[pos:pos + length]
        if desc[1] == 4 and length >= 9:
            interface = desc[2], desc[3], desc[5]
        elif desc[1] == 5 and length >= 7 and interface is not None:
            address, attrs, packet, interval = struct.unpack_from("<BBHB", desc, 2)
            capacity = (packet & 0x7ff) * (1 + ((packet >> 11) & 3))
            yield (*interface, address, attrs & 3, capacity, interval)
        pos += length


def video_path():
    devices = list(present_ids(VIDEO))
    if len(devices) != 1:
        raise OSError("Chip identification requires exactly one connected MI_00")
    instance = devices[0]
    key = "SYSTEM\\CurrentControlSet\\Enum\\" + instance
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as device:
        try:
            service = winreg.QueryValueEx(device, "Service")[0]
        except FileNotFoundError:
            service = ""
        if service.lower() != "winusb":
            raise OSError("MI_00 has no WinUSB binding. No control request sent.")
        with winreg.OpenKey(device, "Device Parameters") as params:
            for name in ("DeviceInterfaceGUIDs", "DeviceInterfaceGUID"):
                try:
                    values = winreg.QueryValueEx(params, name)[0]
                except FileNotFoundError:
                    continue
                for guid in ([values] if isinstance(values, str) else values):
                    paths = interface_paths(instance, UUID(guid).bytes_le)
                    if paths:
                        return paths[0]
    raise OSError("WinUSB is bound but MI_00 has no published interface path")


class SetupPacket(c.LittleEndianStructure):
    _fields_ = [("type", c.c_uint8), ("request", c.c_uint8), ("value", c.c_uint16),
                ("index", c.c_uint16), ("length", c.c_uint16)]


@contextmanager
def open_video():
    path = video_path()
    usb = c.WinDLL("winusb", use_last_error=True)
    usb.WinUsb_Initialize.argtypes = (w.HANDLE, c.POINTER(w.HANDLE))
    usb.WinUsb_ControlTransfer.argtypes = (w.HANDLE, SetupPacket, w.LPVOID,
                                           w.ULONG, w.PULONG, w.LPVOID)
    usb.WinUsb_Free.argtypes = (w.HANDLE,)
    # WinUSB needs read/write access and FILE_FLAG_OVERLAPPED even for this read.
    file = kernel.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)
    if file == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        handle = w.HANDLE()
        if not usb.WinUsb_Initialize(file, c.byref(handle)):
            raise c.WinError(c.get_last_error())
        try:
            yield usb, handle, file
        finally:
            usb.WinUsb_Free(handle)
    finally:
        kernel.CloseHandle(file)


def control(usb, handle, request, index, *, data=None, length=1):
    if data is not None:
        length = len(data)
    setup = SetupPacket(0xC0 if data is None else 0x40, request, 0, index, length)
    buf, count = c.create_string_buffer(data or b"", length), w.ULONG()
    if not usb.WinUsb_ControlTransfer(handle, setup, buf, length, c.byref(count), None):
        raise c.WinError(c.get_last_error())
    if count.value != length:
        raise OSError(f"Short control transfer at 0x{index:02x}")
    return buf.raw


def chip_id():
    with open_video() as (usb, handle, _):
        return control(usb, handle, 0, 0x0A)[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chip-id", action="store_true",
                        help="read the bridge ID via WinUSB on MI_00 (requires binding)")
    if parser.parse_args().chip_id:
        print(f"Bridge register 0x0A = 0x{chip_id():02X}")
        return
    ports = list(target_ports())
    if not ports:
        raise OSError("No connected USB 1B80:E302 found")
    for path, port in ports:
        speed, config = read_config(path, port)
        name = {0: "low", 1: "full", 2: "high", 3: "super"}.get(speed, "unknown")
        print(f"1B80:E302 on port {port}, {name} speed, {len(config)} descriptor bytes")
        print("Interface  Alt  Class  Endpoint  Type       Bytes/interval  bInterval")
        for i, alt, cls, ep, kind, size, interval in endpoints(config):
            transfer = ("control", "iso", "bulk", "interrupt")[kind]
            print(f"{i:9} {alt:4}   0x{cls:02X}      0x{ep:02X}  {transfer:10} {size:14} {interval:10}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
