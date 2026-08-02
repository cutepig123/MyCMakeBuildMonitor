import time

from host.dashboard import Dashboard

d = Dashboard(color=False)
d.on_attach(100, "cmake.exe")
d.set_argv(100, ["cmake", "--build", ".", "--target", "app"])
d.on_attach(101, "cl.exe")
d.set_argv(101, ["cl.exe", "/nologo", "/c", "main.cpp", "/Fobuild\\main.obj"])
d.on_attach(102, "cl.exe")
d.set_argv(102, ["cl.exe", "/nologo", "/c", "util.cpp", "/Fobuild\\util.obj"])
d.handle_event({"t": "proc_create", "pid": 100, "child_pid": 103, "argv": ["link.exe", "/OUT:bin\\app.exe", "main.obj"]})
d.handle_event({"t": "file_read", "pid": 100, "path": "CMakeLists.txt"})

time.sleep(0.2)
print(d.render())

d.on_detach(101)
d.on_detach(102)
print(d.render())
print(d.summary())
