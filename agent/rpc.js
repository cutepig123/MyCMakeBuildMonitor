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
