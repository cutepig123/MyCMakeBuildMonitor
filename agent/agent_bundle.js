'use strict';

var ctx = {
  cfg: {
    name: '',
    preview_len: 512,
    max_report: 4096,
    read_enabled: true,
    proc_enabled: true,
    print_enabled: true,
    print_mode: 'write',
    exclude: []
  },
  emit: function (msg, payload) {
    try {
      msg.pid = Process.id;
      msg.proc = ctx.cfg.name || String(Process.id);
      if (payload !== undefined) {
        send(msg, payload);
      } else {
        send(msg);
      }
    } catch (e) {
    }
  },
  set_config: function (cfg) {
    for (var k in cfg) {
      if (Object.prototype.hasOwnProperty.call(ctx.cfg, k)) {
        ctx.cfg[k] = cfg[k];
      }
    }
  },
  in_excludes: function (path) {
    if (!path) return false;
    for (var i = 0; i < ctx.cfg.exclude.length; i++) {
      if (path.indexOf(ctx.cfg.exclude[i]) !== -1) return true;
    }
    return false;
  },
  get_first_export: function (names) {
    for (var i = 0; i < names.length; i++) {
      var p = Module.findGlobalExportByName(names[i]);
      if (p) return p;
    }
    return null;
  },
  get_export_in: function (mods, name) {
    for (var i = 0; i < mods.length; i++) {
      var m = null;
      try {
        m = Module.load(mods[i]);
      } catch (e) {
        continue;
      }
      if (!m) continue;
      try {
        var p = m.findExportByName(name);
        if (p) return p;
      } catch (e) {
      }
    }
    return null;
  },
  find_hidden_symbol: function (needle) {
    var mods = Process.enumerateModules();
    for (var i = 0; i < mods.length; i++) {
      if (mods[i].name.indexOf('libc') === -1) continue;
      try {
        var syms = mods[i].enumerateSymbols();
        for (var j = 0; j < syms.length; j++) {
          if (syms[j].name === needle) return syms[j].address;
        }
      } catch (e) {
      }
    }
    return null;
  }
};

'use strict';

(function (ctx) {
  ctx.is_binary = function (u8) {
    var n = Math.min(u8.length, 1024);
    var bad = 0;
    for (var i = 0; i < n; i++) {
      var b = u8[i];
      if (b === 0 || b < 9 || (b > 126 && b < 160)) bad++;
    }
    return n > 0 && bad / n > 0.15;
  };

  ctx.read_bytes = function (ptr, len) {
    var cap = Math.min(len, ctx.cfg.max_report);
    if (cap <= 0) return null;
    return ptr.readByteArray(cap);
  };

  ctx.build_preview = function (u8, maxLen) {
    var len = Math.min(u8.length, maxLen || ctx.cfg.preview_len);
    var mem = Memory.alloc(len);
    mem.writeByteArray(u8.subarray ? u8.subarray(0, len) : u8);
    var s;
    try {
      s = mem.readUtf8String(0, len) || '';
    } catch (e) {
      s = '';
    }
    var out = '';
    for (var i = 0; i < s.length; i++) {
      var c = s.charCodeAt(i);
      if (c === 9 || c === 10 || c === 13 || (c >= 32 && c !== 127)) {
        out += s[i];
      } else {
        out += '\\x' + c.toString(16).padStart(2, '0');
      }
    }
    return out;
  };
})(ctx);

'use strict';

