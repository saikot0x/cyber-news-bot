// Cloudflare Worker: Discord "/news" command
// latest.json (GitHub repo theke) pore Discord e shundor kore dekhay.
// Variables (Cloudflare Settings -> Variables and Secrets):
//   DISCORD_PUBLIC_KEY = Discord Application er Public Key
//   GITHUB_REPO        = saikot0x/cyber-news-bot   (apnar username/repo)

const ALIASES = {
  bd: "bangladesh", bangla: "bangladesh", "বাংলাদেশ": "bangladesh",
  world: "global", us: "united states", usa: "united states", america: "united states",
  uk: "united kingdom", britain: "united kingdom", england: "united kingdom",
  korea: "korea", emirates: "uae", dubai: "uae",
};

export default {
  async fetch(request, env) {
    if (request.method !== "POST") return new Response("Cyber News command bot is running");
    const sig = request.headers.get("x-signature-ed25519");
    const ts = request.headers.get("x-signature-timestamp");
    const body = await request.text();
    if (!sig || !ts || !(await verify(body, sig, ts, env.DISCORD_PUBLIC_KEY))) {
      return new Response("invalid request signature", { status: 401 });
    }
    const it = JSON.parse(body);
    if (it.type === 1) return json({ type: 1 });               // Discord ping
    if (it.type === 2 && it.data && it.data.name === "news") {
      try {
        return json({ type: 4, data: await newsReply(it, env) });
      } catch (e) {
        return json({ type: 4, data: { content: "⚠️ Khobor ante somossa hoyeche, ektu pore abar try koro.", flags: 64 } });
      }
    }
    return json({ type: 4, data: { content: "Unknown command", flags: 64 } });
  },
};

const json = (o) => new Response(JSON.stringify(o), { headers: { "content-type": "application/json" } });

function hex(h) {
  return Uint8Array.from(h.match(/.{1,2}/g).map((b) => parseInt(b, 16)));
}

async function verify(body, sig, ts, pub) {
  const data = new TextEncoder().encode(ts + body);
  const algs = [{ name: "Ed25519" }, { name: "NODE-ED25519", namedCurve: "NODE-ED25519" }];
  for (const alg of algs) {
    try {
      const key = await crypto.subtle.importKey("raw", hex(pub), alg, false, ["verify"]);
      return await crypto.subtle.verify(alg.name, key, hex(sig), data);
    } catch (e) { /* porer algorithm try koro */ }
  }
  return false;
}

const esc = (s) => s.replace(/\[/g, "(").replace(/\]/g, ")");
const safeUrl = (u) => u.replace(/\(/g, "%28").replace(/\)/g, "%29");
const trunc = (s, n) => (s.length > n ? s.slice(0, n - 1).trimEnd() + "…" : s);
const plain = (label) => label.replace(/^[^\p{L}]+/u, "").toLowerCase();
const flag = (label) => label.split(" ")[0];
const line = (x) => `• [${trunc(esc(x.title), 90)}](${safeUrl(x.link)}) · ${x.source} · <t:${x.ts}:R>`;

function fit(lines, limit) {
  const out = [];
  let n = 0;
  for (const l of lines) {
    if (n + l.length + 1 > limit) break;
    out.push(l);
    n += l.length + 1;
  }
  return out.join("\n");
}

async function newsReply(it, env) {
  const opts = {};
  for (const o of it.data.options || []) opts[o.name] = o.value;
  const hours = Math.min(48, Math.max(1, Number(opts.hours) || 24));

  const repo = env.GITHUB_REPO || "saikot0x/cyber-news-bot";
  const res = await fetch(`https://raw.githubusercontent.com/${repo}/main/latest.json`, {
    cf: { cacheTtl: 120, cacheEverything: true },
  });
  if (!res.ok) throw new Error("latest.json " + res.status);
  const data = await res.json();

  const cutoff = Date.now() / 1000 - hours * 3600;
  const secs = {};
  for (const [label, items] of Object.entries(data.sections || {})) {
    const fresh = items.filter((x) => x.ts >= cutoff).sort((a, b) => b.ts - a.ts);
    if (fresh.length) secs[label] = fresh;
  }
  const labels = Object.keys(secs);
  const head = `**Cyber News** · gato ${hours} ghontar khobor`;

  if (!labels.length) {
    return { content: `${head}\nEi somoye kono khobor paoya jayni.` };
  }

  // ---- /news section:india ----
  if (opts.section) {
    let q = String(opts.section).trim().toLowerCase();
    q = ALIASES[q] || q;
    const hit = labels.filter((l) => plain(l).includes(q)).slice(0, 3);
    if (!hit.length) {
      const names = labels.map((l) => plain(l)).join(", ");
      return { content: `"${opts.section}" er khobor paoya jayni.\nEi section gulo te khobor ache: ${names}`, flags: 64 };
    }
    const limit = Math.floor(5400 / hit.length);
    return {
      content: head,
      embeds: hit.map((l) => ({
        title: l,
        description: fit(secs[l].slice(0, 15).map(line), limit),
        color: 0x2b7de9,
      })),
    };
  }

  // ---- /news (shob) ----
  const embeds = [];
  const bd = labels.find((l) => /bangladesh/i.test(l));
  const gl = labels.find((l) => /global/i.test(l));
  if (bd) embeds.push({ title: bd, description: fit(secs[bd].slice(0, 5).map(line), 1700), color: 0x006a4e });
  if (gl) embeds.push({ title: gl, description: fit(secs[gl].slice(0, 5).map(line), 1700), color: 0xe5a100 });

  const countries = labels.filter((l) => l !== bd && l !== gl).sort((a, b) => secs[b][0].ts - secs[a][0].ts);
  if (countries.length) {
    const lines = countries.map((l) => {
      const x = secs[l][0];
      return `${flag(l)} [${trunc(esc(x.title), 80)}](${safeUrl(x.link)}) · ${x.source}`;
    });
    const shown = fit(lines, 2300);
    const more = countries.length - shown.split("\n").filter(Boolean).length;
    embeds.push({
      title: "🗺️ Desh onujayi shorboshesh",
      description: shown + (more > 0 ? `\n…aro ${more} ti desh. Dekhte: \`/news section:india\`` : ""),
      color: 0x2b7de9,
    });
  }
  return { content: head, embeds };
}
