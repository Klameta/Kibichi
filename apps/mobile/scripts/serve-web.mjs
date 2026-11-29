import { createReadStream, existsSync, statSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const webRoot = resolve(fileURLToPath(new URL("../dist-web/", import.meta.url)));
const contentTypes = {
  ".css": "text/css; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
};

createServer((request, response) => {
  let pathname;
  try {
    pathname = decodeURIComponent(new URL(request.url ?? "/", "http://localhost").pathname);
  } catch {
    response.writeHead(400).end("Bad request");
    return;
  }
  if (pathname === "/") {
    response.writeHead(308, { Location: "/m/" }).end();
    return;
  }
  if (pathname === "/m") {
    response.writeHead(308, { Location: "/m/" }).end();
    return;
  }
  if (!pathname.startsWith("/m/")) {
    response.writeHead(404).end("Not found");
    return;
  }
  const candidate = resolve(webRoot, `.${pathname.slice(2)}`);
  const fromRoot = relative(webRoot, candidate);
  if (fromRoot === ".." || fromRoot.startsWith(`..${sep}`) || fromRoot.startsWith(sep)) {
    response.writeHead(403).end("Forbidden");
    return;
  }
  const file = existsSync(candidate) && statSync(candidate).isDirectory()
    ? join(candidate, "index.html")
    : candidate;
  if (!existsSync(file) || !statSync(file).isFile()) {
    response.writeHead(404).end("Not found");
    return;
  }
  response.setHeader("Content-Type", contentTypes[extname(file)] ?? "application/octet-stream");
  createReadStream(file).pipe(response);
}).listen(4174, "127.0.0.1", () => {
  console.log("Mobile web export served at http://127.0.0.1:4174/m/");
});
