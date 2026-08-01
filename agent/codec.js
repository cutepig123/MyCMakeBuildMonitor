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
