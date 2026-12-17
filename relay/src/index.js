// Soundboard relay: lets a phone control the PC app with no port forwarding or IPs.
// The PC app and the phone both open outbound WebSockets to a per-device Room
// Durable Object, which forwards button presses to the PC and clip state to phones.
//
//   PC     -> /ws/pc?d=<device>&s=<pc secret>   (first connection claims the device id)
//   phone  -> /ws/phone?d=<device>&k=<phone key>  (key hash is registered by the PC)
//   PC     -> POST /api/pair-create {d, s, k}   -> {code}   (6-digit, 10 min, single use)
//   phone  -> POST /api/pair {code}             -> {d, k}
import { DurableObject } from "cloudflare:workers";
import { PAGE } from "./page.js";
import { FAVICON_SVG, FAVICON_ICO_B64, TOUCH_ICON_B64 } from "./icons.js";

const ID_RE = /^[A-Za-z0-9_-]{16,64}$/;
const MAX_MSG = 64 * 1024;
const CODE_TTL_MS = 10 * 60 * 1000;
// Wrong pairing codes allowed per window: per address (an IPv6 /64 counts as one address,
// since anyone with one has billions of them) and in total. The total is what stops a guesser
// spread over many addresses: 50 guesses out of a million codes is a 1 in 20,000 chance.
const IP_MAX_FAILS = 10;
const GLOBAL_MAX_FAILS = 50;

async function sha256(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });

export class Room extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    // Answer keepalive pings without waking the object.
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair('{"t":"ping"}', '{"t":"pong"}'));
  }

  async checkPc(secret) {
    const stored = await this.ctx.storage.get("pcHash");
    return !!stored && safeEqual(stored, await sha256(secret));
  }

  async fetch(request) {
    if (request.headers.get("Upgrade") !== "websocket") return new Response("expected websocket", { status: 426 });
    const url = new URL(request.url);
    const role = url.pathname === "/ws/pc" ? "pc" : "phone";

    if (role === "pc") {
      const s = url.searchParams.get("s") || "";
      if (!ID_RE.test(s)) return new Response("bad secret", { status: 400 });
      const h = await sha256(s);
      const stored = await this.ctx.storage.get("pcHash");
      if (!stored) await this.ctx.storage.put("pcHash", h); // first PC claims this device id
      else if (!safeEqual(stored, h)) return new Response("forbidden", { status: 403 });
      for (const old of this.ctx.getWebSockets("pc")) old.close(4000, "replaced");
    } else {
      const k = url.searchParams.get("k") || "";
      const stored = await this.ctx.storage.get("phoneHash");
      if (!stored || !safeEqual(stored, await sha256(k))) return new Response("forbidden", { status: 403 });
    }

    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server, [role]);
    if (role === "pc") {
      this.broadcast({ t: "pc", online: true });
    } else {
      const state = await this.ctx.storage.get("state");
      server.send(JSON.stringify({ t: "pc", online: this.ctx.getWebSockets("pc").length > 0 }));
      if (state) server.send(state);
    }
    return new Response(null, { status: 101, webSocket: client });
  }

  broadcast(obj) {
    const msg = typeof obj === "string" ? obj : JSON.stringify(obj);
    for (const ws of this.ctx.getWebSockets("phone")) {
      try { ws.send(msg); } catch {}
    }
  }

  async webSocketMessage(ws, raw) {
    if (typeof raw !== "string" || raw.length > MAX_MSG) return;
    let m;
    try { m = JSON.parse(raw); } catch { return; }
    const role = this.ctx.getTags(ws)[0];

    if (role === "pc") {
      if (m.t === "hello" && typeof m.kh === "string" && /^[0-9a-f]{64}$/.test(m.kh)) {
        const old = await this.ctx.storage.get("phoneHash");
        if (old !== m.kh) {
          await this.ctx.storage.put("phoneHash", m.kh);
          for (const p of this.ctx.getWebSockets("phone")) p.close(4001, "unpaired"); // key rotated
        }
      } else if (m.t === "state") {
        await this.ctx.storage.put("state", raw);
        this.broadcast(raw);
      }
      return;
    }

    if (m.t === "play" || m.t === "stop") {
      const pcs = this.ctx.getWebSockets("pc");
      if (!pcs.length) return ws.send(JSON.stringify({ t: "pc", online: false }));
      const out = JSON.stringify(m.t === "play" ? { t: "play", id: String(m.id).slice(0, 64) } : { t: "stop" });
      for (const pc of pcs) {
        try { pc.send(out); } catch {}
      }
    }
  }

  async webSocketClose(ws) {
    if (this.ctx.getTags(ws)[0] === "pc" && this.ctx.getWebSockets("pc").filter((s) => s !== ws).length === 0) {
      this.broadcast({ t: "pc", online: false });
    }
  }
}

