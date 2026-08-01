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
