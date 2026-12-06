# -*- coding: utf-8 -*-
"""
OCS 5.4.2 免桌面端补丁（仅针对脚本层的 click / fill 代理）

原理：
  OCS 5.4.2 里 RemotePlaywright.getRemotePage() 会去请求
  http://localhost:15319/get-actions-key（OCS 桌面端的本地服务），
  拿不到就返回 undefined，调用方随即弹「需要下载 OCS 桌面端」。

  实际上桌面端在这条链路里只承担"把 click/fill 之类的动作转发出去执行"，
  并不做网络拦截（MOOC 测验路径里只用到了 click 和 fill）。
  所以这里给 getRemotePage 的调用点加一个降级：拿不到桌面端时，
  返回一个纯页面内的 DOM 实现，用真实 DOM 事件模拟点击。

  桌面端存在时行为完全不变 —— 只有返回 undefined 的那条路才走降级。

用法：
  runtime\\python.exe tools\\patch_mooc_nodep.py            # 打补丁
  runtime\\python.exe tools\\patch_mooc_nodep.py --revert   # 从备份还原
"""

import argparse
import io
import os
import re
import shutil
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(BASE, 'OCS网课助手_全域名通用版_v5.4.2.user.js')
BACKUP_DIR = os.path.join(BASE, 'backups')
BACKUP = os.path.join(BACKUP_DIR, 'OCS网课助手_v5.4.2_原始.user.js')

ANCHOR_CALL = (
    "            getRemotePlaywrightCurrentPage: () => {\n"
    "              return RemotePlaywright.getRemotePage(this.cfg.show_debug_cursor, console.debug);\n"
    "            }"
)

ANCHOR_CLASS = "    static createRemotePage(authToken, configs) {"

MARK = 'OCS-DOMFALLBACK'

NEW_CALL = """            getRemotePlaywrightCurrentPage: async () => {
              const rp = await RemotePlaywright.getRemotePage(this.cfg.show_debug_cursor, console.debug);
              if (rp) {
                return rp;
              }
              if (!RemotePlaywright.__domNotice) {
                RemotePlaywright.__domNotice = true;
                console.info("[OCS/" + "%s" + "] 未检测到桌面端 (localhost:15319)，已启用页面内 DOM 兼容模式。");
              }
              return RemotePlaywright.getDomFallbackPage(this.cfg.show_debug_cursor);
            }""" % MARK

