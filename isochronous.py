"""Bounded WinUSB reads on the Roxio analog IN endpoint."""
import ctypes as c
from contextlib import ExitStack
from collections import deque
from ctypes import wintypes as w
from roxio_probe import kernel


class Pipe(c.Structure):
    _fields_ = [("kind", w.ULONG), ("ep", c.c_ubyte), ("maximum", w.USHORT),
                ("interval", c.c_ubyte), ("capacity", w.ULONG)]


class Packet(c.Structure):
    _fields_ = [("offset", w.ULONG), ("length", w.ULONG), ("status", w.ULONG)]


class Overlapped(c.Structure):
    _fields_ = [("internal", c.c_size_t), ("high", c.c_size_t),
                ("offset", c.c_uint64), ("event", w.HANDLE)]


def check(success):
    if not success:
        raise c.WinError(c.get_last_error())


def burst(usb, handle, file, alt=6):
    """Read 128 ms of high-speed data. Each packet retains its status and length."""
    return next(stream(usb, handle, file, alt, blocks=1, count=1024))


def stream(usb, handle, file, alt, blocks, count=320):
    """Queue overlapping reads, yielding packet lists in USB submission order."""
    kernel.CreateEventW.restype = w.HANDLE
    kernel.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    kernel.WaitForSingleObject.restype = w.DWORD
    kernel.CancelIoEx.argtypes = (w.HANDLE, c.POINTER(Overlapped))
    kernel.GetOverlappedResult.argtypes = (w.HANDLE, c.POINTER(Overlapped), w.LPDWORD, w.BOOL)
    pipe = Pipe()
    check(usb.WinUsb_QueryPipeEx(handle, alt, 1, c.byref(pipe)))
    if (pipe.kind, pipe.ep, pipe.interval) != (1, 0x82, 1) or not 2888 <= pipe.capacity <= 3072:
        raise OSError(f"Unexpected video pipe {bytes(pipe).hex()}")
    size = w.DWORD()
    print(f"Video IN 0x82, alternate {alt}, {pipe.capacity} bytes/interval")
    queue = deque()

    def submit(slot, continuing):
        data, desc, registered, ov = slot
        check(kernel.ResetEvent(w.HANDLE(ov.event)))
        c.memset(c.byref(ov), 0, Overlapped.event.offset)
        c.memset(desc, 0, c.sizeof(desc))
        queue.append(slot)
        ok = usb.WinUsb_ReadIsochPipeAsap(registered, 0, len(data), continuing, count,
                                          desc, c.byref(ov))
        if not ok and c.get_last_error() != 997:  # ERROR_IO_PENDING
            queue.pop()
            check(False)

    with ExitStack() as resources:
        slots = []
        for _ in range(min(max(5, 960 // count), blocks)):
            data = c.create_string_buffer(pipe.capacity * count)
            desc = (Packet * count)()
            registered = w.HANDLE()
            ov = Overlapped()
            ov.event = kernel.CreateEventW(None, True, False, None)
            check(ov.event)
            resources.callback(kernel.CloseHandle, ov.event)
            check(usb.WinUsb_RegisterIsochBuffer(handle, pipe.ep, data, len(data), c.byref(registered)))
            resources.callback(usb.WinUsb_UnregisterIsochBuffer, registered)
            slots.append((data, desc, registered, ov))
        try:
            for index, slot in enumerate(slots):
                submit(slot, index != 0)
            remaining = blocks - len(slots)
            while queue:
                slot = queue[0]
                data, desc, registered, ov = slot
                if kernel.WaitForSingleObject(ov.event, 2000) != 0:
                    raise TimeoutError("No WinUSB completion in two seconds")
                check(kernel.GetOverlappedResult(file, c.byref(ov), c.byref(size), True))
                queue.popleft()
                packets = unpack(data, desc, pipe.capacity)
                if remaining:
                    submit(slot, True)
                    remaining -= 1
                yield packets
        finally:
            for _, _, _, ov in queue:
                kernel.CancelIoEx(file, c.byref(ov))
            for _, _, _, ov in queue:
                kernel.GetOverlappedResult(file, c.byref(ov), c.byref(size), True)


def unpack(data, desc, capacity):
    packets = []
    base = 0
    for i, d in enumerate(desc):
        # WinUSB splits large requests here. Offset is relative to the subrequest.
        if d.offset == 0 and not d.status:
            base = i * capacity
        start = base + d.offset
        if d.status or d.length > capacity or start != i * capacity:
            packets.append(None)
        else:
            packets.append(data[start:start+d.length])
    return packets
