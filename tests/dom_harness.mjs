// Runs assets/app.js against a fake DOM and prints what it rendered, so the
// Python tests can assert on it. Usage: node dom_harness.mjs <site dir>
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const site = process.argv[2];

class El {
  constructor(sel = "") {
    this.sel = sel;
    this.dataset = {};
    this.innerHTML = this.textContent = this.value = "";
    this.hidden = false;
  }
  addEventListener(type, fn) { (this.on ||= {})[type] = fn; }
  dispatch(type) { this.on?.[type]?.({ preventDefault() {} }); }
  insertAdjacentHTML(_, html) { this.innerHTML = html + this.innerHTML; }
  querySelectorAll() { return []; }
  querySelector() { return null; }
  closest() { return null; }
  setAttribute() {}
  focus() {}
}

function run(page, attrs) {
  const body = new El("body");
  body.dataset = { page, ...attrs };
  const nodes = new Map();
  const byId = (id) => {
    if (!nodes.has(id)) nodes.set(id, new El("#" + id));
    return nodes.get(id);
  };
  const sandbox = {
    console, setTimeout, clearTimeout, URL, URLSearchParams, Date, Math, RegExp, Infinity,
    document: {
      body,
      getElementById: byId,
      querySelector: (sel) => new El(sel),
      querySelectorAll: () => [],
      addEventListener: () => {},
      activeElement: null,
    },
    history: { replaceState() {} },
    location: { href: "http://local/", search: "", protocol: "http:" },
    fetch: async (url) => {
      const file = path.join(site, url.replace(/^(\.\.\/|\.\/)+/, ""));
      if (!fs.existsSync(file)) return { ok: false, status: 404 };
      return { ok: true, status: 200, json: async () => JSON.parse(fs.readFileSync(file, "utf8")) };
    },
  };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(site, "assets/app.js"), "utf8"), sandbox);
  return byId;
}

const index = JSON.parse(fs.readFileSync(path.join(site, "index.json"), "utf8"));
const first = index.sessions[0];

const listing = run("index", { root: ".", index: "index.json", corpus: "sessions.json" });
const session = run("session", { root: "..", transcript: "../" + first.transcript });
await new Promise((r) => setTimeout(r, 300));

const listHtml = listing("list").innerHTML;

// Typing pulls in the full archive and searches inside the transcripts.
const query = listing("q");
query.value = process.env.HARNESS_QUERY || "";
query.dispatch("input");
await new Promise((r) => setTimeout(r, 400));

console.log(JSON.stringify({
  list: listHtml,
  count: listing("count").textContent,
  searched: listing("list").innerHTML,
  status: listing("status").textContent,
  transcript: session("transcript").innerHTML,
}));