DOM_PAGE = '''    /* ===== %s 开始：无桌面端时的页面内实现 ===== */
    static getDomFallbackPage(show_debug_cursor) {
      if (this.__domPage) {
        return this.__domPage;
      }
      const log = (...a) => console.debug("[OCS-DOM]", ...a);
      const pick = (t) => !t ? null : (t instanceof Element ? t : (typeof t === "string" ? document.querySelector(t) : null));
      const center = (n) => {
        const r = n.getBoundingClientRect();
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      };
      const fire = (n, type, extra) => {
        const p = center(n);
        const init = Object.assign({
          bubbles: true, cancelable: true, view: window,
          clientX: p.x, clientY: p.y, screenX: p.x, screenY: p.y,
          button: 0, buttons: 0
        }, extra || {});
        if (type.indexOf("mouse") === 0) {
          try {
            n.dispatchEvent(new PointerEvent(type.replace("mouse", "pointer"), Object.assign({
              pointerId: 1, pointerType: "mouse", isPrimary: true
            }, init)));
          } catch (e) {}
        }
        n.dispatchEvent(new MouseEvent(type, init));
      };
      const seq = async (n) => {
        n.scrollIntoView({ block: "center" });
        fire(n, "mousemove");
        fire(n, "mousedown", { buttons: 1 });
        fire(n, "mouseup");
        n.click();
      };

      const hooks = [];
      const installNetHook = () => {
        if (window.__ocsDomNetHooked) return;
        window.__ocsDomNetHooked = true;
        const emit = (url, body) => {
          hooks.slice().forEach((h) => { try { h(url || "", body); } catch (e) {} });
        };
        const of = window.fetch;
        if (of) {
          window.fetch = async function (...args) {
            const res = await of.apply(this, args);
            try {
              const u = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
              res.clone().text().then((txt) => emit(u, txt)).catch(() => {});
            } catch (e) {}
            return res;
          };
        }
        const ox = window.XMLHttpRequest;
        if (ox) {
          const wrap = function () {
            const x = new ox();
            x.addEventListener("load", () => emit(x.responseURL || "", x.responseText || ""));
            return x;
          };
          wrap.prototype = ox.prototype;
          window.XMLHttpRequest = wrap;
        }
      };
      const waitForNet = (urlPart, opts) => new Promise((resolve, reject) => {
        installNetHook();
        const handler = (url, body) => {
          if (!urlPart || url.indexOf(urlPart) >= 0) {
            cleanup();
            resolve({ url, body });
          }
        };
        const cleanup = () => {
          const i = hooks.indexOf(handler);
          if (i >= 0) hooks.splice(i, 1);
          clearTimeout(tid);
        };
        const tid = setTimeout(() => {
          cleanup();
          reject(new Error("waitForResponse 超时: " + urlPart));
        }, (opts && opts.timeout) || 30000);
        hooks.push(handler);
      });

      const page = {
        __dom_fallback: true,
        async click(t) {
          const n = pick(t);
          if (!n) { log("click 未找到目标", t); return false; }
          await seq(n);
          return true;
        },
        async dblclick(t) {
          const n = pick(t);
          if (!n) return false;
          await seq(n);
          await seq(n);
          return true;
        },
        async hover(t) {
          const n = pick(t);
          if (!n) return false;
          n.scrollIntoView({ block: "center" });
          fire(n, "mouseover");
          fire(n, "mousemove");
          return true;
        },
        async focus(t) {
          const n = pick(t);
          if (n && n.focus) n.focus();
          return true;
        },
        async check(t) {
          const n = pick(t);
          if (n && !n.checked) await seq(n);
          return true;
        },
        async tap(t) { return page.click(t); },
        async fill(t, v) {
          const n = pick(t);
          if (!n) { log("fill 未找到目标", t); return false; }
          if (n.focus) n.focus();
          const proto = n.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
          const d = Object.getOwnPropertyDescriptor(proto, "value");
          if (d && d.set) d.set.call(n, v); else n.value = v;
          n.dispatchEvent(new Event("input", { bubbles: true }));
          n.dispatchEvent(new Event("change", { bubbles: true }));
          n.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true }));
          return true;
        },
        async press(t, key) {
          const n = pick(t) || document.body;
          const k = typeof key === "string" ? key : (key && key.key) || "Enter";
          ["keydown", "keypress", "keyup"].forEach((ty) => {
            n.dispatchEvent(new KeyboardEvent(ty, { key: k, bubbles: true, cancelable: true }));
          });
          return true;
        },
        "keyboard.type": async (text) => {
          const n = document.activeElement || document.body;
          for (const ch of String(text == null ? "" : text)) {
            n.dispatchEvent(new KeyboardEvent("keydown", { key: ch, bubbles: true }));
            n.dispatchEvent(new KeyboardEvent("keyup", { key: ch, bubbles: true }));
          }
          return true;
        },
        "keyboard.press": async (key) => page.press(document.activeElement, key),
        async selectOption(t, values) {
          const n = pick(t);
          if (!n) return false;
          const want = Array.isArray(values) ? values[0] : values;
          n.value = want;
          n.dispatchEvent(new Event("change", { bubbles: true }));
          return true;
        },
        async waitForSelector(sel, opts) {
          const timeout = (opts && opts.timeout) || 30000;
          const t0 = Date.now();
          while (Date.now() - t0 < timeout) {
            const n = document.querySelector(sel);
            if (n) return n;
            await $.sleep(200);
          }
          throw new Error("waitForSelector 超时: " + sel);
        },
        async waitForResponse(urlPart, opts) { return waitForNet(urlPart, opts); },
        async waitForRequest(urlPart, opts) { return waitForNet(urlPart, opts); },
        async reload() { location.reload(); },
        async bringToFront() { return true; },
        async screenshot() { return ""; },
        async setInputFiles() { return false; },
        async dragAndDrop() { log("dragAndDrop 未实现"); return false; },
        async "mouse.move"() { return true; },
        async "mouse.wheel"(x, y) { window.scrollBy(x || 0, y || 0); return true; },
        async "mouse.down"() { return true; },
        async "mouse.up"() { return true; },
        async "mouse.click"(x, y) {
          const n = document.elementFromPoint(x, y);
          if (n) await seq(n);
          return true;
        },
        async "mouse.dblclick"(x, y) {
          const n = document.elementFromPoint(x, y);
          if (n) { await seq(n); await seq(n); }
          return true;
        }
      };
      if (show_debug_cursor) {
        log("兼容模式已就绪（show_debug_cursor 打开）");
      }
      this.__domPage = page;
      return page;
    }
    /* ===== %s 结束 ===== */
''' % (MARK, MARK)


def read():
    with io.open(TARGET, 'r', encoding='utf-8') as f:
        return f.read()


def write(text):
    with io.open(TARGET, 'w', encoding='utf-8', newline='') as f:
        f.write(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--revert', action='store_true')
    args = ap.parse_args()

    if not os.path.exists(TARGET):
        print('找不到脚本:', TARGET)
        return 1

    if args.revert:
        if not os.path.exists(BACKUP):
            print('没有备份可还原:', BACKUP)
            return 1
        shutil.copy2(BACKUP, TARGET)
        print('已还原为原始版本:', TARGET)
        return 0

    text = read()
    # 版本号：@version 后面是空白混排（空格+制表符），只能用正则
    text_ver = re.sub(r'(@version\s+)5\.4\.2(?![\w.-])', r'\g<1>5.4.2-dom1', text, count=1)

    if MARK in text:
        if text_ver != text:
            write(text_ver)
            print('补丁已存在，已补齐版本号标记: 5.4.2-dom1')
        else:
            print('已经打过补丁，无需重复操作。')
        return 0

    if text.count(ANCHOR_CALL) != 1 or text.count(ANCHOR_CLASS) != 1:
        print('锚点不唯一或缺失，停止修改（可能脚本版本已变）。')
        print('  call 锚点:', text.count(ANCHOR_CALL), ' class 锚点:', text.count(ANCHOR_CLASS))
        return 2

    os.makedirs(BACKUP_DIR, exist_ok=True)
    if not os.path.exists(BACKUP):
        shutil.copy2(TARGET, BACKUP)
        print('已备份原文件 ->', BACKUP)

    text = text.replace(ANCHOR_CALL, NEW_CALL, 1)
    text = text.replace(ANCHOR_CLASS, DOM_PAGE + ANCHOR_CLASS, 1)
    text = re.sub(r'(@version\s+)5\.4\.2(?![\w.-])', r'\g<1>5.4.2-dom1', text, count=1)

    write(text)
    print('补丁已写入:', TARGET)
    print('包含标记:', MARK, '出现', text.count(MARK), '次')
    return 0


if __name__ == '__main__':
    sys.exit(main())