// Single global object that maps short pairing codes to device credentials.
export class Pairing extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.fails = new Map(); // address -> [timestamps]; the global count is in storage
  }

  // An IPv6 address counts by its /64, the block one household or server is given.
  static addressKey(ip) {
    if (!ip.includes(":")) return ip;
    const [head, tail = ""] = ip.toLowerCase().split("::");
    const left = head ? head.split(":") : [];
    const right = tail ? tail.split(":") : [];
    const full = [...left, ...Array(Math.max(0, 8 - left.length - right.length)).fill("0"), ...right];
    return full.slice(0, 4).map((part) => part.replace(/^0+(?=.)/, "")).join(":") + "::/64";
  }

  async create(d, k) {
    const now = Date.now();
    // drop expired codes
    const all = await this.ctx.storage.list({ prefix: "code:" });
    for (const [key, v] of all) if (v.exp < now) await this.ctx.storage.delete(key);
    let code;
    do {
      code = String(crypto.getRandomValues(new Uint32Array(1))[0] % 1000000).padStart(6, "0");
    } while (all.has("code:" + code));
    await this.ctx.storage.put("code:" + code, { d, k, exp: now + CODE_TTL_MS });
    return { code, expiresIn: CODE_TTL_MS / 1000 };
  }

  async redeem(code, ip) {
    const now = Date.now();
    const address = Pairing.addressKey(ip);
    const recent = (this.fails.get(address) || []).filter((t) => now - t < CODE_TTL_MS);
    const everyone = ((await this.ctx.storage.get("fails")) || []).filter((t) => now - t < CODE_TTL_MS);
    if (recent.length >= IP_MAX_FAILS || everyone.length >= GLOBAL_MAX_FAILS) {
      return { error: "Too many wrong codes. Try again in a few minutes." };
    }
    const key = "code:" + code;
    const v = /^\d{6}$/.test(code) ? await this.ctx.storage.get(key) : null;
    if (!v || v.exp < now) {
      recent.push(now);
      this.fails.set(address, recent);
      everyone.push(now);
      await this.ctx.storage.put("fails", everyone);
      return { error: "That code didn't match. Check the code on your PC." };
    }
    await this.ctx.storage.delete(key);
    return { d: v.d, k: v.k };
  }
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && (path === "/favicon.svg" || path === "/favicon.ico" || path === "/apple-touch-icon.png")) {
      const bin = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
      const [body, type] = path === "/favicon.svg" ? [FAVICON_SVG, "image/svg+xml"]
        : path === "/favicon.ico" ? [bin(FAVICON_ICO_B64), "image/x-icon"] : [bin(TOUCH_ICON_B64), "image/png"];
      return new Response(body, { headers: { "content-type": type, "cache-control": "public, max-age=86400" } });
    }

    if (path === "/" && request.method === "GET") {
      return new Response(PAGE, {
        headers: {
          "content-type": "text/html; charset=utf-8",
          "cache-control": "no-cache",
          "referrer-policy": "no-referrer",
          "x-content-type-options": "nosniff",
        },
      });
    }

    if (path === "/ws/pc" || path === "/ws/phone") {
      const d = url.searchParams.get("d") || "";
      if (!ID_RE.test(d)) return new Response("bad device", { status: 400 });
      return ctx.exports.Room.get(ctx.exports.Room.idFromName(d)).fetch(request);
    }

    if (path === "/api/pair-create" && request.method === "POST") {
      let b;
      try { b = await request.json(); } catch { return json({ error: "bad json" }, 400); }
      if (![b.d, b.s, b.k].every((x) => typeof x === "string" && ID_RE.test(x))) return json({ error: "bad request" }, 400);
      const room = ctx.exports.Room.get(ctx.exports.Room.idFromName(b.d));
      if (!(await room.checkPc(b.s))) return json({ error: "forbidden" }, 403);
      const pairing = ctx.exports.Pairing.get(ctx.exports.Pairing.idFromName("global"));
      return json(await pairing.create(b.d, b.k));
    }

    if (path === "/api/pair" && request.method === "POST") {
      let b;
      try { b = await request.json(); } catch { return json({ error: "bad json" }, 400); }
      const ip = request.headers.get("CF-Connecting-IP") || "?";
      const pairing = ctx.exports.Pairing.get(ctx.exports.Pairing.idFromName("global"));
      const r = await pairing.redeem(String(b.code || "").replace(/\D/g, ""), ip);
      return json(r, r.error ? 400 : 200);
    }

    return new Response("not found", { status: 404 });
  },
};