(function (ctx) {
  ctx.hook_read = function () {
    if (Process.platform === 'windows') hook_win();
    else hook_lin();
  };

  function preview_small(u8) {
    if (u8 && u8.length <= 256) return ctx.build_preview(u8, 256);
    return '';
  }

  function emit_read(path, offset, len, bytes) {
    if (!path || ctx.in_excludes(path)) return;
    var u8 = bytes ? new Uint8Array(bytes) : null;
    ctx.emit({
      t: 'file_read',
      path: path,
      offset: offset,
      len: len,
      preview: preview_small(u8)
    }, bytes);
  }

  function hook_lin() {
    var openPtr = ctx.get_first_export(['open', 'open64']);
    var openatPtr = ctx.get_first_export(['openat', 'openat64']);
    var readPtr = ctx.find_hidden_symbol('__read_nocancel') || ctx.get_first_export(['read']);
    var preadPtr = ctx.get_first_export(['pread64', 'pread']);
    var closePtr = ctx.get_first_export(['close']);

    var fdMap = {};

    function map_open(path, flags, fd) {
      if (fd >= 0 && path && (flags & 3) !== 1) {
        fdMap[fd] = { path: path, offset: 0 };
      }
    }

    if (openPtr) {
      Interceptor.attach(openPtr, {
        onEnter: function (args) {
          this.path = args[0].readCString();
          this.flags = args[1].toInt32();
        },
        onLeave: function (retval) {
          map_open(this.path, this.flags, retval.toInt32());
        }
      });
    }

    if (openatPtr) {
      Interceptor.attach(openatPtr, {
        onEnter: function (args) {
          this.path = args[1].readCString();
          this.flags = args[2].toInt32();
        },
        onLeave: function (retval) {
          map_open(this.path, this.flags, retval.toInt32());
        }
      });
    }

    function hook_fd_read(ptr) {
      if (!ptr) return;
      Interceptor.attach(ptr, {
        onEnter: function (args) {
          this.fd = args[0].toInt32();
          this.buf = args[1];
          this.off = args[3] ? args[3].toInt64() : null;
        },
        onLeave: function (retval) {
          var n = retval.toInt32();
          if (n <= 0) return;
          var rec = fdMap[this.fd];
          if (!rec) return;
          var offset = this.off !== null ? this.off : rec.offset;
          if (this.off === null) rec.offset += n;
          var bytes = ctx.read_bytes(this.buf, n);
          emit_read(rec.path, offset, n, bytes);
        }
      });
    }

    hook_fd_read(readPtr);
    hook_fd_read(preadPtr);

    if (closePtr) {
      Interceptor.attach(closePtr, {
        onEnter: function (args) {
          delete fdMap[args[0].toInt32()];
        }
      });
    }
  }

  function hook_win() {
    var k = ['kernel32.dll', 'kernelbase.dll', 'api-ms-win-core-file-l1-2-0.dll'];
    var cwPtr = ctx.get_export_in(k, 'CreateFileW');
    var caPtr = ctx.get_export_in(k, 'CreateFileA');
    var rfPtr = ctx.get_export_in(k, 'ReadFile');
    var chPtr = ctx.get_export_in(['kernel32.dll'], 'CloseHandle');
    var gftPtr = ctx.get_export_in(['kernel32.dll'], 'GetFileType');

    var handleMap = {};

    function map_handle(handle, path, access) {
      var readFlag = (access & 0x80000000) !== 0 || (access & 0x1) !== 0;
      var writeFlag = (access & 0x40000000) !== 0;
      if (!readFlag || (writeFlag && !readFlag)) return;
      handleMap[handle.toString()] = { path: path, offset: 0 };
    }

    function hook_create(ptr, wide) {
      if (!ptr) return;
      Interceptor.attach(ptr, {
        onEnter: function (args) {
          this.path = wide ? args[0].readUtf16String() : args[0].readCString();
          this.access = args[1].toInt32();
        },
        onLeave: function (retval) {
          var h = retval.toInt32();
          if (h !== -1 && this.path) map_handle(retval, this.path, this.access);
        }
      });
    }

    hook_create(cwPtr, true);
    hook_create(caPtr, false);

    if (rfPtr) {
      Interceptor.attach(rfPtr, {
        onEnter: function (args) {
          this.handle = args[0];
          this.buf = args[1];
          this.nToRead = args[2].toInt32();
          this.bytesPtr = args[3];
          this.overlapped = args[4];
        },
        onLeave: function (retval) {
          if (retval.toInt32() === 0 || !this.overlapped.isNull()) return;
          var rec = handleMap[this.handle.toString()];
          if (!rec) return;
          if (gftPtr) {
            var ft = new NativeFunction(gftPtr, 'uint32', ['pointer'])(this.handle);
            if (ft !== 1) return;
          }
          var n = this.bytesPtr.isNull() ? this.nToRead : this.bytesPtr.readU32();
          if (n <= 0) return;
          var offset = rec.offset;
          rec.offset += n;
          var bytes = ctx.read_bytes(this.buf, n);
          emit_read(rec.path, offset, n, bytes);
        }
      });
    }

    if (chPtr) {
      Interceptor.attach(chPtr, {
        onEnter: function (args) {
          delete handleMap[args[0].toString()];
        }
      });
    }
  }
})(ctx);

