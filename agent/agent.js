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
