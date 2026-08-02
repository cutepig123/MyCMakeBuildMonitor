import os
import shlex

SRC_EXTS = (".c", ".cc", ".cpp", ".cxx", ".c++", ".m", ".mm", ".S", ".s", ".cu", ".rs", ".go")
OBJ_EXTS = (".obj", ".o")
LINK_INPUT_EXTS = (".obj", ".o", ".lib", ".a", ".exp", ".res", ".rc", ".so", ".dll")

_LINKERS = ("link", "lld-link", "ld", "ld.lld", "lld")
_COMPILERS = ("cl", "clang-cl", "gcc", "g++", "cc", "c++", "clang", "clang++", "zig")
_BUILDERS = ("ninja", "make", "mingw32-make", "nmake", "b2", "bjam")
_CMAKES = ("cmake", "cmake3", "ctest", "cpack", "ccmake")

_KNOWN_TOOLS = _COMPILERS + _LINKERS + _CMAKES + _BUILDERS


def _qstrip(s):
    return s.strip('"') if s else s


def _tokens(argv):
    if not argv:
        return []
    joined = " ".join(argv)
    try:
        return shlex.split(joined, posix=False)
    except ValueError:
        return joined.split()


def _expand_rsp(tokens, limit=1 << 20):
    # MSBuild wraps the compiler in Tracker.exe and puts the real arguments in a
    # response file ("@...rsp"). Expand only ".rsp" files (Tracker's own "@....tmp"
    # config is binary/UTF-16 and not a compiler argument list).
    out = []
    for t in tokens:
        if t.startswith("@") and len(t) > 1:
            path = _qstrip(t[1:])
            if path.lower().endswith(".rsp"):
                try:
                    with open(path, "rb") as f:
                        raw = f.read(limit)
                    if raw.startswith(b"\xff\xfe"):
                        content = raw[2:].decode("utf-16-le", errors="replace")
                    elif raw.startswith(b"\xfe\xff"):
                        content = raw[2:].decode("utf-16-be", errors="replace")
                    else:
                        content = raw.decode("utf-8", errors="replace")
                    out.extend(shlex.split(content, posix=False))
                    continue
                except OSError:
                    pass
        out.append(t)
    return out


def _tool_stem(tok):
    t = _qstrip(tok).replace("/", "\\")
    base = os.path.basename(t).lower()
    if base in _KNOWN_TOOLS:
        return base
    stem = base.split(".")[0]
    return stem if stem in _KNOWN_TOOLS else None


def find_tool(tokens):
    # Real build systems often wrap the compiler (Tracker.exe, cmd.exe, ccache ...),
    # so scan the whole command line for a known tool rather than only argv[0].
    for t in tokens:
        s = _tool_stem(t)
        if s:
            return s
    return None


def _is_src(tok):
    t = _qstrip(tok)
    return not t.startswith("-") and t.lower().endswith(SRC_EXTS)


def _is_link_input(tok):
    t = _qstrip(tok)
    return not t.startswith("-") and t.lower().endswith(LINK_INPUT_EXTS)


def _flag_value(tokens, *flags):
    for i, t in enumerate(tokens):
        v = _qstrip(t)
        for f in flags:
            if v.startswith(f + "="):
                return v[len(f) + 1:]
            if v == f and i + 1 < len(tokens):
                return _qstrip(tokens[i + 1])
    return None


def _attached_value(tokens, *prefixes):
    for t in tokens:
        v = _qstrip(t)
        for p in prefixes:
            if v.startswith(p):
                val = v[len(p):]
                if val:
                    return val
    return None


def _has_flag(tokens, *flags):
    return any(_qstrip(t).startswith(f) for t in tokens for f in flags)


def _base_no_ext(path):
    return os.path.splitext(os.path.basename(path))[0]


def _stem(name):
    return (name or "").lower().split(".")[0]


def _exec_name(proc_name, tokens):
    base = os.path.basename(tokens[0]) if tokens and tokens[0] else None
    return base or proc_name or ""


