#!/usr/bin/env node
// `npm start` launcher: finds Python >= 3.10, creates .venv, installs deps, starts the server, opens the browser.
const { execSync, spawn, spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
process.chdir(root);
const PORT = process.env.PORT || "8000";
const isWin = process.platform === "win32";
const venvPy = path.join(root, ".venv", isWin ? "Scripts/python.exe" : "bin/python");

function pyVersion(cmd) {
  const r = spawnSync(cmd, ["-c", "import sys;print(sys.version_info[0]*100+sys.version_info[1])"], { encoding: "utf8" });
  return r.status === 0 ? parseInt(r.stdout.trim(), 10) : 0;
}

function findPython() {
  const candidates = ["python3.13", "python3.12", "python3.11", "python3.10",
    "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "python3", "python", ...(isWin ? ["py"] : [])];
  for (const c of candidates) if (pyVersion(c) >= 310) return c;
  return null;
}

function run(cmd, args) {
  const r = spawnSync(cmd, args, { stdio: "inherit" });
  if (r.status !== 0) { console.error(`\n✖ Failed: ${cmd} ${args.join(" ")}`); process.exit(1); }
}

// 1. venv (recreate if it was built with an old Python)
if (!fs.existsSync(venvPy) || pyVersion(venvPy) < 310) {
  const py = findPython();
  if (!py) {
    console.error("\n✖ DeployMind needs Python 3.10 or newer (macOS ships 3.9).");
    console.error(isWin ? "  Install it from https://www.python.org/downloads/ then run `npm start` again."
                        : "  Install it with:  brew install python@3.12   (or from https://www.python.org/downloads/)\n  then run `npm start` again.");
    process.exit(1);
  }
  console.log(`→ Creating virtual environment with ${py} …`);
  fs.rmSync(path.join(root, ".venv"), { recursive: true, force: true });
  run(py, ["-m", "venv", ".venv"]);
}

// 2. dependencies (only when requirements.txt changed)
const stamp = path.join(root, ".venv", ".deps-installed");
const req = fs.readFileSync("requirements.txt", "utf8");
if (!fs.existsSync(stamp) || fs.readFileSync(stamp, "utf8") !== req) {
  console.log("→ Installing Python packages (first run takes ~1 min) …");
  run(venvPy, ["-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", "requirements.txt"]);
  fs.writeFileSync(stamp, req);
}

// 3. config + data
if (!fs.existsSync(".env")) { fs.copyFileSync(".env.example", ".env"); console.log("→ Created .env (add your HINDSIGHT_API_KEY and GROQ_API_KEY)"); }
if (!fs.existsSync("data/history.json")) run(venvPy, ["data/generate_history.py"]);

// 4. start server, open browser when ready
const url = `http://127.0.0.1:${PORT}`;
console.log(`→ Starting DeployMind on ${url}  (Ctrl+C to stop)\n`);
const srv = spawn(venvPy, ["-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", PORT], { stdio: ["inherit", "pipe", "pipe"] });
let opened = false;
const onData = (buf) => {
  const s = buf.toString();
  process.stdout.write(s);
  if (!opened && s.includes("Application startup complete")) {
    opened = true;
    console.log(`\n✔ DeployMind is running → ${url}\n`);
    if (!process.env.NO_OPEN) {
      try { execSync(isWin ? `start ${url}` : process.platform === "darwin" ? `open ${url}` : `xdg-open ${url}`); } catch {}
    }
  }
  if (s.includes("address already in use") || s.includes("Errno 48") || s.includes("Errno 98")) {
    console.error(`\n✖ Port ${PORT} is busy. Try:  PORT=8080 npm start`);
  }
};
srv.stdout.on("data", onData);
srv.stderr.on("data", onData);
srv.on("exit", (code) => process.exit(code ?? 0));
process.on("SIGINT", () => srv.kill("SIGINT"));
