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