def parse_argv(proc_name, argv):
    info = {"action": "", "input": "", "output": "", "detail": "", "tool": ""}
    if not argv:
        return info
    tokens = _tokens(argv)
    if not tokens:
        return info
    tokens = _expand_rsp(tokens)
    tool = find_tool(tokens) or _stem(_exec_name(proc_name, tokens))
    info["detail"] = " ".join(tokens)
    info["tool"] = tool

    if tool in _CMAKES:
        if _has_flag(tokens, "--build"):
            info["action"] = "build"
            tgt = _flag_value(tokens, "--target")
            info["input"] = tgt or "cmake build"
        else:
            info["action"] = "configure"
            info["input"] = "cmake configure"
        return info

    if tool in _BUILDERS:
        info["action"] = "build"
        for t in tokens:
            v = _qstrip(t)
            if not v.startswith("-") and not _tool_stem(t):
                info["input"] = os.path.basename(v)
                break
        return info

    if tool in ("cl", "clang-cl"):
        srcs = [t for t in tokens if _is_src(t)]
        objs = [t for t in tokens if _is_link_input(t)]
        linking = _has_flag(tokens, "/link")
        fo = _attached_value(tokens, "/Fo", "-Fo")
        fe = _attached_value(tokens, "/Fe", "-Fe")
        if fo and fo.startswith(":"):
            fo = fo[1:]
        if fe and fe.startswith(":"):
            fe = fe[1:]
        fo = _qstrip(fo)
        fe = _qstrip(fe)
        fo_is_dir = bool(fo) and fo.endswith(("\\", "/"))
        if srcs:
            info["action"] = "编译+链接" if linking else "编译"
            info["input"] = os.path.basename(_qstrip(srcs[0]))
            if fe:
                info["output"] = os.path.basename(fe)
            elif fo and not fo_is_dir:
                info["output"] = os.path.basename(fo)
            else:
                # /Fo may just name an output directory ("dir\\"): the obj takes
                # the source's basename.
                info["output"] = _base_no_ext(srcs[0]) + ".obj"
        elif objs:
            info["action"] = "链接"
            info["input"] = os.path.basename(_qstrip(objs[0]))
            if fe:
                info["output"] = os.path.basename(fe)
            elif fo and not fo_is_dir:
                info["output"] = os.path.basename(fo)
        return info

    if tool in _LINKERS:
        info["action"] = "链接"
        out = _attached_value(tokens, "/OUT:", "-o") or _flag_value(tokens, "-o")
        if out:
            info["output"] = os.path.basename(_qstrip(out))
        inputs = [t for t in tokens if _is_link_input(t)]
        if inputs:
            info["input"] = os.path.basename(_qstrip(inputs[0]))
        if not out and inputs:
            info["output"] = _base_no_ext(inputs[0]) + (".exe" if os.name == "nt" else "")
        return info

    if tool in _COMPILERS:
        srcs = [t for t in tokens if _is_src(t)]
        o = _flag_value(tokens, "-o")
        c_only = _has_flag(tokens, "-c", "-S")
        if srcs:
            info["action"] = "编译" if c_only else "编译+链接"
            info["input"] = os.path.basename(_qstrip(srcs[0]))
            if o:
                info["output"] = os.path.basename(_qstrip(o))
            elif c_only:
                info["output"] = _base_no_ext(srcs[0]) + (".obj" if os.name == "nt" else ".o")
        elif o:
            info["action"] = "链接"
            info["output"] = os.path.basename(_qstrip(o))
        return info

    info["action"] = tool or "?"
    return info


def target_text(info, max_len=60):
    inp = info.get("input") or ""
    out = info.get("output") or ""
    detail = info.get("detail") or ""
    tool = info.get("tool") or ""
    if inp and out:
        return f"{inp} -> {out}"
    if out:
        return f"-> {out}"
    if inp:
        return inp
    if tool:
        return tool
    return detail[:max_len]


def is_work_process(proc_name, argv):
    if not argv:
        return False
    tokens = _tokens(argv)
    if not tokens:
        return False
    tool = find_tool(tokens)
    if not tool:
        return False
    # "cmake -E ..." are helper scripts (copy, echo), not the build itself.
    if tool in _CMAKES and _has_flag(tokens, "-E"):
        return False
    return tool in _COMPILERS or tool in _LINKERS or tool in _CMAKES
