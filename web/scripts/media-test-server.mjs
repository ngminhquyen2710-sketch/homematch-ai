// Exercise the standalone deployment output, including its static assets.
import { cp, access } from "node:fs/promises";

const root = new URL("../", import.meta.url);
const dist = process.env.HM_NEXT_DIST_DIR || ".next";
await access(new URL(`${dist}/standalone/server.js`, root)); // Run npm run build first.
await cp(new URL(`${dist}/static`, root), new URL(`${dist}/standalone/${dist}/static`, root), { recursive: true });
await cp(new URL("public", root), new URL(`${dist}/standalone/public`, root), { recursive: true });
process.env.PORT = "3012";
process.env.HOSTNAME = "127.0.0.1";
await import(new URL(`${dist}/standalone/server.js`, root));
