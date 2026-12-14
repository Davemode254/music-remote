"""Music Lid: keep music playing with the lid closed, with an optional sleep timer."""
import ctypes as C
import os
import re
import subprocess
import time
import tkinter as tk
import uuid
from ctypes import wintypes as W
from tkinter import messagebox

SAVE = os.path.join(os.environ["LOCALAPPDATA"], "MusicLid.txt")
KEY = ["SCHEME_CURRENT", "SUB_BUTTONS", "LIDACTION"]
powrprof = C.WinDLL("powrprof")


def powercfg(*args):
    return subprocess.run(["powercfg", *args], capture_output=True, text=True,
                          errors="ignore", check=True,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout


def set_lid(ac, dc):
    powercfg("/setacvalueindex", *KEY, str(ac))
    powercfg("/setdcvalueindex", *KEY, str(dc))
    powercfg("/setactive", "SCHEME_CURRENT")


def keep_lid_awake():
    if not os.path.exists(SAVE):  # remember the original setting only once
        ac, dc = re.findall(r"0x[0-9a-fA-F]+", powercfg("/qh", *KEY))[-2:]
        with open(SAVE, "w") as f:
            f.write(f"{int(ac, 16)} {int(dc, 16)}")
    set_lid(0, 0)


def restore_lid():
    if os.path.exists(SAVE):
        with open(SAVE) as f:
            ac, dc = f.read().split()
        set_lid(int(ac, 0), int(dc, 0))
        os.remove(SAVE)


def stay_awake(on):
    C.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


def stop_music():
    C.windll.user32.keybd_event(0xB2, 0, 0, 0)  # media Stop key
    C.windll.user32.keybd_event(0xB2, 0, 2, 0)


# ---- lid open/closed notifications ----
lid_closed = False
CALLBACK = C.WINFUNCTYPE(W.ULONG, C.c_void_p, W.ULONG, C.c_void_p)


def on_lid(_context, _kind, setting):
    global lid_closed
    if setting:  # data byte follows a 16-byte GUID and a 4-byte length
        lid_closed = C.c_ubyte.from_address(setting + 20).value == 0
    return 0


class Subscribe(C.Structure):
    _fields_ = [("Callback", CALLBACK), ("Context", C.c_void_p)]


subscription = Subscribe(CALLBACK(on_lid), None)
handle = C.c_void_p()
guid = (C.c_ubyte * 16).from_buffer_copy(
    uuid.UUID("ba3e0f4d-b817-4094-a2d1-d56379e6a0f3").bytes_le)
powrprof.PowerSettingRegisterNotification(
    C.byref(guid), 2, C.byref(subscription), C.byref(handle))

# ---- window ----
root = tk.Tk()
root.title("Music Lid")
root.resizable(False, False)
mode = "off"
deadline = None
done = False  # timer already fired for this lid closing

minutes = tk.StringVar(value="30")
sleep_after = tk.BooleanVar(value=True)
status = tk.StringVar()


def choose(new):
    global mode, deadline, done
    if new == "timer" and not (minutes.get().isdigit() and int(minutes.get()) > 0):
        messagebox.showerror("Music Lid", "Type the minutes as a whole number.")
        return
    try:
        restore_lid() if new == "off" else keep_lid_awake()
    except Exception as e:
        messagebox.showerror("Music Lid", f"Could not change the lid setting.\n"
                             f"Try running as administrator.\n\n{e}")
        return
    mode, deadline, done = new, None, False
    stay_awake(new != "off")
    for name, button in buttons.items():
        button.config(relief="sunken" if name == new else "raised",
                      bg="#8fd18f" if name == new else "#e8e8e8")


def tick():
    global deadline, done
    if mode == "off":
        status.set("OFF: closing the lid works as normal.")
    elif mode == "keep":
        status.set("KEEP PLAYING: close the lid, music continues.")
    elif not lid_closed:
        deadline, done = None, False
        status.set("SLEEP TIMER: countdown starts when you close the lid.")
    elif not done:
        deadline = deadline or time.monotonic() + int(minutes.get() or 30) * 60
        left = int(deadline - time.monotonic())
        status.set(f"Stopping in {max(left, 0) // 60}m {max(left, 0) % 60}s")
        if left <= 0:
            done = True
            status.set("Music stopped.")
            stop_music()
            stay_awake(False)
            if sleep_after.get():
                root.after(3000, lambda: powrprof.SetSuspendState(0, 0, 0))
    root.after(500, tick)


def quit_app():
    try:
        restore_lid()
    finally:
        root.destroy()


buttons = {}
for row, (name, text) in enumerate([("keep", "Keep playing (lid closed)"),
                                    ("timer", "Sleep timer"),
                                    ("off", "Off (normal Windows)")]):
    buttons[name] = tk.Button(root, text=text, width=34, height=2,
                              command=lambda n=name: choose(n))
    buttons[name].grid(row=row, column=0, columnspan=2, padx=12, pady=4)

tk.Label(root, text="Timer minutes:").grid(row=3, column=0, sticky="e")
tk.Spinbox(root, from_=5, to=240, increment=5, width=6,
           textvariable=minutes).grid(row=3, column=1, sticky="w")
minutes.set("30")
tk.Checkbutton(root, text="Put laptop to sleep when time is up",
               variable=sleep_after).grid(row=4, column=0, columnspan=2)
tk.Label(root, textvariable=status, wraplength=270).grid(
    row=5, column=0, columnspan=2, pady=8)

root.protocol("WM_DELETE_WINDOW", quit_app)
choose("off")
tick()
root.mainloop()
