import { defineConfig, exports } from "cf/config";
import * as entrypoint from "./src/index.js" with { type: "cf-worker" };

// Change the domain to one on your own Cloudflare zone (or remove `domains` to use workers.dev).
export default defineConfig({
  worker: {
    name: "soundboard-relay",
    compatibilityDate: "2026-12-01",
    entrypoint,
    domains: ["soundboard.ethmai.com"],
    exports: {
      Room: exports.durableObject({ storage: "sqlite" }),
      Pairing: exports.durableObject({ storage: "sqlite" }),
    },
  },
});