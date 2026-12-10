// Local only. Stands in for the sign-in server (BFF) so the built main-web can be opened on
// localhost without Hydra: it answers the session calls itself and forwards every other call
// to the API with the API's local dev-bypass headers (CONNECT_ENV=local plus
// CONNECT_AUTH_DEV_BYPASS=true; the API refuses that setting anywhere else). It listens on
// 127.0.0.1 only and signs nobody in for real. Not for any shared machine.
//
//   node tools/classic-local/local-bff.mjs [bffPort] [apiPort] [uiOrigin]
import http from "node:http";

const PORT = Number(process.argv[2] ?? 8111);
const API = `http://127.0.0.1:${process.argv[3] ?? 8101}`;
const ORIGIN = process.argv[4] ?? "http://localhost:4184";
const TENANT = "11111111-1111-4111-8111-111111111111";
const USER = "33333333-3333-4333-8333-333333333333";
const dev = {
  "x-connect-dev-kind": "client",
  "x-connect-dev-user-id": USER,
  "x-connect-dev-email": "owner@example.test",
  "x-connect-dev-tenant-ids": TENANT,
};
const cors = {
  "access-control-allow-origin": ORIGIN,
  "access-control-allow-credentials": "true",
  "access-control-allow-headers":
    "content-type,accept,x-connect-bff,x-client-version,x-client-platform,x-connect-pin",
  "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
};
const json = (res, status, body) => {
  res.writeHead(status, { "content-type": "application/json", ...cors });
  res.end(JSON.stringify(body));
};

http
  .createServer(async (req, res) => {
    const url = new URL(req.url, "http://localhost");
    if (req.method === "OPTIONS") return json(res, 204, {});
    if (url.pathname === "/bff/session") {
      return json(res, 200, { authenticated: true, user_id: USER, tenant_key: "local", expires_at: "2099-01-01T00:00:00Z" });
    }
    if (url.pathname === "/bff/api/auth/me") {
      return json(res, 200, {
        user: { id: USER, email: "owner@example.test", full_name: "Local Owner" },
        tenants: [
          { id: TENANT, name: "Example Medical Supply", slug: "example-medical-supply", role: "owner", code: "EXAMPLE", lifecycle_status: "active" },
        ],
      });
    }
    if (url.pathname.startsWith("/bff/api/")) {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const headers = { ...dev, accept: "application/json" };
      if (req.headers["content-type"]) headers["content-type"] = req.headers["content-type"];
      const target = `${API}/api/v1/${url.pathname.slice("/bff/api/".length)}${url.search}`;
      try {
        const answer = await fetch(target, { method: req.method, headers, body: chunks.length ? Buffer.concat(chunks) : undefined });
        res.writeHead(answer.status, { "content-type": answer.headers.get("content-type") ?? "application/json", ...cors });
        return res.end(Buffer.from(await answer.arrayBuffer()));
      } catch {
        return json(res, 502, { error: "the API is not running" });
      }
    }
    json(res, 404, { error: "not found" });
  })
  .listen(PORT, "127.0.0.1", () => console.log(`local sign-in stand-in on http://localhost:${PORT} -> ${API}`));
