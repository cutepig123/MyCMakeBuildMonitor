from host.cmdparse import parse_argv, target_text

cases = [
    ("cl.exe", ["cl.exe", "/nologo", "/c", "main.cpp", "/Fobuild\\main.obj"]),
    ("cl.exe", ["cl.exe", "main.cpp", "/Febin\\app.exe", "/link"]),
    ("link", ["link.exe", "/OUT:bin\\app.exe", "main.obj", "foo.lib"]),
    ("gcc", ["gcc", "-c", "main.c", "-o", "main.o"]),
    ("clang++", ["clang++", "main.cpp", "-o", "app"]),
    ("cmake", ["cmake", "--build", ".", "--target", "app"]),
    ("cmake", ["cmake", "-S", "src", "-B", "build"]),
    ("ninja", ["ninja", "-j4"]),
    ("clang-cl", ["clang-cl.exe", "/c", "foo.cpp", "/Fo:build\\foo.obj"]),
]

ok = True
for name, argv in cases:
    info = parse_argv(name, argv)
    text = target_text(info)
    print(f"{name:<10} {info['action']:<6} {text}")
    assert info["action"], name

print("CMDPARSE_OK")
