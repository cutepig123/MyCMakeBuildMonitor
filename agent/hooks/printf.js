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