'use strict';

(function (ctx) {
  ctx.hook_proc = function () {
    if (Process.platform === 'windows') hook_win();
    else hook_lin();
  };

  function read_argv(p) {
    var out = [];
    var i = 0;
    while (i < 128) {
      var sp = p.add(i * Process.pointerSize).readPointer();
      if (sp.isNull()) break;
      try {
        var s = sp.readCString();
        if (s === null) break;
        out.push(s);
      } catch (e) {
        break;
      }
      i++;
    }
    return out;
  }

  function emit_proc(event, childPid, argv) {
    ctx.emit({
      t: 'proc_create',
      event: event,
      child_pid: childPid,
      argv: argv || []
    });
  }

  function hook_lin() {
    var forkPtr = ctx.get_first_export(['fork']);
    var vforkPtr = ctx.get_first_export(['vfork']);
    var execlPtr = ctx.get_first_export(['execl']);
    var execvPtr = ctx.get_first_export(['execv']);
    var execvePtr = ctx.get_first_export(['execve']);
    var execvpPtr = ctx.get_first_export(['execvp']);
    var execvpePtr = ctx.get_first_export(['execvpe']);
    var pspawnPtr = ctx.get_first_export(['posix_spawn']);
    var pspawnpPtr = ctx.get_first_export(['posix_spawnp']);

    function hook_fork(ptr, name) {
      if (!ptr) return;
      Interceptor.attach(ptr, {
        onLeave: function (retval) {
          var r = retval.toInt32();
          if (r > 0) emit_proc(name, r, null);
        }
      });
    }

    hook_fork(forkPtr, 'fork');
    hook_fork(vforkPtr, 'vfork');

    function hook_exec(ptr, argvIndex) {
      if (!ptr) return;
      Interceptor.attach(ptr, {
        onEnter: function (args) {
          var argv = null;
          try {
            argv = read_argv(args[argvIndex]);
          } catch (e) {
          }
          emit_proc('exec', Process.id, argv);
        }
      });
    }

    hook_exec(execlPtr, 1);
    hook_exec(execvPtr, 1);
    hook_exec(execvePtr, 1);
    hook_exec(execvpPtr, 1);
    hook_exec(execvpePtr, 1);

    function hook_spawn(ptr) {
      if (!ptr) return;
      Interceptor.attach(ptr, {
        onEnter: function (args) {
          this.path = args[1].readCString();
          this.argp = args[2];
        },
        onLeave: function (retval) {
          if (retval.toInt32() !== 0) return;
          var pid = args[0].readU32();
          var argv = [this.path];
          try {
            argv = argv.concat(read_argv(this.argp));
          } catch (e) {
          }
          emit_proc('spawn', pid, argv);
        }
      });
    }

    hook_spawn(pspawnPtr);
    hook_spawn(pspawnpPtr);
  }

  function hook_win() {
    var mods = ['kernel32.dll', 'kernelbase.dll', 'api-ms-win-core-processthreads-l1-1-0.dll'];
    var cpwPtr = ctx.get_export_in(mods, 'CreateProcessW');
    var cpaPtr = ctx.get_export_in(mods, 'CreateProcessA');

    function hook_cp(ptr, wide) {
      if (!ptr) return;
      Interceptor.attach(ptr, {
        onEnter: function (args) {
          this.app = args[0];
          this.cmdline = args[1];
          this.pinfo = args[9];
        },
        onLeave: function (retval) {
          if (retval.toInt32() === 0 || this.pinfo.isNull()) return;
          var pid = this.pinfo.add(Process.pointerSize * 2).readU32();
          if (pid === 0) return;
          var argv = [];
          try {
            var cmd = this.cmdline.isNull() ? this.app : this.cmdline;
            argv = [wide ? (cmd.readUtf16String() || '') : (cmd.readCString() || '')];
          } catch (e) {
          }
          emit_proc('create', pid, argv);
        }
      });
    }

    hook_cp(cpwPtr, true);
    hook_cp(cpaPtr, false);
  }
})(ctx);

