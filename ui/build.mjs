import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");
const outPath = path.join(rootDir, "src", "harness_slide", "templates", "mcp_workbench.html");

const result = await esbuild.build({
  entryPoints: [path.join(__dirname, "src", "main.ts")],
  bundle: true,
  write: false,
  format: "iife",
  platform: "browser",
  target: ["es2022"],
  minify: true,
  sourcemap: false,
});

const jsCode = result.outputFiles[0].text.replace(/\r\n/g, "\n").replaceAll("</script>", "<\\/script>");
const cssCode = fs.readFileSync(path.join(__dirname, "src", "styles.css"), "utf8").replace(/\r\n/g, "\n");
const htmlTpl = fs.readFileSync(path.join(__dirname, "src", "index.html"), "utf8").replace(/\r\n/g, "\n");

const finalHtml = htmlTpl
  .replace("<!-- __INLINE_CSS__ -->", () => `<style>\n${cssCode}\n</style>`)
  .replace("<!-- __INLINE_JS__ -->", () => `<script>\n${jsCode}\n</script>`);

fs.mkdirSync(path.dirname(outPath), { recursive: true });
fs.writeFileSync(outPath, finalHtml, "utf8");

const kb = (Buffer.byteLength(finalHtml, "utf8") / 1024).toFixed(1);
console.log(`Built ${outPath} (${kb} KiB)`);