'use strict';

(function (ctx) {
  ctx.hook_print = function () {
    if (ctx.cfg.print_mode === 'printf') {
      if (Process.platform === 'windows') hook_win_printf();
      else hook_lin_printf();
    } else {
      if (Process.platform === 'windows') hook_win_write();
      else hook_lin_write();
    }
  };

  function emit_print(stream, line, payload) {
    ctx.emit({ t: 'print', stream: stream, line: line }, payload);
  }

  function hook_lin_write() {
    var noc = ctx.find_hidden_symbol('__write_nocancel');
    var wrt = Module.findGlobalExportByName('write');
    var targets = [];
    if (noc) targets.push(noc);
    if (wrt && (!noc || !wrt.equals(noc))) targets.push(wrt);

    targets.forEach(function (ptr) {
      Interceptor.attach(ptr, {
        onEnter: function (args) {
          var fd = args[0].toInt32();
          if (fd !== 1 && fd !== 2) return;
          var n = args[2].toInt32();
          if (n <= 0) return;
          var bytes = ctx.read_bytes(args[1], n);
          if (!bytes) return;
          emit_print(fd === 1 ? 'stdout' : 'stderr', null, bytes);
        }
      });
    });
  }

  function hook_win_write() {
    var k = ['kernel32.dll', 'kernelbase.dll'];
    var wfPtr = ctx.get_export_in(k, 'WriteFile');
    var wcwPtr = ctx.get_export_in(['kernel32.dll'], 'WriteConsoleW');
    var wcaPtr = ctx.get_export_in(['kernel32.dll'], 'WriteConsoleA');
    var gshPtr = ctx.get_export_in(['kernel32.dll'], 'GetStdHandle');
    if (!gshPtr) return;

    var gsh = new NativeFunction(gshPtr, 'pointer', ['int32']);
    var outH = gsh(-11).toString();
    var errH = gsh(-12).toString();

    function stream_of(handle) {
      var s = handle.toString();
      if (s === outH) return 'stdout';
      if (s === errH) return 'stderr';
      return null;
    }

    if (wfPtr) {
      Interceptor.attach(wfPtr, {
        onEnter: function (args) {
          this.stream = stream_of(args[0]);
          if (!this.stream) return;
          this.buf = args[1];
          this.n = args[2].toInt32();
          this.written = args[3];
        },
        onLeave: function (retval) {
          if (!this.stream || retval.toInt32() === 0) return;
          var n = this.written.isNull() ? this.n : this.written.readU32();
          if (n <= 0) return;
          var bytes = ctx.read_bytes(this.buf, n);
          if (bytes) emit_print(this.stream, null, bytes);
        }
      });
    }

    function hook_console(ptr, multibyte) {
      if (!ptr) return;
      Interceptor.attach(ptr, {
        onEnter: function (args) {
          this.stream = stream_of(args[0]);
          if (!this.stream) return;
          this.buf = args[1];
          this.nchars = args[2].toInt32();
        },
        onLeave: function (retval) {
          if (!this.stream || retval.toInt32() === 0) return;
          var bytes = this.nchars > 0 ? this.buf.readByteArray(this.nchars * (multibyte ? 1 : 2)) : null;
          if (bytes) emit_print(this.stream, null, bytes);
        }
      });
    }

    hook_console(wcwPtr, false);
    hook_console(wcaPtr, true);
  }

  function hook_lin_printf() {
    var putPtr = ctx.get_first_export(['puts']);
    var fputPtr = ctx.get_first_export(['fputs']);
    var prfPtr = ctx.get_first_export(['printf']);
    var fprfPtr = ctx.get_first_export(['fprintf']);
    var filenoPtr = ctx.get_first_export(['fileno']);

    function stream_of(fp) {
      if (!filenoPtr || fp.isNull()) return '?';
      try {
        var fn = new NativeFunction(filenoPtr, 'int32', ['pointer']);
        var fd = fn(fp);
        return fd === 1 ? 'stdout' : fd === 2 ? 'stderr' : 'file';
      } catch (e) {
        return '?';
      }
    }

    if (putPtr) {
      Interceptor.attach(putPtr, {
        onEnter: function (args) {
          try {
            emit_print('stdout', args[0].readCString() || '');
          } catch (e) {
          }
        }
      });
    }

    if (fputPtr) {
      Interceptor.attach(fputPtr, {
        onEnter: function (args) {
          try {
            emit_print(stream_of(args[1]), args[0].readCString() || '');
          } catch (e) {
          }
        }
      });
    }

    if (prfPtr) {
      Interceptor.attach(prfPtr, {
        onEnter: function (args) {
          try {
            emit_print('stdout', '[fmt] ' + (args[0].readCString() || ''));
          } catch (e) {
          }
        }
      });
    }

    if (fprfPtr) {
      Interceptor.attach(fprfPtr, {
        onEnter: function (args) {
          try {
            emit_print(stream_of(args[0]), '[fmt] ' + (args[1].readCString() || ''));
          } catch (e) {
          }
        }
      });
    }
  }

  function hook_win_printf() {
    var mods = ['msvcrt.dll', 'ucrtbase.dll', 'api-ms-win-crt-stdio-l1-1-0.dll'];
    var putPtr = ctx.get_export_in(mods, 'puts');
    var prfPtr = ctx.get_export_in(mods, 'printf');
    var fprfPtr = ctx.get_export_in(mods, 'fprintf');

    if (putPtr) {
      Interceptor.attach(putPtr, {
        onEnter: function (args) {
          try {
            emit_print('stdout', args[0].readCString() || '');
          } catch (e) {
          }
        }
      });
    }

    if (prfPtr) {
      Interceptor.attach(prfPtr, {
        onEnter: function (args) {
          try {
            emit_print('stdout', '[fmt] ' + (args[0].readCString() || ''));
          } catch (e) {
          }
        }
      });
    }

    if (fprfPtr) {
      Interceptor.attach(fprfPtr, {
        onEnter: function (args) {
          try {
            emit_print('?', '[fmt] ' + (args[1].readCString() || ''));
          } catch (e) {
          }
        }
      });
    }
  }
})(ctx);

'use strict';

(function (ctx) {
  try {
    if (ctx.cfg.read_enabled) ctx.hook_read();
    if (ctx.cfg.proc_enabled) ctx.hook_proc();
    if (ctx.cfg.print_enabled) ctx.hook_print();
  } catch (e) {
    try {
      send({ t: 'agent_error', message: String(e && e.stack ? e.stack : e) });
    } catch (e2) {
    }
  }

  recv(function (msg) {
    if (msg && msg.type === 'config') {
      ctx.set_config(msg.config);
    }
  });
})(ctx);
